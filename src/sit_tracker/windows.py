"""То, что программа узнаёт у Windows и просит у неё; в Linux это делают camera, media и другие."""

import ctypes
import html
import logging
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike
from PySide6.QtCore import QObject, Signal

from sit_tracker import camera
from sit_tracker.camera import Camera, Capture
from sit_tracker.ui.texts import APP_NAME

if sys.platform == "win32":  # тесты загружают модуль и в Linux, а этих библиотек там нет
    import winreg

    from pycaw.constants import DEVICE_STATE, AudioSessionState, EDataFlow
    from pycaw.utils import AudioUtilities
    from windows_toasts import InteractableWindowsToaster, Toast, ToastAudio, ToastButton
    from windows_toasts.register_hkey_aumid import register_hkey

# Вызовов Windows mypy в других системах не знает и модуль там не проверяет.
assert sys.platform == "win32" or not TYPE_CHECKING

log = logging.getLogger(__name__)

AUMID = "sit-tracker"
"""Имя, под которым Windows знает программу, когда та показывает уведомления."""
CAMERA_USERS = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
)
"""Раздел реестра пользователя, где Windows отмечает, какие программы и когда брали камеру."""

_INPUT_AHEAD_MS = 60_000
"""На сколько отметка последнего ввода может обогнать счётчик времени."""


class _LastInput(ctypes.Structure):
    """LASTINPUTINFO; dwTime — отметка последнего ввода по счётчику GetTickCount."""

    _fields_ = (("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD))


def idle_seconds() -> float | None:
    """Сколько секунд не было мыши и клавиатуры; None — узнать не удалось."""
    last = _LastInput(ctypes.sizeof(_LastInput))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
        return None
    # Счётчик 32-битный и через 49,7 суток идёт с нуля; разность по модулю этого не замечает.
    idle_ms: int = (ctypes.windll.kernel32.GetTickCount() - last.dwTime) % 2**32
    return 0.0 if idle_ms > 2**32 - _INPUT_AHEAD_MS else idle_ms / 1000


@contextmanager
def _com() -> Iterator[None]:
    """Включает COM в потоке: без него Windows не отвечает о камерах и микрофонах.

    Декоратор, а не with внутри функции: объекты COM из её переменных должны исчезнуть раньше,
    чем он выключится, иначе программа может упасть.
    """
    ctypes.windll.ole32.CoInitialize(None)
    try:
        yield
    finally:
        ctypes.windll.ole32.CoUninitialize()


@_com()
def list_cameras() -> list[Camera]:
    """Камеры компьютера; device — номер камеры в DirectShow."""
    devices = cv2.videoio_registry.enumerateDevices(cv2.CAP_DSHOW)
    return [Camera(device.cam_name, str(device.cam_idx)) for device in devices]


def _open_camera(device: str) -> Capture:
    return cv2.VideoCapture(int(device), cv2.CAP_DSHOW)


def device_in_use(device: str) -> bool:  # noqa: ARG001 — какая из камер занята, Windows не сообщает
    """Занята ли какая-нибудь камера другой программой; если узнать не удалось, False."""
    own = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    ctypes.windll.kernel32.GetModuleFileNameW(None, own, len(own))
    own_key = "\\" + own.value.replace("\\", "#").casefold()
    try:
        return any(not key.casefold().endswith(own_key) for key in _find_active(CAMERA_USERS))
    except FileNotFoundError:  # камеру ещё никто не брал
        return False
    except OSError:
        log.warning("Не удалось узнать, занята ли камера", exc_info=True)
        return False


def _find_active(path: str) -> Iterator[str]:
    """Разделы программ внутри path, которые держат устройство сейчас: время конца у них — 0."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        subkeys, values, _ = winreg.QueryInfoKey(key)
        if ("LastUsedTimeStop", 0, winreg.REG_QWORD) in (
            winreg.EnumValue(key, number) for number in range(values)
        ):
            yield path
        for number in range(subkeys):
            yield from _find_active(rf"{path}\{winreg.EnumKey(key, number)}")


@_com()
def mic_in_use() -> bool:
    """Записывает ли сейчас какая-нибудь программа звук с микрофона.

    Если узнать не удалось, False.
    """
    try:
        for microphone in AudioUtilities.GetAllDevices(
            EDataFlow.eCapture.value, DEVICE_STATE.ACTIVE.value
        ):
            sessions = microphone.AudioSessionManager.GetSessionEnumerator()
            for number in range(sessions.GetCount()):
                if sessions.GetSession(number).GetState() == AudioSessionState.Active:
                    return True
    except Exception:  # любой сбой чужой программы не должен мешать предупреждению
        log.warning("Не удалось узнать, занят ли микрофон", exc_info=True)
    return False


class CameraChecker(camera.CameraChecker):
    """Проверка камерой через DirectShow."""

    def __init__(
        self,
        find: Callable[[MatLike], tuple[bool, float]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # В новых Windows 11 занятой камеры в реестре не видно, поэтому нужен и микрофон.
        super().__init__(find, _open_camera, device_in_use, list_cameras, clock, mic_in_use)


class Notifier(QObject):
    """Показывает уведомления Windows; их сбой попадает только в лог."""

    clicked = Signal(str)
    """Нажато уведомление с действием; значение — его key."""

    def send(
        self,
        key: str,
        title: str,
        body: str,
        sound: bool = False,
        action: str | None = None,
    ) -> None:
        """Показывает уведомление вместо прежнего с тем же key.

        body — разметка, как и в GNOME; action — подпись кнопки.
        """
        try:
            register_hkey(AUMID, APP_NAME)
            InteractableWindowsToaster(APP_NAME, AUMID).show_toast(
                Toast(
                    [title, html.unescape(body)],
                    tag=key,
                    audio=ToastAudio(silent=not sound),
                    actions=[] if action is None else [ToastButton(content=action)],
                    # Нажатие приходит в чужом потоке; сигнал передаёт его в поток получателя.
                    on_activated=None if action is None else lambda _: self.clicked.emit(key),
                    on_failed=lambda failure: log.warning(
                        "Уведомление не показано, код %d", failure.error_code
                    ),
                )
            )
        except Exception:  # сбой чужой программы не должен мешать этой
            log.warning("Уведомление не показано", exc_info=True)
