"""Камеры компьютера и проверка камерой, есть ли человек перед компьютером."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cv2.typing import MatLike

from sit_tracker.media import device_in_use
from sit_tracker.presence import Check


@dataclass(frozen=True)
class Camera:
    """Камера, которая снимает кадры."""

    name: str
    """Имя, которое сообщает драйвер."""
    device: str
    """Узел устройства, например /dev/video0."""


def list_cameras(sys_dir: Path = Path("/sys/class/video4linux")) -> list[Camera]:
    """Камеры компьютера по порядку узлов; служебные узлы тех же камер не входят."""
    raise NotImplementedError


@dataclass(frozen=True)
class CheckResult:
    """Ответ проверки камерой."""

    check: Check
    confidence: float | None
    """Уверенность поиска человека 0..1; None — до поиска дело не дошло."""
    seconds: float
    """Сколько длилась проверка."""
    frame: MatLike | None = None
    """Кадр с человеком, а если человека нет — последний снятый; None — кадр не просили."""


class Capture(Protocol):
    """Включённая камера: то, чем проверка пользуется у cv2.VideoCapture."""

    def read(self) -> tuple[bool, MatLike | None]: ...

    def release(self) -> None: ...


def _open_v4l2(device: str) -> Capture:
    """Включает камеру; если она не открылась, её кадры не читаются."""
    raise NotImplementedError


class CameraChecker:
    """Проверка камерой: включить, дать настроиться, снять кадры, выключить и поискать человека."""

    def __init__(
        self,
        find: Callable[[MatLike], tuple[bool, float]],
        open_capture: Callable[[str], Capture] = _open_v4l2,
        in_use: Callable[[str], bool] = device_in_use,
        cameras: Callable[[], list[Camera]] = list_cameras,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        raise NotImplementedError

    def check(self, name: str | None, keep_frame: bool = False) -> CheckResult:
        """Проверяет камеру с именем name, а если такой нет или name None — первую.

        Исключений не бросает: проверка, которая не удалась, — тоже ответ.
        """
        raise NotImplementedError
