"""Программа в сборе: настоящие контроллер, окна, журнал и файл настроек.

Поддельные — ход времени, ввод, камера, уведомления и окно выбора папки.
"""

import gc
import queue
import sqlite3
import threading
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

from common import MOSCOW, broken_journal, linux_only, moscow, read
from sit_tracker.app import App, is_in_call
from sit_tracker.background_check import BackgroundCheck
from sit_tracker.camera import Camera, CheckResult
from sit_tracker.journal import Journal
from sit_tracker.presence import Check
from sit_tracker.settings import Mode, Settings, load, save
from sit_tracker.system import Clock
from sit_tracker.ui.journal_window import JournalWindow
from sit_tracker.ui.settings_window import SettingsWindow
from sit_tracker.ui.tray import Tray
from sit_tracker.ui.wellbeing_window import WellbeingWindow
from ui_common import (
    button,
    click,
    field,
    label_texts,
    make_status,
    table_rows,
    visible_texts,
)

pytestmark = pytest.mark.usefixtures("qapp")

PERSON, EMPTY = Check.PERSON, Check.EMPTY


class Notification(NamedTuple):
    key: str
    title: str
    body: str
    sound: bool
    action: str | None


class FakeNotifier(QObject):
    """Запоминает уведомления вместо того, чтобы их показывать."""

    clicked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[Notification] = []

    def send(
        self, key: str, title: str, body: str, sound: bool = False, action: str | None = None
    ) -> None:
        self.sent.append(Notification(key, title, body, sound, action))


class RunningCheck:
    """Проверка камерой, которая идёт в своём потоке, пока тест не ответит за камеру."""

    def __init__(self, camera: str | None, keep_frame: bool) -> None:
        self.camera = camera
        self.keep_frame = keep_frame
        self._thread = threading.current_thread()
        self._result: queue.SimpleQueue[CheckResult] = queue.SimpleQueue()

    def wait_for_answer(self) -> CheckResult:
        return self._result.get()

    def answer(self, check: Check, frame: np.ndarray | None = None) -> None:
        """Заканчивает проверку и даёт программе получить ответ."""
        self._result.put(CheckResult(check, confidence=None, seconds=1.0, frame=frame))
        self._thread.join(timeout=5)
        assert not self._thread.is_alive(), "проверка камерой не закончилась за 5 секунд"
        QCoreApplication.processEvents()


class FakeCamera:
    def __init__(self) -> None:
        self._started: queue.SimpleQueue[RunningCheck] = queue.SimpleQueue()

    def check(self, name: str | None, keep_frame: bool) -> CheckResult:
        running = RunningCheck(name, keep_frame)
        self._started.put(running)
        return running.wait_for_answer()

    def next_check(self) -> RunningCheck:
        """Очередная проверка, которую начала программа."""
        try:
            return self._started.get(timeout=5)
        except queue.Empty:
            pytest.fail("программа не начала проверку камерой за 5 секунд")


class FakeFolderDialog(QDialog):
    """Окно, в котором папку выбирает тест: папок пользователя оно не читает."""

    fileSelected = Signal(str)  # noqa: N815 — имя, как у QFileDialog


