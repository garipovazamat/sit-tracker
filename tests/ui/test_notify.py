"""Уведомления через поддельную программу notify-send."""

import argparse
import os
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from PySide6.QtCore import QDeadlineTimer
from PySide6.QtTest import QTest

from sit_tracker.ui.notify import Notifier

pytestmark = pytest.mark.usefixtures("qapp")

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
        orders = folder / "orders"
        os.mkfifo(orders)
        # Открыт и на чтение, иначе запись ждала бы, пока программа откроет его со своей стороны.
        self._orders = os.open(orders, os.O_RDWR)
        self._record = f"printf '%s\\t' $$ \"$@\" >> '{self._calls}'; echo >> '{self._calls}'"
        self._wait_for_order = f"read -r order < '{orders}'; eval \"$order\""

    def show(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и сразу завершаются."""
        self._install(f"echo {notification_id}", self._record)

    def show_and_wait(self, notification_id: int) -> None:
        """Следующие вызовы показывают уведомление и ждут, что сделает с ним человек."""
        self._install(f"echo {notification_id}", self._record, self._wait_for_order)

    def fail(self, message: str) -> None:
        """Следующие вызовы завершаются с ошибкой."""
        self._install(self._record, f"echo '{message}' >&2", "exit 1")

    def finish(self, command: str) -> None:
        """Ждущая программа выполняет команду оболочки command и завершается."""
        os.write(self._orders, f"{command}\n".encode())

    @property
    def calls(self) -> list[argparse.Namespace]:
        """Разобранные параметры всех вызовов."""
        return [OPTIONS.parse_args(call[1:]) for call in self._recorded()]

    @property
    def running(self) -> list[bool]:
        """Работает ли ещё процесс каждого вызова."""
        return [Path("/proc", call[0]).exists() for call in self._recorded()]

    def close(self) -> None:
        os.close(self._orders)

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
    monkeypatch.setenv("PATH", str(folder))
    with closing(FakeNotifySend(folder)) as program:
        yield program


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
    ("reaction", "clicked"),
    [
        pytest.param("echo default", ["evening"], id="notification_clicked"),
        pytest.param("echo button", ["evening"], id="button_clicked"),
        pytest.param("exit 0", [], id="closed"),
    ],
)
def test_click_on_notification_or_its_button_is_reported_with_key(
    notify_send: FakeNotifySend, reaction: str, clicked: list[str]
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    notify_send.show_and_wait(notification_id=7)
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: len(notify_send.calls) == 1)

    # act
    notify_send.finish(reaction)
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
    wait_until(lambda: len(notify_send.calls) == 1)

    # act: о нажатии на заменённое уведомление GNOME сообщает дважды
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    wait_until(lambda: notify_send.running == [False, True])
    clicks_after_replacing = clicks.copy()
    notify_send.finish("echo default; echo default")
    wait_until(lambda: notify_send.running == [False, False])

    # assert
    assert notify_send.calls[1].replace_id == "7"
    assert clicks_after_replacing == []
    assert clicks == ["evening"]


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
    notify_send.fail("нет связи с рабочим столом")
    notifier.send("reminder", "Пора встать", "Вы сидите 35 минут")
    wait_until(lambda: caplog.messages)
    notify_send.show(notification_id=7)
    notifier.send("reminder", "Пора встать", "Вы сидите 40 минут")
    wait_until(lambda: len(notify_send.calls) == 3)

    # assert
    assert "нет связи с рабочим столом" in caplog.text
    assert notify_send.calls[2].replace_id == "7"
