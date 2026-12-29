"""Обращения к Windows. Где система подделана, тест идёт и в Linux; остальные — только в Windows."""

import ctypes
import itertools
import os
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import suppress
from ctypes import wintypes
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QObject, Signal

from common import read, windows_only
from sit_tracker import windows
from sit_tracker.camera import CameraChecker
from sit_tracker.presence import Check
from sit_tracker.settings import data_dir
from sit_tracker.windows import (
    Notifier,
    device_in_use,
    idle_seconds,
    list_cameras,
    mic_in_use,
    open_camera,
)


@pytest.mark.parametrize(
    ("input_at", "now", "idle"),
    [
        pytest.param(2**32 - 1000, 500, 1.5, id="counter_started_from_zero_after_input"),
        pytest.param(1016, 1000, 0.0, id="input_is_marked_slightly_ahead_of_counter"),
    ],
)
def test_recent_input_is_not_taken_for_long_absence(
    monkeypatch: pytest.MonkeyPatch, input_at: int, now: int, idle: float
) -> None:
    # arrange: счётчик Windows — миллисекунды в 32 битах, через 49,7 суток он идёт с нуля
    def get_last_input_info(info: Any) -> int:
        info._obj.dwTime = input_at
        return 1

    windll = Mock()
    windll.user32.GetLastInputInfo = get_last_input_info
    windll.kernel32.GetTickCount.return_value = now
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)

    # act
    answer = idle_seconds()

    # assert
    assert answer == idle


@windows_only(reason="время без ввода сообщает настоящая Windows")
def test_idle_time_is_known_and_not_longer_than_computer_is_on() -> None:
    # act
    idle = idle_seconds()

    # assert: в Windows monotonic отсчитывает время с запуска компьютера
    assert idle is not None
    assert 0 <= idle <= time.monotonic()


def test_camera_chosen_by_name_is_opened_by_its_directshow_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # arrange
    system = Mock()
    system.enumerateDevices.return_value = [
        SimpleNamespace(cam_idx=0, cam_name="HP Webcam"),
        SimpleNamespace(cam_idx=1, cam_name="Trust Webcam"),
    ]
    system.VideoCapture.return_value.read.return_value = True, np.full((48, 64, 3), 100, np.uint8)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=system), raising=False)
    monkeypatch.setattr(cv2.videoio_registry, "enumerateDevices", system.enumerateDevices)
    monkeypatch.setattr(cv2, "VideoCapture", system.VideoCapture)
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.9)),
        open_capture=open_camera,
        in_use=Mock(return_value=False),
        cameras=list_cameras,
        clock=itertools.count().__next__,
    )

    # act
    result = checker.check("Trust Webcam")

    # assert: проверка идёт в своём потоке, и без CoInitialize OpenCV не нашёл бы там камер
    assert result.check is Check.PERSON
    assert system.mock_calls[:4] == [
        call.CoInitialize(None),
        call.enumerateDevices(cv2.CAP_DSHOW),
        call.CoUninitialize(),
        call.VideoCapture(1, cv2.CAP_DSHOW),
    ]


TEST_STORE = r"Software\sit-tracker-tests"
"""Раздел реестра, который на время теста заменяет настоящий."""


