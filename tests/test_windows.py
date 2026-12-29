"""Обращения к Windows. Где система подделана, тест идёт и в Linux; остальные — только в Windows."""

import ctypes
import itertools
import os
import subprocess
import sys
import time
import weakref
from collections import defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest

from common import read, windows_only
from sit_tracker import windows
from sit_tracker.presence import Check
from sit_tracker.settings import data_dir
from sit_tracker.windows import CameraChecker, device_in_use, idle_seconds, mic_in_use


@pytest.mark.parametrize(
    ("input_at", "now", "idle"),
    [
        pytest.param(2**32 - 1000, 500, 1.5, id="counter_started_from_zero_after_input"),
        # Счётчик обновляется раз в 10–16 мс, и отметка ввода может оказаться новее него.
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


@pytest.fixture
def dshow(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Поддельный DirectShow вместо того, к которому обращается OpenCV."""
    dshow = Mock()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=dshow), raising=False)
    monkeypatch.setattr(cv2.videoio_registry, "enumerateDevices", dshow.enumerateDevices)
    monkeypatch.setattr(cv2, "VideoCapture", dshow.VideoCapture)
    return dshow


def test_camera_chosen_by_name_is_opened_by_its_directshow_number(
    dshow: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: микрофон занят, но камера свободна и даёт кадры
    dshow.enumerateDevices.return_value = [
        SimpleNamespace(cam_idx=0, cam_name="HP Webcam"),
        SimpleNamespace(cam_idx=3, cam_name="Trust Webcam"),
    ]
    monkeypatch.setattr(windows, "device_in_use", Mock(return_value=False))
    monkeypatch.setattr(windows, "mic_in_use", Mock(return_value=True))
    dshow.VideoCapture.return_value.read.return_value = True, np.full((48, 64, 3), 100, np.uint8)
    checker = CameraChecker(Mock(return_value=(True, 0.9)), clock=itertools.count().__next__)

    # act
    result = checker.check("Trust Webcam")

    # assert: раз кадры есть, занятый микрофон — ещё не видеозвонок
    assert result.check is Check.PERSON
    # В программе проверка идёт в своём потоке, и без CoInitialize OpenCV не нашёл бы там камер.
    assert dshow.mock_calls[:4] == [
        call.CoInitialize(None),
        call.enumerateDevices(cv2.CAP_DSHOW),
        call.CoUninitialize(),
        call.VideoCapture(3, cv2.CAP_DSHOW),
    ]


def test_camera_without_frames_is_busy_while_microphone_is_in_use(
    dshow: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: идёт видеозвонок, а новая Windows 11 о занятой камере в реестре не сообщает
    dshow.enumerateDevices.return_value = [SimpleNamespace(cam_idx=0, cam_name="Trust Webcam")]
    monkeypatch.setattr(windows, "device_in_use", Mock(return_value=False))
    monkeypatch.setattr(windows, "mic_in_use", Mock(return_value=True))
    dshow.VideoCapture.return_value.read.return_value = False, None
    checker = CameraChecker(Mock(), clock=itertools.count().__next__)

    # act
    result = checker.check("Trust Webcam")

    # assert
    assert result.check is Check.BUSY


INACTIVE, ACTIVE, EXPIRED = 0, 1, 2
"""Состояния звуковых сеансов Windows, AudioSessionState."""


@pytest.fixture
def audio(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Поддельная pycaw; включение и выключение COM записывается сюда же."""
    audio = Mock(AudioSessionState=SimpleNamespace(Active=ACTIVE))
    for name in ("AudioSessionState", "AudioUtilities", "DEVICE_STATE", "EDataFlow"):
        monkeypatch.setattr(windows, name, getattr(audio, name), raising=False)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=audio), raising=False)
    return audio


class FakeMicrophone:
    """Микрофон из pycaw; sessions — состояния сеансов записи с него."""

    def __init__(self, sessions: list[int]) -> None:
        self._sessions = sessions

    @property
    def AudioSessionManager(self) -> Self:  # noqa: N802 — имена, как у pycaw
        return self

    def GetSessionEnumerator(self) -> Self:  # noqa: N802
        return self

    def GetCount(self) -> int:  # noqa: N802
        return len(self._sessions)

    def GetSession(self, number: int) -> SimpleNamespace:  # noqa: N802
        return SimpleNamespace(GetState=lambda: self._sessions[number])


@pytest.mark.parametrize(
    ("microphones", "in_use"),
    [
        pytest.param([[INACTIVE], [EXPIRED, ACTIVE]], True, id="second_microphone_is_recorded"),
        pytest.param([[INACTIVE], [EXPIRED]], False, id="nobody_records_any_more"),
    ],
)
def test_microphone_is_in_use_while_some_program_records_from_one_of_microphones(
    audio: Mock, microphones: list[list[int]], in_use: bool
) -> None:
    # arrange
    def get_all_devices(*_: object) -> list[FakeMicrophone]:
        devices = [FakeMicrophone(sessions) for sessions in microphones]
        for device in devices:
            weakref.finalize(device, audio.Release)
        return devices

    audio.AudioUtilities.GetAllDevices.side_effect = get_all_devices

    # act
    answer = mic_in_use()

    # assert: о микрофоне спрашивает и поток проверки камерой, а COM там ещё не включён;
    # Release после CoUninitialize может уронить программу
    assert answer is in_use
    assert audio.mock_calls == [
        call.CoInitialize(None),
        call.AudioUtilities.GetAllDevices(
            audio.EDataFlow.eCapture.value, audio.DEVICE_STATE.ACTIVE.value
        ),
        call.Release(),
        call.Release(),
        call.CoUninitialize(),
    ]


def test_failure_to_learn_about_microphone_means_it_is_free(
    audio: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange: так бывает, когда служба звука выключена
    audio.AudioUtilities.GetAllDevices.side_effect = OSError("audio service is not running")

    # act
    answer = mic_in_use()

    # assert
    assert answer is False
    assert [record.message for record in caplog.records] == ["Не удалось узнать, занят ли микрофон"]


@windows_only(reason="спрашивает настоящую Windows")
def test_question_about_microphones_from_new_thread_does_not_fail(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # act: в новом потоке, как при проверке камерой
    with ThreadPoolExecutor() as pool:
        pool.submit(mic_in_use).result(timeout=30)

    # assert: сам ответ зависит от компьютера, а сбой попал бы в лог
    assert caplog.records == []


CAMERA_PROGRAMS_KEY = r"Software\sit-tracker-tests"
"""Раздел реестра с программами, которые брали камеру; на время теста заменяет настоящий.

В пути программы вместо обратной черты стоит #: черта в реестре разделяет разделы.
"""
ANY_CAMERA = "0"
"""Номер камеры; на ответ он не влияет: какая из камер занята, Windows не сообщает."""


@pytest.fixture
def mark_camera_use(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str, int], None]]:
    """Записывает в раздел для тестов, когда программа перестала снимать; 0 — ещё снимает."""
    monkeypatch.setattr(windows, "CAMERA_USERS", CAMERA_PROGRAMS_KEY)

    def add(program: str, stopped: int) -> None:
        key = rf"HKCU\{CAMERA_PROGRAMS_KEY}\{program}"
        value = ["/v", "LastUsedTimeStop", "/t", "REG_QWORD", "/d", str(stopped)]
        subprocess.run(["reg", "add", key, *value, "/f"], check=True, capture_output=True)

    yield add
    key = rf"HKCU\{CAMERA_PROGRAMS_KEY}"
    subprocess.run(["reg", "delete", key, "/f"], check=True, capture_output=True)


@windows_only(reason="читает настоящий реестр")
@pytest.mark.parametrize(
    "program",
    [
        pytest.param("Zoom_8wekyb3d8bbwe", id="from_store"),
        pytest.param(r"NonPackaged\C:#Zoom.exe", id="not_from_store"),
    ],
)
def test_camera_held_by_another_program_is_in_use(
    mark_camera_use: Callable[[str, int], None], program: str
) -> None:
    # arrange
    mark_camera_use(program, 0)

    # act
    in_use = device_in_use(ANY_CAMERA)

    # assert
    assert in_use is True


@windows_only(reason="читает настоящий реестр")
def test_camera_held_by_this_program_or_already_released_is_not_in_use(
    mark_camera_use: Callable[[str, int], None], caplog: pytest.LogCaptureFixture
) -> None:
    # arrange: в .venv программу выполняет Python, из которого создано окружение
    this_program = sys._base_executable.replace("\\", "#")
    mark_camera_use(rf"NonPackaged\{this_program}", 0)
    # Zoom камеру уже отпустил: время не ноль, а какое — неважно
    mark_camera_use(r"NonPackaged\C:#Zoom.exe", 134112000000000000)

    # act
    in_use = device_in_use(ANY_CAMERA)

    # assert: сбой чтения тоже дал бы False, но он попал бы в лог
    assert in_use is False
    assert caplog.records == []


@windows_only(reason="читает настоящий реестр")
def test_camera_nobody_has_ever_used_is_free(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange: раздел о камере Windows создаёт, когда её берут впервые
    monkeypatch.setattr(windows, "CAMERA_USERS", r"Software\sit-tracker-tests-missing")

    # act
    in_use = device_in_use(ANY_CAMERA)

    # assert: это не сбой, и предупреждать о нём в логе незачем
    assert in_use is False
    assert caplog.records == []


PROGRAM = """
import os, sys
print(os.getpid(), flush=True)
from sit_tracker.__main__ import main
sys.exit(main([]))
"""
"""Программа, которая сначала сообщает номер своего процесса.

Popen знает только номер python.exe из .venv, а тот запускает настоящий Python отдельным
процессом, которому и принадлежат окна.
"""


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
def test_program_records_end_of_sitting_when_windows_session_ends() -> None:
    # arrange: программа при запуске сама начинает период «сидит»; окна у неё настоящие, но
    # невидимые, и о выходе из Windows она узнаёт через них
    environment = os.environ | {"QT_QPA_PLATFORM": "windows"}
    command = [sys.executable, "-c", PROGRAM]
    deadline = time.monotonic() + 30

    # act: программа ещё запускается, и первые сообщения может не получить
    with subprocess.Popen(command, stdout=subprocess.PIPE, env=environment) as program:
        pid = int(program.stdout.readline())
        while program.poll() is None and time.monotonic() < deadline:
            tell_about_end_of_session(pid)
            time.sleep(0.5)
        program.kill()  # если не закончилась сама

    # assert: без этого сообщения период остался бы незакрытым, без end_reason
    assert program.returncode == 0
    assert read(data_dir() / "journal.db", "SELECT kind, end_reason FROM periods") == [
        ("sitting", "quit")
    ]
