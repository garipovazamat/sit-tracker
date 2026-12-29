"""Уведомления через поддельную программу notify-send."""

import argparse
import json
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QDeadlineTimer, qInstallMessageHandler
from PySide6.QtTest import QTest
from shiboken6 import delete

from common import linux_only
from sit_tracker.ui.notify import Notifier

pytestmark = [
    pytest.mark.usefixtures("qapp"),
    linux_only(reason="notify-send есть только в Linux"),
]

STDBUF = shutil.which("stdbuf")
"""Настоящая программа: через неё Notifier получает номер уведомления, пока notify-send ждёт."""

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
        (folder / "stdbuf").symlink_to(STDBUF)
        self._folder = folder
        self._program = folder / "notify-send"
        self._calls = folder / "calls"
        self._calls.touch()
        self._waiting = folder / "waiting"
        self._input = folder / "input"
        os.mkfifo(self._input)
        # Открыт и на чтение, иначе запись ждала бы, пока программа откроет его со своей стороны.
        self._to_program = os.open(self._input, os.O_RDWR)

    def show(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и сразу завершаются."""
        self._install(f"puts(b'{notification_id}')")

    def show_and_wait(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и ждут, что сделает с ним человек."""
        self._install(
            f"puts(b'{notification_id}')",
            f"open('{self._waiting}', 'w').close()",
            f"for line in iter(open('{self._input}', 'rb').readline, b'exit\\n'):",
            "    puts(line.strip())",
        )

    def fail(self, notification_id: int, message: str) -> None:
        """Следующие вызовы печатают номер, как и настоящая программа, но кончаются ошибкой."""
        self._install(f"puts(b'{notification_id}')", f"sys.exit('{message}')")

    def hide(self, program: str) -> None:
        """Убирает notify-send или stdbuf, через который он запускается."""
        (self._folder / program).rename(self._folder / f"hidden-{program}")

    def bring_back(self, program: str) -> None:
        (self._folder / f"hidden-{program}").rename(self._folder / program)

    def finish(self, *printed: str) -> None:
        """Ждущая программа печатает строки printed и завершается."""
        os.write(self._to_program, "\n".join([*printed, "exit", ""]).encode())

    @property
    def calls(self) -> list[argparse.Namespace]:
        """Разобранные параметры всех вызовов."""
        return [OPTIONS.parse_args(options) for _, options in self._recorded()]

    @property
    def running(self) -> list[bool]:
        """Работает ли ещё процесс каждого вызова."""
        return [Path(f"/proc/{pid}").exists() for pid, _ in self._recorded()]

    def is_waiting(self) -> bool:
        """Напечатала ли уже программа номер и ждёт ли человека."""
        return self._waiting.exists()

    def close(self) -> None:
        os.close(self._to_program)

    def _install(self, *commands: str) -> None:
        """Ставит программу, которая записывает вызов и выполняет commands.

        Она печатает через буфер C, как и настоящая: вывод не в терминал задерживается до
        завершения, если не включён построчный.
        """
        lines = [
            f"#!{sys.executable} -IS",
            "import ctypes, json, os, sys",
            "puts = ctypes.CDLL(None).puts",
            f"with open('{self._calls}', 'a') as calls:",
            "    calls.write(json.dumps([os.getpid(), sys.argv[1:]]) + '\\n')",
            *commands,
        ]
        self._program.unlink(missing_ok=True)
        self._program.write_text("\n".join(lines), encoding="utf-8")
        self._program.chmod(0o755)

    def _recorded(self) -> list[tuple[int, list[str]]]:
        """Номер процесса и параметры каждого вызова."""
        return [json.loads(call) for call in self._calls.read_text().splitlines()]


@pytest.fixture
def notify_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeNotifySend]:
    """Поддельная программа вместо настоящей."""
    folder = tmp_path / "bin"
    folder.mkdir()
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
    # К этому моменту могли прийти новые события, например номер уведомления.
    QCoreApplication.processEvents()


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


def test_action_is_offered_only_on_request_both_on_notification_and_on_its_button(
    notify_send: FakeNotifySend,
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)

    # act
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут", action=None)
    wait_until(lambda: len(notify_send.calls) == 1)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: len(notify_send.calls) == 2)

    # assert: действие default — нажатие на само уведомление, кнопки у него нет
    assert [call.action for call in notify_send.calls] == [
        [],
        ["default=Ответить", "button=Ответить"],
    ]


@pytest.mark.parametrize(
    ("printed", "clicked"),
    [
        pytest.param(["default"], ["evening"], id="notification_clicked"),
        pytest.param(["button"], ["evening"], id="button_clicked"),
        # GNOME дважды сообщает о нажатии на уведомление, показанное вместо прежнего.
        pytest.param(["default", "default"], ["evening"], id="one_click_reported_twice"),
        pytest.param([], [], id="closed"),
    ],
)
def test_click_gives_one_signal_with_key_and_closing_gives_none(
    notify_send: FakeNotifySend, printed: list[str], clicked: list[str]
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(notify_send.is_waiting)

    # act
    notify_send.finish(*printed)
    wait_until(lambda: notify_send.running == [False])

    # assert
    assert clicks == clicked


def test_replacing_notification_ends_its_previous_program_and_click_on_new_one_is_signalled(
    notify_send: FakeNotifySend,
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(notify_send.is_waiting)

    # act
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.running == [False, True])
    clicks_after_replacing = clicks.copy()
    notify_send.finish("default")
    wait_until(lambda: notify_send.running == [False, False])

    # assert
    assert notify_send.calls[1].replace_id == "7"
    assert clicks_after_replacing == []
    assert clicks == ["evening"]


def test_notification_can_still_be_clicked_after_one_with_other_key(
    notify_send: FakeNotifySend,
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(notify_send.is_waiting)

    # act
    notify_send.show(notification_id=8)
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: notify_send.running == [True, False])
    notify_send.finish("default")
    wait_until(lambda: notify_send.running == [False, False])

    # assert
    assert clicks == ["evening"]


def test_waiting_program_ends_together_with_notifier(
    notify_send: FakeNotifySend, qt_messages: list[str]
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(notify_send.is_waiting)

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


@pytest.mark.parametrize("missing", ["notify-send", "stdbuf"])
def test_missing_program_is_logged_and_notifications_work_again_once_it_appears(
    notify_send: FakeNotifySend, caplog: pytest.LogCaptureFixture, missing: str
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)
    notify_send.hide(missing)

    # act
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: caplog.messages)
    notify_send.bring_back(missing)
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: notify_send.running == [False])

    # assert
    assert missing in caplog.text
    assert [call.body for call in notify_send.calls] == ["Вы сидите 35 минут"]


def test_failed_notification_is_logged_and_id_of_previous_one_is_kept(
    notify_send: FakeNotifySend, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange
    notifier = Notifier()
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 30 минут")
    wait_until(lambda: notify_send.running == [False])

    # act: при сбое notify-send печатает тот номер, который ему передали для замены
    notify_send.fail(notification_id=7, message="нет связи с рабочим столом")
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: caplog.messages)
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 40 минут")
    wait_until(lambda: len(notify_send.calls) == 3)

    # assert
    assert "нет связи с рабочим столом" in caplog.text
    assert notify_send.calls[2].replace_id == "7"