def add_to_registry(program: str, name: str, kind: str, value: str) -> None:
    """Записывает значение name программы, например webcam\\NonPackaged\\C:#Zoom.exe."""
    key = rf"HKCU\{TEST_STORE}\{program}"
    subprocess.run(
        ["reg", "add", key, "/v", name, "/t", kind, "/d", value, "/f"],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def consent_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Пустой раздел реестра вместо того, где Windows отмечает камеру и микрофон."""
    monkeypatch.setattr(windows, "CONSENT_STORE", TEST_STORE)
    yield
    subprocess.run(["reg", "delete", rf"HKCU\{TEST_STORE}", "/f"], check=True, capture_output=True)


@windows_only(reason="читает настоящий реестр")
@pytest.mark.usefixtures("consent_store")
@pytest.mark.parametrize(
    ("used", "camera_and_mic"),
    [
        pytest.param(r"webcam\Zoom_8wekyb3d8bbwe", (True, False), id="camera_by_store_program"),
        pytest.param(r"webcam\NonPackaged\C:#Zoom.exe", (True, False), id="camera"),
        pytest.param(r"microphone\NonPackaged\C:#Zoom.exe", (False, True), id="microphone"),
    ],
)
def test_device_held_by_another_program_is_in_use(
    used: str, camera_and_mic: tuple[bool, bool]
) -> None:
    # arrange: конец использования 0 — программа ещё держит устройство; AppInstaller камеру не
    # брал, и времени у него нет; раздела microphone нет, пока микрофон никто не брал
    add_to_registry(r"webcam\AppInstaller_8wekyb3d8bbwe", "Value", "REG_SZ", "Allow")
    add_to_registry(used, "LastUsedTimeStop", "REG_QWORD", "0")

    # act
    in_use = device_in_use("0"), mic_in_use()

    # assert
    assert in_use == camera_and_mic


@windows_only(reason="читает настоящий реестр")
@pytest.mark.usefixtures("consent_store")
def test_camera_held_by_this_program_or_already_released_is_not_in_use() -> None:
    # arrange: в .venv программу выполняет Python, из которого создано окружение
    this_program = sys._base_executable.replace("\\", "#")
    add_to_registry(rf"webcam\NonPackaged\{this_program}", "LastUsedTimeStop", "REG_QWORD", "0")
    add_to_registry(
        r"webcam\NonPackaged\C:#Zoom.exe", "LastUsedTimeStop", "REG_QWORD", "134112000000000000"
    )

    # act
    in_use = device_in_use("0")

    # assert
    assert in_use is False


class FakeTrayIcon(QObject):
    """Иконка в трее, которая запоминает уведомления вместо того, чтобы их показывать."""

    messageClicked = Signal()  # noqa: N815 — имя, как у QSystemTrayIcon

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[tuple[str, str]] = []

    def showMessage(self, title: str, text: str) -> None:  # noqa: N802 — имя, как у QSystemTrayIcon
        self.shown.append((title, text))


@pytest.mark.parametrize(
    ("sent", "clicked"),
    [
        pytest.param([("evening", "Ответить")], ["evening"], id="with_action"),
        pytest.param(
            [("evening", "Ответить"), ("reminder", None)], [], id="without_action_after_one_with_it"
        ),
    ],
)
def test_click_is_signalled_only_for_notification_with_action(
    sent: list[tuple[str, str | None]], clicked: list[str]
) -> None:
    # arrange
    icon = FakeTrayIcon()
    notifier = Notifier()
    notifier.show_through(icon)
    clicks: list[str] = []
    notifier.clicked.connect(clicks.append)
    for key, action in sent:
        notifier.send(key, "Заголовок", "", action=action)

    # act: Windows не говорит, какое уведомление нажато, а на экране — последнее
    icon.messageClicked.emit()

    # assert
    assert clicks == clicked


def test_special_characters_are_shown_as_they_are() -> None:
    # arrange: программа экранирует текст, потому что GNOME читает его как разметку
    icon = FakeTrayIcon()
    notifier = Notifier()
    notifier.show_through(icon)

    # act
    notifier.send("export", "Журнал выгружен", "Папка R&amp;D &lt;1&gt;")

    # assert
    assert icon.shown == [("Журнал выгружен", "Папка R&D <1>")]


PROGRAM = """
import os, sys
print(os.getpid(), flush=True)
from sit_tracker.__main__ import main
sys.exit(main([]))
"""
"""Программа, которая сначала сообщает номер своего процесса: в .venv её запускает ещё один."""

type StartProgram = Callable[[], subprocess.Popen[bytes]]


@pytest.fixture
def start_program() -> Iterator[StartProgram]:
    """Запускает программу с настоящими, но невидимыми окнами; после теста она завершается."""
    started: list[subprocess.Popen[bytes]] = []

    def start() -> subprocess.Popen[bytes]:
        environment = os.environ | {"QT_QPA_PLATFORM": "windows"}
        started.append(
            subprocess.Popen(
                [sys.executable, "-c", PROGRAM], stdout=subprocess.PIPE, env=environment
            )
        )
        return started[-1]

    yield start
    for program in started:
        program.kill()
        program.communicate(timeout=10)


def read_periods() -> list[tuple[Any, ...]]:
    return read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods")


def tell_about_end_of_session(pid: int) -> None:
    """Сообщает всем окнам процесса pid о выходе из сеанса, как это делает Windows."""
    user32 = ctypes.windll.user32
    windows_of: defaultdict[int, list[int]] = defaultdict(list)

    def remember(window: int, _: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        windows_of[owner.value].append(window)
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(callback(remember), 0)
    query_end_session, end_session, logoff, abort_if_hung = 0x11, 0x16, 0x80000000, 2
    for message, ending in ((query_end_session, 0), (end_session, 1)):
        for window in windows_of[pid]:
            user32.SendMessageTimeoutW(
                wintypes.HWND(window), message, ending, logoff, abort_if_hung, 5000, None
            )


@windows_only(reason="посылает сообщения настоящим окнам Windows")
def test_end_of_windows_session_ends_period(start_program: StartProgram) -> None:
    # arrange
    program = start_program()
    pid = int(program.stdout.readline())
    deadline = time.monotonic() + 60

    # act: программа ещё запускается, и первые сообщения может не получить
    while program.poll() is None:
        assert time.monotonic() < deadline, "программа не закончила работу за минуту"
        tell_about_end_of_session(pid)
        time.sleep(0.5)

    # assert
    assert program.returncode == 0
    assert read_periods() == [("sitting", "quit")]


@windows_only(reason="файл замка в Windows лежит в другой папке")
def test_second_copy_in_windows_leaves_first_one_alone(start_program: StartProgram) -> None:
    # arrange
    first = start_program()
    deadline = time.monotonic() + 60
    periods: list[tuple[Any, ...]] = []
    while not periods:
        assert time.monotonic() < deadline, "программа не начала период за минуту"
        time.sleep(0.5)
        with suppress(sqlite3.OperationalError):  # журнала ещё нет
            periods = read_periods()

    # act
    code = start_program().wait(timeout=60)

    # assert: открывая журнал, вторая копия закрыла бы период первой как прерванный сбоем
    assert code == 0
    assert first.poll() is None
    assert read_periods() == [("sitting", None)]