class Desk:
    """Рабочее место, на котором запущена программа; опрашивает её тест, а не таймер."""

    def __init__(
        self,
        folder: Path,
        settings: Settings,
        start: float = 0,
        cameras: Sequence[Camera] = (),
        **replaced: Any,
    ) -> None:
        """replaced — параметры App, которые тест задаёт сам."""
        self.settings_file = folder / "settings.json"
        self.db = folder / "journal.db"
        self.now = self._last_input = start
        self.cameras = list(cameras)
        self.camera = FakeCamera()
        self.notifier = FakeNotifier()
        self.journal = Journal(self.db)
        save(self.settings_file, settings)
        parameters = {
            "settings_file": self.settings_file,
            "journal": self.journal,
            "camera": BackgroundCheck(self.camera.check),
            "notifier": self.notifier,
            "clock": Clock(wall=lambda: start, boot=lambda: self.now),
            "tz": MOSCOW,
            "idle": lambda: self.now - self._last_input,
            "in_call": lambda: False,
            "cameras": lambda: self.cameras,
            "create_folder_dialog": FakeFolderDialog,
        }
        self.app = App(**(parameters | replaced))
        self.app.start()

    @property
    def timer(self) -> QTimer:
        """Таймер, по которому программа опрашивает ввод."""
        return self.app.findChild(QTimer)

    def type_for(self, seconds: int) -> None:
        """Человек печатает."""
        for _ in range(0, seconds, 5):
            self.now += 5
            self._last_input = self.now
            self.timer.timeout.emit()

    def be_still_for(self, seconds: int) -> None:
        """Ввода нет."""
        for _ in range(0, seconds, 5):
            self.now += 5
            self.timer.timeout.emit()

    def choose(self, item: str) -> None:
        """Выбирает пункт меню иконки."""
        self._menu_item(item).trigger()

    def offers(self, item: str) -> bool:
        """Виден ли в меню пункт item."""
        return self._menu_item(item).isVisible()

    def _menu_item(self, text: str) -> QAction:
        actions = self.app.tray.contextMenu().findChildren(QAction)
        return {action.text(): action for action in actions}[text]

    def close(self) -> None:
        self.app.quit()
        self.journal.close()


type OpenDesk = Callable[..., Desk]


@pytest.fixture
def open_desk(tmp_path: Path) -> Iterator[OpenDesk]:
    """Desk(папка теста, ...), который после теста закрывается."""
    opened: list[Desk] = []

    def open_one(*args: Any, **kwargs: Any) -> Desk:
        opened.append(Desk(tmp_path, *args, **kwargs))
        return opened[-1]

    yield open_one
    while opened:
        opened.pop().close()
    # Контроллер и программа ссылаются друг на друга. Без этой уборки сборщик мусора удалил бы
    # окна программы посреди другого теста, а то и в потоке камеры.
    gc.collect()


def find_window[W: QWidget](kind: type[W]) -> W:
    """Единственное окно вида kind, открытое сейчас."""
    windows = defaultdict(list)
    for window in QApplication.topLevelWidgets():
        windows[type(window), window.isVisible()].append(window)
    [found] = windows[kind, True]
    return found


def count_windows(kind: type[QWidget]) -> int:
    """Сколько окон вида kind открыто сейчас."""
    return [(type(w), w.isVisible()) for w in QApplication.topLevelWidgets()].count((kind, True))


def windows_on_monitors() -> list[QWidget | None]:
    """Что человек видит в середине левого и правого монитора."""
    return [QApplication.topLevelAt(s.geometry().center()) for s in QGuiApplication.screens()]


def draw(tray: Tray) -> QImage:
    return tray.icon().pixmap(22).toImage()


def test_icon_is_drawn_and_polling_begins_at_start(open_desk: OpenDesk) -> None:
    # act
    desk = open_desk(Settings())

    # assert: контроллер считает опросы и ждёт их каждые 5 секунд
    assert desk.app.tray.isVisible()
    assert not desk.app.tray.icon().isNull()
    assert (desk.timer.isActive(), desk.timer.interval()) == (True, 5000)


def test_mode_chosen_in_menu_acts_at_once_and_is_saved(open_desk: OpenDesk) -> None:
    # arrange: сидение дольше порога, окна предупреждения закрывают оба монитора
    desk = open_desk(Settings(mode=Mode.HARD, limit_min=1))
    desk.type_for(60)
    left, right = windows_on_monitors()
    before = [label_texts(left), label_texts(right)]

    # act
    desk.choose("Мягко")

    # assert
    assert before == [["Вы сидите 1 минуту. Встаньте"], ["Вы сидите 1 минуту. Встаньте"]]
    assert windows_on_monitors() == [None, None]
    assert load(desk.settings_file) == Settings(mode=Mode.SOFT, limit_min=1)
    assert read(desk.db, "SELECT value FROM settings_history WHERE name = 'mode'") == [
        ("hard",),
        ("soft",),
    ]


