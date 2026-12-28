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
from sit_tracker.settings import data_dir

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
    widgets = application.allWidgets()
    menu = {item.text(): item for widget in widgets for item in widget.actions()}
    menu["Настройки…"].trigger()
    buttons = {found.text(): found for found in application.allWidgets()
               for found in found.findChildren(QPushButton)}
    buttons["Проверить камеру"].click()
    HungCamera.started.wait()
    menu["Выход"].trigger()

program.PersonDetector, program.CameraChecker = Detector, HungCamera
application = QApplication(["sit-tracker"])
QTimer.singleShot(0, leave_during_check)
sys.exit(program.launch(application))
"""


class Desktop:
    """Рабочий стол, на котором человек запускает программу и видит её уведомления."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        (folder / "stdbuf").symlink_to(shutil.which("stdbuf"))
        shown = folder / "shown"
        os.mkfifo(shown)
        # Открыт и на запись, иначе открытие ждало бы первого уведомления.
        self._shown = os.open(shown, os.O_RDWR)
        notify_send = folder / "notify-send"
        notify_send.write_text(f"#!/bin/sh\necho \"$*\" > '{shown}'\necho 7\n", encoding="utf-8")
        notify_send.chmod(0o755)
        self._started: list[subprocess.Popen[bytes]] = []

    def start(self, *command: str | Path) -> subprocess.Popen[bytes]:
        process = subprocess.Popen(command, env=os.environ | {"PATH": str(self._folder)})
        self._started.append(process)
        return process

    def wait_for_notification(self) -> str:
        """Параметры notify-send, с которыми показано следующее уведомление."""
        ready, _, _ = select.select([self._shown], [], [], 5)
        assert ready, "уведомления нет"
        return os.read(self._shown, 65536).decode()

    def close(self) -> None:
        for process in self._started:
            process.kill()
            process.wait()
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
    code = program.wait(timeout=10)

    # assert
    assert "uv run sit-tracker setup" in notification
    assert code == 0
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
    code = second.wait(timeout=10)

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
    killed.wait()

    # act
    started = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()

    # assert
    assert "Программа уже запущена" not in notification
    assert started.poll() is None


def test_exit_does_not_wait_for_hung_camera(desktop: Desktop) -> None:
    # act
    program = desktop.start(sys.executable, "-c", LEAVE_DURING_CHECK)
    code = program.wait(timeout=10)

    # assert
    assert code == 0
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]
