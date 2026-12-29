"""Программа отдельным процессом: вторая копия, сигналы, kill -9 и выход при зависшей камере.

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

from common import linux_only, read
from sit_tracker.settings import Settings, config_dir, data_dir, save
from sit_tracker.setup_cmd import models_dir

pytestmark = linux_only(reason="сигналы, notify-send и /proc есть только в Linux")

SIT_TRACKER = Path(sys.executable).with_name("sit-tracker")
"""Команда, которую ставит uv sync."""

PROGRAM_WITH_HUNG_CAMERA = """
import os, sys
import cv2, numpy as np
from PySide6.QtCore import QSocketNotifier
from PySide6.QtWidgets import QApplication, QPushButton
from sit_tracker import __main__ as program

class HungCamera:
    def __init__(self, find):
        pass

    def check(self, name, keep_frame):
        print("проверка идёт", flush=True)
        # Работа внутри OpenCV: поток то отпускает, то снова берёт блокировку Python.
        while True:
            cv2.GaussianBlur(np.zeros((1500, 1500, 3), np.uint8), (31, 31), 0)

class Detector:
    # Настоящему нужны модели, а до поиска человека зависшая проверка не доходит.
    def __init__(self, folder):
        self.find = None

def press():
    for label in os.read(sys.stdin.fileno(), 65536).decode().splitlines():
        widgets = application.allWidgets()
        items = {item.text(): item.trigger for widget in widgets for item in widget.actions()}
        buttons = {button.text(): button.click for widget in widgets
                   for button in widget.findChildren(QPushButton)}
        (items | buttons)[label]()

program.PersonDetector, program.CameraChecker = Detector, HungCamera
application = QApplication(["sit-tracker"])
pressed = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)
pressed.activated.connect(press)
sys.exit(program.launch(application))
"""
"""Программа, которая нажимает пункты меню и кнопки с подписями из stdin; любая проверка камерой
зависает, а о её начале сообщает строка в stdout."""


class Desktop:
    """Рабочий стол, на котором человек запускает программу и видит её уведомления."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        # Программа запускает notify-send через stdbuf.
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
                stdout=subprocess.PIPE,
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

    def press(self, program: subprocess.Popen[bytes], *labels: str) -> None:
        """Нажимает в PROGRAM_WITH_HUNG_CAMERA пункты меню и кнопки с этими подписями."""
        program.stdin.write("".join(f"{label}\n" for label in labels).encode())
        program.stdin.flush()

    def wait_for_check(self, program: subprocess.Popen[bytes]) -> None:
        """Ждёт, пока в PROGRAM_WITH_HUNG_CAMERA начнётся проверка камерой."""
        ready, _, _ = select.select([program.stdout], [], [], 5)
        assert ready, "проверка камерой не началась за 5 секунд"
        assert program.stdout.readline().decode() == "проверка идёт\n"

    def keeps_running(self, program: subprocess.Popen[bytes]) -> bool:
        """True, если за полсекунды программа не закончила работу сама."""
        try:
            program.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            return True
        return False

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
        # Если тест упал, notify-send мог остаться ждать: он дождётся конца файла и закончит работу.
        os.close(os.open(self._folder / "answer", os.O_RDWR))
        sys.stderr.write(self.errors)  # видно, если тест упал
        os.close(self._shown)


@pytest.fixture
def desktop(tmp_path: Path) -> Iterator[Desktop]:
    folder = tmp_path / "bin"
    folder.mkdir()
    # Часы у программы настоящие: вечером вопрос о самочувствии пришёл бы раньше уведомления,
    # которого ждёт тест.
    save(config_dir() / "settings.json", Settings(evening_enabled=False))
    desktop = Desktop(folder)
    yield desktop
    desktop.close()


@pytest.mark.parametrize("request_to_leave", [signal.SIGTERM, signal.SIGINT])
def test_program_without_models_works_until_signal_and_ends_period(
    desktop: Desktop, request_to_leave: signal.Signals
) -> None:
    # arrange: папка моделей пуста, и о том, как их скачать, программа уведомляет при запуске
    models_dir().mkdir()
    program = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()

    # act
    was_running_before_signal = desktop.keeps_running(program)
    program.send_signal(request_to_leave)
    code = desktop.wait_for_exit(program)

    # assert
    assert "uv run sit-tracker setup" in notification
    assert was_running_before_signal
    assert code == 0
    assert "Traceback" not in desktop.errors
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]


def test_second_copy_reports_and_leaves_first_one_alone(desktop: Desktop) -> None:
    # arrange: без моделей программа уведомляет об этом сразу после запуска
    models_dir().mkdir()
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
    # arrange: без моделей программа уведомляет об этом сразу после запуска
    models_dir().mkdir()
    killed = desktop.start(SIT_TRACKER)
    desktop.wait_for_notification()
    killed.kill()
    desktop.wait_for_exit(killed)

    # act
    started = desktop.start(SIT_TRACKER)
    notification = desktop.wait_for_notification()

    # assert: уведомление не о том, что программа уже запущена
    assert "uv run sit-tracker setup" in notification
    assert started.poll() is None


def test_exit_during_hung_check_ends_period_and_leaves_no_lock_file_or_notify_send(
    desktop: Desktop,
) -> None:
    # arrange: сразу после запуска приходит вечерний вопрос, и его notify-send ждёт ответа
    save(config_dir() / "settings.json", Settings(evening_enabled=True, evening_time="00:00"))
    desktop.keep_notifications_waiting()
    program = desktop.start(sys.executable, "-c", PROGRAM_WITH_HUNG_CAMERA)
    notify_send, *_ = desktop.wait_for_notification().split()
    desktop.press(program, "Настройки…", "Проверить камеру")
    desktop.wait_for_check(program)

    # act
    desktop.press(program, "Выход")
    code = desktop.wait_for_exit(program)

    # assert: в XDG_RUNTIME_DIR программа хранит только файл замка
    assert code == 0
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]
    assert not Path("/proc", notify_send).exists()
    assert list(Path(os.environ["XDG_RUNTIME_DIR"]).iterdir()) == []