def test_pause_and_resume_in_menu_reach_journal(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(Settings(), start=0)
    desk.type_for(30)

    # act
    desk.choose("30 минут")
    desk.type_for(15)
    desk.choose("Продолжить")

    # assert
    assert read(desk.db, "SELECT kind, started_at, ended_at, end_reason FROM periods") == [
        ("sitting", 0, 30, "pause"),
        ("paused", 30, 45, "resume"),
        ("sitting", 45, None, None),
    ]


def test_mode_changed_in_menu_survives_saving_of_open_settings_window(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(Settings(mode=Mode.SOFT, limit_min=30, repeat_min=5))
    desk.choose("Настройки…")
    window = find_window(SettingsWindow)

    # act
    desk.choose("Жёстко")
    field(window, "Предупреждать после").setValue(45)
    click(window, "Сохранить")

    # assert
    assert load(desk.settings_file) == Settings(mode=Mode.HARD, limit_min=45, repeat_min=5)
    assert read(
        desk.db, "SELECT name, value FROM settings_history ORDER BY rowid DESC LIMIT 2"
    ) == [
        ("limit_min", "45"),
        ("mode", "hard"),
    ]


def test_settings_that_cannot_be_written_are_reported_and_still_act(open_desk: OpenDesk) -> None:
    # arrange: на месте файла настроек появилась папка
    desk = open_desk(Settings(mode=Mode.SOFT, limit_min=1))
    desk.settings_file.unlink()
    desk.settings_file.mkdir()

    # act
    desk.choose("Жёстко")
    [notification] = desk.notifier.sent
    desk.type_for(60)

    # assert: предупреждение пришло по новому режиму, окнами на обоих мониторах
    assert notification.title == "Настройки не записались"
    assert str(desk.settings_file) in notification.body
    left, right = windows_on_monitors()
    assert label_texts(left) == ["Вы сидите 1 минуту. Встаньте"]
    assert label_texts(right) == ["Вы сидите 1 минуту. Встаньте"]


def test_check_by_button_during_check_on_idle_gets_its_own_answer_with_frame(
    open_desk: OpenDesk,
) -> None:
    # arrange: ввода нет 2 минуты, и программа сама начала проверку
    desk = open_desk(
        Settings(camera="Trust Webcam", camera_after_min=2),
        start=0,
        cameras=[Camera("Trust Webcam", "/dev/video0"), Camera("HP Webcam", "/dev/video2")],
    )
    desk.be_still_for(120)
    on_idle = desk.camera.next_check()
    desk.choose("Настройки…")
    window = find_window(SettingsWindow)
    field(window, "Камера").setCurrentText("HP Webcam")

    # act: обе проверки идут одновременно
    click(window, "Проверить камеру")
    by_button = desk.camera.next_check()
    by_button.answer(PERSON, frame=np.zeros((480, 640, 3), np.uint8))
    on_idle.answer(EMPTY)

    # assert: в окне ответ на щелчок, в журнале — на проверку, которую начала программа
    assert (on_idle.camera, on_idle.keep_frame) == ("Trust Webcam", False)
    assert (by_button.camera, by_button.keep_frame) == ("HP Webcam", True)
    assert "Вижу человека (1,0 с)" in label_texts(window)
    assert not window.findChild(QLabel, "frame").pixmap().isNull()
    assert read(desk.db, "SELECT at, result FROM camera_checks") == [(120, "empty")]


def test_camera_chosen_in_settings_is_used_by_next_check_on_idle(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(
        Settings(camera="Trust Webcam", camera_after_min=2),
        cameras=[Camera("Trust Webcam", "/dev/video0"), Camera("HP Webcam", "/dev/video2")],
    )
    desk.choose("Настройки…")
    window = find_window(SettingsWindow)

    # act
    field(window, "Камера").setCurrentText("HP Webcam")
    click(window, "Сохранить")
    desk.be_still_for(120)
    check = desk.camera.next_check()
    check.answer(PERSON)

    # assert
    assert check.camera == "HP Webcam"


def test_late_answer_to_closed_settings_window_is_not_shown_in_new_one(
    open_desk: OpenDesk,
) -> None:
    # arrange
    desk = open_desk(Settings())
    desk.choose("Настройки…")
    click(find_window(SettingsWindow), "Проверить камеру")
    check = desk.camera.next_check()
    find_window(SettingsWindow).close()
    desk.choose("Настройки…")

    # act
    check.answer(PERSON)

    # assert
    assert "Вижу человека (1,0 с)" not in label_texts(find_window(SettingsWindow))


def test_answer_after_exit_does_not_reach_closed_journal(
    open_desk: OpenDesk, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange
    desk = open_desk(Settings(camera_after_min=2))
    desk.be_still_for(120)
    check = desk.camera.next_check()
    desk.choose("Выход")
    desk.journal.close()

    # act
    check.answer(EMPTY)

    # assert: контроллер пишет в лог о каждом отказе журнала, а закрытый журнал отказал бы
    assert caplog.messages == []


def test_button_in_reminder_window_snoozes_reminder_for_time_written_on_it(
    open_desk: OpenDesk,
) -> None:
    # arrange: окна предупреждения закрыли оба монитора и стоят уже 2 минуты; если бы щелчок
    # только закрывал их, новое пришло бы через 5 минут: повтор считался бы от прежнего
    desk = open_desk(Settings(mode=Mode.HARD, limit_min=1, repeat_min=7))
    desk.type_for(60)
    left, _ = windows_on_monitors()
    desk.type_for(120)

    # act
    click(left, "Ещё 7 минут")
    after_click = windows_on_monitors()
    desk.type_for(7 * 60 - 5)
    just_before_return = windows_on_monitors()
    desk.type_for(5)

    # assert
    assert after_click == [None, None]
    assert just_before_return == [None, None]
    left, right = windows_on_monitors()
    assert label_texts(left) == ["Вы сидите 10 минут. Встаньте"]
    assert label_texts(right) == ["Вы сидите 10 минут. Встаньте"]
    assert read(desk.db, "SELECT level, reaction FROM reminders") == [
        ("fullscreen", "snoozed"),
        ("fullscreen", "none"),
    ]


def test_repeated_reminder_replaces_notification_and_adds_sound(open_desk: OpenDesk) -> None:
    # arrange: в режиме «По нарастающей» первое предупреждение тихое, а второе со звуком, если
    # он включён и нет звонка
    desk = open_desk(
        Settings(mode=Mode.ESCALATING, limit_min=1, repeat_min=1, sound_enabled=True),
        in_call=lambda: False,
    )

    # act
    desk.type_for(120)

    # assert: уведомление заменяет прежнее с тем же ключом
    first, second = desk.notifier.sent
    assert (first.title, first.sound) == ("Вы сидите 1 минуту. Встаньте", False)
    assert (second.title, second.sound) == ("Вы сидите 2 минуты. Встаньте", True)
    assert first.key == second.key


def test_evening_question_is_answered_from_notification(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(
        Settings(sound_enabled=True, evening_enabled=True, evening_time="18:30"),
        start=moscow(28, 18, 29),
        in_call=lambda: False,
    )
    desk.type_for(60)
    [question] = desk.notifier.sent

    # act
    desk.notifier.clicked.emit(question.key)
    window = find_window(WellbeingWindow)
    field(window, "Спина").setValue(3)
    field(window, "Шея").setValue(5)
    field(window, "Голова").setValue(10)
    click(window, "Сохранить")

    # assert
    assert (question.title, question.sound, question.action) == (
        "Как вы себя чувствуете?",
        True,
        "Ответить",
    )
    assert read(desk.db, "SELECT day, back, neck, head FROM wellbeing") == [
        ("2026-12-28", 3, 5, 10)
    ]


def test_evening_question_is_in_menu_from_question_to_answer(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(Settings(evening_enabled=True, evening_time="18:30"), start=moscow(28, 18, 29))
    desk.type_for(30)
    before_question = desk.offers("Как вы себя чувствуете?…")
    desk.type_for(30)
    after_question = desk.offers("Как вы себя чувствуете?…")

    # act
    desk.choose("Как вы себя чувствуете?…")
    window = find_window(WellbeingWindow)
    field(window, "Шея").setValue(5)
    click(window, "Сохранить")

    # assert: пункт исчезает сразу, не дожидаясь следующего опроса
    assert (before_question, after_question) == (False, True)
    assert desk.offers("Как вы себя чувствуете?…") is False
    assert read(desk.db, "SELECT day, back, neck, head FROM wellbeing") == [("2026-12-28", 0, 5, 0)]


def test_end_of_pause_in_menu_is_in_time_zone_of_program(open_desk: OpenDesk) -> None:
    # arrange: в Токио на 6 часов больше, чем в Москве
    desk = open_desk(Settings(), start=moscow(28, 19, 0), tz=ZoneInfo("Asia/Tokyo"))

    # act
    desk.choose("30 минут")

    # assert
    assert desk.app.tray.contextMenu().actions()[0].text() == "Пауза до 01:30"


def test_journal_window_opens_on_today_with_finished_and_current_periods(
    open_desk: OpenDesk,
) -> None:
    # arrange: в поясе программы, в Токио, уже час ночи 29-го, а в Москве и по UTC ещё 28-е
    desk = open_desk(Settings(limit_min=1), start=moscow(28, 19), tz=ZoneInfo("Asia/Tokyo"))
    desk.type_for(180)
    desk.choose("До включения")
    desk.type_for(60)

    # act
    desk.choose("Журнал…")

    # assert
    window = find_window(JournalWindow)
    assert visible_texts(window) == [
        "Вторник, 29 декабря 2026",
        "Сидели 3 мин, вставали 0 раз",
    ]
    assert table_rows(window) == [
        ["Пауза", "01:03", "сейчас", "1 мин", "", ""],
        ["Сидит", "01:00", "01:03", "3 мин", "2 мин", "Началась пауза"],
    ]


def test_open_journal_window_updates_current_sitting_and_its_excess_over_limit(
    open_desk: OpenDesk,
) -> None:
    # arrange
    desk = open_desk(Settings(limit_min=1), start=moscow(28, 12))
    desk.choose("Журнал…")
    window = find_window(JournalWindow)

    # act
    desk.type_for(120)

    # assert
    assert visible_texts(window) == [
        "Понедельник, 28 декабря 2026",
        "Сидели 2 мин, вставали 0 раз",
    ]
    assert table_rows(window) == [["Сидит", "12:00", "сейчас", "2 мин", "1 мин", ""]]


def test_journal_window_keeps_last_read_periods_until_missed_records_are_written(
    open_desk: OpenDesk,
) -> None:
    # arrange
    desk = open_desk(Settings(limit_min=30), start=moscow(28, 12))
    desk.type_for(115)
    desk.choose("Журнал…")
    window = find_window(JournalWindow)

    # act: пока журнал занят другой программой, начало паузы в него не записать
    with closing(sqlite3.connect(desk.db, isolation_level=None)) as other_program:
        other_program.execute("BEGIN IMMEDIATE")
        desk.choose("До включения")
        desk.type_for(5)
        locked = (visible_texts(window)[-1], table_rows(window))
        other_program.execute("ROLLBACK")
    desk.type_for(5)

    # assert: остаётся прочитанное до блокировки; по журналу без паузы сидение длилось бы уже
    # 2 мин. Подпись одна на два случая: журнал не читается или в него ещё не всё записано
    assert locked == (
        "Журнал сейчас не читается, новых записей здесь пока нет",
        [["Сидит", "12:00", "сейчас", "1 мин", "", ""]],
    )
    assert table_rows(window) == [
        ["Пауза", "12:01", "сейчас", "меньше минуты", "", ""],
        ["Сидит", "12:00", "12:01", "1 мин", "", "Началась пауза"],
    ]


def test_journal_window_opens_while_journal_is_broken_and_fills_after_it(
    open_desk: OpenDesk,
) -> None:
    # arrange
    desk = open_desk(Settings(limit_min=30), start=moscow(28, 12))
    desk.type_for(30)

    # act
    with broken_journal(desk.db):
        desk.choose("Журнал…")
        window = find_window(JournalWindow)
        broken = visible_texts(window)
    desk.type_for(30)

    # assert
    assert broken == [
        "Понедельник, 28 декабря 2026",
        "Журнал сейчас не читается, новых записей здесь пока нет",
    ]
    assert table_rows(window) == [["Сидит", "12:00", "сейчас", "1 мин", "", ""]]


def test_exit_ends_period_and_leaves_open_reminder_without_reaction(
    open_desk: OpenDesk, qapp: QApplication
) -> None:
    # arrange
    desk = open_desk(Settings(mode=Mode.HARD, limit_min=1), start=0)
    desk.type_for(60)
    # Если пункт «Выход» не закончит программу, через 5 секунд это сделает тест, с кодом 1.
    too_late = QTimer(singleShot=True, interval=5000)
    too_late.timeout.connect(partial(qapp.exit, 1))
    too_late.start()

    # act
    QTimer.singleShot(0, partial(desk.choose, "Выход"))
    code = qapp.exec()

    # assert
    assert code == 0
    assert read(desk.db, "SELECT kind, started_at, ended_at, end_reason FROM periods") == [
        ("sitting", 0, 60, "quit")
    ]
    assert read(desk.db, "SELECT level, reaction FROM reminders") == [("fullscreen", "none")]


def test_program_goes_on_after_its_last_window_is_closed(
    open_desk: OpenDesk, qapp: QApplication
) -> None:
    # arrange: если Qt не попросить, она выходит из программы вместе с последним окном
    qapp.setQuitOnLastWindowClosed(True)
    desk = open_desk(Settings())
    desk.choose("Настройки…")
    exit_by_test = QTimer(singleShot=True, interval=100)
    exit_by_test.timeout.connect(partial(qapp.exit, 7))

    # act
    QTimer.singleShot(0, find_window(SettingsWindow).close)
    exit_by_test.start()
    code = qapp.exec()
    exit_by_test.stop()

    # assert: программа доработала до выхода, который попросил тест
    assert code == 7


def test_open_settings_window_is_raised_instead_of_opening_second_one(open_desk: OpenDesk) -> None:
    # arrange: окно настроек заслонено другим окном
    desk = open_desk(Settings())
    desk.choose("Настройки…")
    window = find_window(SettingsWindow)
    other_window = QWidget()
    other_window.show()
    other_window.activateWindow()
    covered = QTest.qWaitForWindowActive(other_window)

    # act
    desk.choose("Настройки…")

    # assert
    assert covered
    assert QTest.qWaitForWindowActive(window)
    assert count_windows(SettingsWindow) == 1


def test_camera_list_is_fresh_each_time_settings_open(open_desk: OpenDesk) -> None:
    # arrange
    desk = open_desk(Settings(), cameras=[])
    desk.choose("Настройки…")
    find_window(SettingsWindow).close()
    desk.cameras = [Camera("HP Webcam", "/dev/video0")]

    # act
    desk.choose("Настройки…")

    # assert
    offered = field(find_window(SettingsWindow), "Камера")
    assert [offered.itemText(index) for index in range(offered.count())] == [
        "Первая рабочая",
        "HP Webcam",
    ]


def test_journal_is_exported_to_chosen_folder(open_desk: OpenDesk, tmp_path: Path) -> None:
    # arrange: выгружаются только законченные периоды, а сидение заканчивает пауза
    desk = open_desk(Settings(), start=moscow(28, 12))
    desk.type_for(30)
    desk.choose("30 минут")
    folder = tmp_path / "Выгрузка"
    folder.mkdir()

    # act
    desk.choose("Выгрузить в CSV…")
    find_window(FakeFolderDialog).fileSelected.emit(str(folder))

    # assert
    [notification] = desk.notifier.sent
    assert (folder / "periods.csv").read_text(encoding="utf-8").splitlines() == [
        "вид,начало,конец,длительность_мин,превышение_мин,чем_закончился",
        "сидит,2026-12-28T12:00:00+03:00,2026-12-28T12:00:30+03:00,0.5,0.0,pause",
    ]
    assert (folder / "wellbeing.csv").exists()
    assert notification.title == "Журнал выгружен"
    assert str(folder) in notification.body


@linux_only(reason="имён с < и > в Windows не бывает")
def test_special_characters_of_folder_name_are_escaped_in_notification(
    open_desk: OpenDesk, tmp_path: Path
) -> None:
    # arrange
    desk = open_desk(Settings())
    folder = tmp_path / "R&D <1>"
    folder.mkdir()

    # act
    desk.choose("Выгрузить в CSV…")
    find_window(FakeFolderDialog).fileSelected.emit(str(folder))

    # assert: текст уведомления GNOME читает как разметку
    [notification] = desk.notifier.sent
    assert "R&amp;D &lt;1&gt;" in notification.body


def test_failed_export_is_reported(open_desk: OpenDesk, tmp_path: Path) -> None:
    # arrange: на месте файла выгрузки лежит папка
    desk = open_desk(Settings())
    folder = tmp_path / "Выгрузка"
    (folder / "periods.csv").mkdir(parents=True)

    # act
    desk.choose("Выгрузить в CSV…")
    find_window(FakeFolderDialog).fileSelected.emit(str(folder))

    # assert
    [notification] = desk.notifier.sent
    assert notification.title == "Выгрузка не удалась"
    assert str(folder) in notification.body


def test_without_models_fault_is_on_icon_at_once_and_setup_is_advised(open_desk: OpenDesk) -> None:
    # arrange
    healthy, faulty = Tray(), Tray()
    healthy.show_status(make_status(minutes=0, limit_min=30, fault=False))
    faulty.show_status(make_status(minutes=0, limit_min=30, fault=True))

    # act: camera=None — нет моделей распознавания
    desk = open_desk(Settings(limit_min=30), camera=None)

    # assert
    [notification] = desk.notifier.sent
    assert draw(desk.app.tray) == draw(faulty) != draw(healthy)
    assert "uv run sit-tracker setup" in notification.body


def test_check_by_button_without_models_answers_at_once_and_advises_setup(
    open_desk: OpenDesk,
) -> None:
    # arrange: camera=None — нет моделей распознавания; о них программа сказала при запуске
    desk = open_desk(Settings(), camera=None)
    desk.notifier.sent.clear()
    desk.choose("Настройки…")
    window = find_window(SettingsWindow)

    # act
    click(window, "Проверить камеру")

    # assert
    [notification] = desk.notifier.sent
    assert "uv run sit-tracker setup" in notification.body
    assert "Камера недоступна или слишком темно (0,0 с)" in label_texts(window)
    assert button(window, "Проверить камеру").isEnabled()


def test_check_on_idle_without_models_is_journaled_without_notification(
    open_desk: OpenDesk,
) -> None:
    # arrange: camera=None — нет моделей распознавания; о них программа сказала при запуске
    desk = open_desk(Settings(camera_after_min=2), start=0, camera=None)
    desk.notifier.sent.clear()

    # act
    desk.be_still_for(120)

    # assert
    assert read(desk.db, "SELECT at, result FROM camera_checks") == [(120, "unavailable")]
    assert desk.notifier.sent == []


@pytest.mark.parametrize(
    ("used_camera", "mic_used", "in_call"),
    [
        pytest.param("/dev/video2", False, True, id="second_camera"),
        pytest.param(None, True, True, id="microphone"),
        pytest.param(None, False, False, id="nothing"),
    ],
)
def test_call_is_any_camera_or_microphone_in_use(
    used_camera: str | None, mic_used: bool, in_call: bool
) -> None:
    # act
    answer = is_in_call(
        cameras=lambda: [Camera("Trust Webcam", "/dev/video0"), Camera("HP Webcam", "/dev/video2")],
        device_in_use=lambda device: device == used_camera,
        mic_in_use=lambda: mic_used,
    )

    # assert
    assert answer is in_call
