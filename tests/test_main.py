"""Программа отдельным процессом: вторая копия, сигналы и аварийное завершение.

Уведомления принимает поддельный notify-send.
"""

import os
import select
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from common import read
from sit_tracker.settings import Settings, config_dir, data_dir, save

SIT_TRACKER = Path(sys.executable).with_name("sit-tracker")
"""Команда, которую ставит uv sync."""

LEAVE_DURING_CHECK = """
import sys, threading
import cv2, numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from sit_tracker import __main__ as program

class HungCamera:
    started = threading.Event()

    def __init__(self, find):
        pass

    def check(self, name, keep_frame):
        # Работа внутри OpenCV: поток то отпускает, то снова берёт блокировку Python.
        while True:
            cv2.GaussianBlur(np.zeros((1500, 1500, 3), np.uint8), (31, 31), 0)
            self.started.set()

class Detector:
    def __init__(self, folder):
        self.find = None

def leave_during_check():
    input()  # тест разрешает продолжать
    widgets = application.allWidgets()
    menu = {item.text(): item for widget in widgets for item in widget.actions()}
    menu["Настройки…"].trigger()
    buttons = {found.text(): found for found in application.allWidgets()
               for found in found.findChildren(QPushButton)}
    buttons["Проверить камеру"].click()
    assert HungCamera.started.wait(5), "проверка камерой не началась за 5 секунд"
    menu["Выход"].trigger()

program.PersonDetector, program.CameraChecker = Detector, HungCamera
application = QApplication(["sit-tracker"])
QTimer.singleShot(0, leave_during_check)
sys.exit(program.launch(application))
"""
"""Программа, в которой человек выбирает «Выход», пока камера висит на проверке по кнопке."""


class Desktop:
    """Рабочий стол, на котором человек запускает программу и видит её уведомления."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        (folder / "stdbuf").symlink_to(shutil.which("stdbuf"))
        os.mkfifo(folder / "shown")
        os.mkfifo(folder / "answer")
        # Открыт и на запись, иначе открытие ждало бы первого уведомления.
        self._shown = os.open(folder / "shown", os.O_RDWR)
        self._install_notify_send("")
        self._errors = folder / "errors"
        self._started: list[subprocess.Popen[bytes]] = []

    def keep_notifications_waiting(self) -> None:
        """Следующие вызовы notify-send ждут нажатия, как настоящая программа, если есть кнопка."""
        self._install_notify_send(f"read -r answer < '{self._folder}/answer'")

    def _install_notify_send(self, last_command: str) -> None:
        """Ставит программу, которая сообщает тесту свой номер процесса и параметры."""
        program = self._folder / "notify-send"
        program.write_text(
            f"#!/bin/sh\necho \"$$ $*\" > '{self._folder}/shown'\necho 7\n{last_command}\n",
            encoding="utf-8",
        )
        program.chmod(0o755)

    def start(self, *command: str | Path) -> subprocess.Popen[bytes]:
        with self._errors.open("ab") as errors:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stderr=errors,
                env=os.environ | {"PATH": str(self._folder)},
            )
        self._started.append(process)
        return process

    def wait_for_notification(self) -> str:
        """Номер процесса notify-send и его параметры для следующего уведомления."""
        ready, _, _ = select.select([self._shown], [], [], 5)
        assert ready, "уведомления нет 5 секунд"
        return os.read(self._shown, 65536).decode()

    def wait_for_exit(self, program: subprocess.Popen[bytes]) -> int:
        """Код выхода программы."""
        try:
            return program.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("программа не закончила работу за 10 секунд")

    @property
    def errors(self) -> str:
        """Всё, что запущенные программы напечатали в stderr."""
        return self._errors.read_text(encoding="utf-8")

    def close(self) -> None:
        for process in self._started:
            process.kill()
            process.communicate(timeout=10)
        sys.stderr.write(self.errors)  # видно, если тест упал
        os.close(self._shown)


@pytest.fixture
def desktop(tmp_path: Path) -> Iterator[Desktop]:
    folder = tmp_path / "bin"
    folder.mkdir()
    desktop = Desktop(folder)
    yield desktop
    desktop.close()


@pytest.mark.parametrize("request_to_leave", [signal.SIGTERM, signal.SIGINT])
def test_program_without_models_works_until_signal_and_ends_period(
    desktop: Desktop, request_to_leave: signal.Signals
) -> None:
    # arrange: папки с моделями нет
    program = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()

    # act
    program.send_signal(request_to_leave)
    code = desktop.wait_for_exit(program)

    # assert
    assert "uv run sit-tracker setup" in notification
    assert code == 0
    assert "Traceback" not in desktop.errors
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]


def test_second_copy_reports_and_leaves_first_one_alone(desktop: Desktop) -> None:
    # arrange
    first = desktop.start(SIT_TRACKER)
    desktop.wait_for_notification()

    # act
    second = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()
    code = desktop.wait_for_exit(second)

    # assert: открывая журнал, вторая копия закрыла бы период первой как прерванный сбоем
    assert "Программа уже запущена" in notification
    assert code == 0
    assert first.poll() is None
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", None)
    ]


def test_program_starts_again_right_after_being_killed(desktop: Desktop) -> None:
    # arrange
    killed = desktop.start(SIT_TRACKER)
    desktop.wait_for_notification()
    killed.kill()
    desktop.wait_for_exit(killed)

    # act
    started = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()

    # assert
    assert "Программа уже запущена" not in notification
    assert started.poll() is None


def test_exit_during_hung_check_is_immediate_and_leaves_nothing_behind(desktop: Desktop) -> None:
    # arrange: сразу после запуска приходит вечерний вопрос, и его уведомление ждёт ответа
    save(config_dir() / "settings.json", Settings(evening_enabled=True, evening_time="00:00"))
    desktop.keep_notifications_waiting()
    program = desktop.start(sys.executable, "-c", LEAVE_DURING_CHECK)
    notify_send, *_ = desktop.wait_for_notification().split()

    # act
    program.stdin.write(b"\n")
    program.stdin.flush()
    code = desktop.wait_for_exit(program)

    # assert
    assert code == 0
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]
    assert not Path("/proc", notify_send).exists()
    assert list(Path(os.environ["XDG_RUNTIME_DIR"]).iterdir()) == []
