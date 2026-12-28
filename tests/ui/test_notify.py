"""Уведомления через поддельную программу notify-send."""

import argparse
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from PySide6.QtCore import QDeadlineTimer, qInstallMessageHandler
from PySide6.QtTest import QTest
from shiboken6 import delete

from sit_tracker.ui.notify import Notifier

pytestmark = pytest.mark.usefixtures("qapp")

STDBUF = shutil.which("stdbuf")
SED = shutil.which("sed")

OPTIONS = argparse.ArgumentParser(add_help=False)
"""Параметры настоящей программы notify-send, которыми может пользоваться Notifier."""
OPTIONS.add_argument("-p", "--print-id", action="store_true")
OPTIONS.add_argument("-r", "--replace-id")
OPTIONS.add_argument("-a", "--app-name")
OPTIONS.add_argument("-h", "--hint", action="append", default=[])
OPTIONS.add_argument("-A", "--action", action="append", default=[])
OPTIONS.add_argument("title")
OPTIONS.add_argument("body")


class FakeNotifySend:
    """Программа notify-send в отдельной папке: записывает вызовы и ведёт себя, как велел тест."""

    def __init__(self, folder: Path) -> None:
        self._program = folder / "notify-send"
        self._calls = folder / "calls"
        self._calls.touch()
        self._printed = folder / "printed"
        self._printed.touch()
        self._input = folder / "input"
        os.mkfifo(self._input)
        # Открыт и на чтение, иначе запись ждала бы, пока программа откроет его со своей стороны.
        self._to_program = os.open(self._input, os.O_RDWR)
        self._record = f"printf '%s\\t' $$ \"$@\" >> '{self._calls}'; echo >> '{self._calls}'"

    def show(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и сразу завершаются."""
        self._install(self._record, f"echo {notification_id}")

    def show_and_wait(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и ждут, что сделает с ним человек.

        Как и настоящая программа, sed придерживает напечатанное до своего завершения, если
        вывод идёт не в терминал и построчный вывод не включён.
        """
        script = f"/^exit$/q;p;w {self._printed}"
        self._install(
            self._record,
            f"echo {notification_id} > '{self._input}'",
            f"exec {SED} -n '{script}' '{self._input}'",
        )

    def fail(self, notification_id: int, message: str) -> None:
        """Следующие вызовы печатают номер, как и настоящая программа, но кончаются ошибкой."""
        self._install(self._record, f"echo {notification_id}", f"echo '{message}' >&2", "exit 1")

    def finish(self, *printed: str) -> None:
        """Ждущая программа печатает строки printed и завершается."""
        os.write(self._to_program, "\n".join([*printed, "exit", ""]).encode())

    @property
    def calls(self) -> list[argparse.Namespace]:
        """Разобранные параметры всех вызовов."""
        return [OPTIONS.parse_args(call[1:]) for call in self._recorded()]

    @property
    def running(self) -> list[bool]:
        """Работает ли ещё процесс каждого вызова."""
        return [Path("/proc", call[0]).exists() for call in self._recorded()]

    @property
    def printed(self) -> str:
        """Что напечатала программа, которая ждёт человека."""
        return self._printed.read_text(encoding="utf-8")

    def close(self) -> None:
        os.close(self._to_program)

    def _install(self, *commands: str) -> None:
        self._program.unlink(missing_ok=True)
        self._program.write_text("\n".join(["#!/bin/sh", *commands, ""]), encoding="utf-8")
        self._program.chmod(0o755)

    def _recorded(self) -> list[list[str]]:
        """Номер процесса и параметры каждого вызова."""
        lines = self._calls.read_text(encoding="utf-8").splitlines()
        return [line.split("\t")[:-1] for line in lines]


@pytest.fixture
def notify_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeNotifySend]:
    """Поддельная программа вместо настоящей; пока тест не задал её поведение, программы нет."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "stdbuf").symlink_to(STDBUF)
    monkeypatch.setenv("PATH", str(folder))
    with closing(FakeNotifySend(folder)) as program:
        yield program


@pytest.fixture
def qt_messages() -> Iterator[list[str]]:
    """Сообщения, которые Qt пишет в свой лог во время теста."""
    messages: list[str] = []
    previous = qInstallMessageHandler(lambda _kind, _context, message: messages.append(message))
    yield messages
    qInstallMessageHandler(previous)


def wait_until(condition: Callable[[], object]) -> None:
    """Обрабатывает события Qt, пока условие не выполнится; через 5 секунд тест падает."""
    deadline = QDeadlineTimer(5000)
    while not condition():
        assert not deadline.hasExpired()
        QTest.qWait(1)


def test_notification_replaces_last_shown_one_with_same_key(notify_send: FakeNotifySend) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: notify_send.running == [False])
    notify_send.show(notification_id=8)
    notifier.send("evening", "Как вы себя чувствуете?", "")
    wait_until(lambda: notify_send.running == [False] * 2)

    # act: уведомление 7 человек уже закрыл, поэтому вместо него появляется новое, 9
    notify_send.show(notification_id=9)
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: notify_send.running == [False] * 3)
    notifier.send("reminder", "Пора встать", "Вы сидите 40 минут")
    wait_until(lambda: notify_send.running == [False] * 4)

    # assert
    assert [(call.title, call.body, call.replace_id) for call in notify_send.calls] == [
        ("Пора встать", "Вы сидите 30 минут", None),
        ("Как вы себя чувствуете?", "", None),
        ("Пора встать", "Вы сидите 35 минут", "7"),
        ("Пора встать", "Вы сидите 40 минут", "9"),
    ]


def test_sound_is_played_only_on_request(notify_send: FakeNotifySend) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)

    # act
    notifier.send("quiet", "Пора встать", "Вы сидите 30 минут", sound=False)
    wait_until(lambda: len(notify_send.calls) == 1)
    notifier.send("loud", "Пора встать", "Вы сидите 35 минут", sound=True)
    wait_until(lambda: len(notify_send.calls) == 2)

    # assert
    assert [call.hint for call in notify_send.calls] == [
        [],
        ["string:sound-name:message-new-instant"],
    ]


@pytest.mark.parametrize(
    ("printed", "clicked"),
    [
        pytest.param(["default"], ["evening"], id="notification_clicked"),
        pytest.param(["button"], ["evening"], id="button_clicked"),
        pytest.param([], [], id="closed"),
    ],
)
def test_click_on_notification_or_its_button_is_reported_with_key(
    notify_send: FakeNotifySend, printed: list[str], clicked: list[str]
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.printed == "7\n")

    # act
    notify_send.finish(*printed)
    wait_until(lambda: notify_send.running == [False])

    # assert: действие default — нажатие на само уведомление, кнопки у него нет
    assert notify_send.calls[0].action == ["default=Ответить", "button=Ответить"]
    assert clicks == clicked


def test_replaced_notification_stops_waiting_and_new_one_is_clicked_once(
    notify_send: FakeNotifySend,
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.printed == "7\n")

    # act: о нажатии на заменённое уведомление GNOME сообщает дважды
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.running == [False, True])
    clicks_after_replacing = clicks.copy()
    notify_send.finish("default", "default")
    wait_until(lambda: notify_send.running == [False, False])

    # assert
    assert notify_send.calls[1].replace_id == "7"
    assert clicks_after_replacing == []
    assert clicks == ["evening"]


def test_waiting_program_ends_together_with_notifier(
    notify_send: FakeNotifySend, qt_messages: list[str]
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.printed == "7\n")

    # act
    delete(notifier)

    # assert: Qt не жалуется, что процесс удалён на ходу
    assert notify_send.running == [False]
    assert qt_messages == []


def test_text_starting_with_dash_is_not_taken_for_option(notify_send: FakeNotifySend) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)

    # act
    notifier.send("reminder", "-r", "-5 минут")
    wait_until(lambda: notify_send.running == [False])

    # assert
    [call] = notify_send.calls
    assert (call.title, call.body, call.replace_id) == ("-r", "-5 минут", None)


def test_notifications_work_again_once_missing_program_appears(
    notify_send: FakeNotifySend, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange: программы notify-send нет
    notifier = Notifier()

    # act
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: caplog.messages)
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: notify_send.running == [False])

    # assert
    assert "notify-send" in caplog.text
    assert [call.body for call in notify_send.calls] == ["Вы сидите 35 минут"]


def test_failed_notification_is_logged_and_next_one_replaces_last_shown(
    notify_send: FakeNotifySend, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: notify_send.running == [False])

    # act
    notify_send.fail(notification_id=7, message="нет связи с рабочим столом")
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: caplog.messages)
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 40 минут")
    wait_until(lambda: len(notify_send.calls) == 3)

    # assert
    assert "нет связи с рабочим столом" in caplog.text
    assert notify_send.calls[2].replace_id == "7"
