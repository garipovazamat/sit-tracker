"""Камеры компьютера и проверка камерой, есть ли человек перед компьютером."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
from cv2.typing import MatLike

from sit_tracker.media import device_in_use
from sit_tracker.presence import Check

log = logging.getLogger(__name__)

_SETTLE_S = 1
"""Сколько камера настраивает яркость после включения."""
_FRAMES = 4
"""Сколько кадров смотрит проверка."""
_MIN_BRIGHTNESS = 12
"""Средняя яркость кадров из 255, ниже которой человека не разглядеть."""


@dataclass(frozen=True)
class Camera:
    """Камера, которая снимает кадры."""

    name: str
    """Имя, которое сообщает драйвер."""
    device: str
    """Узел устройства, например /dev/video0."""


def list_cameras(sys_dir: Path = Path("/sys/class/video4linux")) -> list[Camera]:
    """Камеры компьютера по порядку узлов; узлы, с которых не снимаются кадры, не входят."""
    nodes = [
        node for node in sys_dir.glob("video[0-9]*") if (node / "index").read_text().strip() == "0"
    ]
    nodes.sort(key=lambda node: int(node.name.removeprefix("video")))
    # Драйвер обрезает длинное имя по байтам и может разрезать букву.
    return [
        Camera((node / "name").read_text("utf-8", errors="replace").strip(), f"/dev/{node.name}")
        for node in nodes
    ]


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
    return cv2.VideoCapture(device, cv2.CAP_V4L2)


class CameraChecker:
    """Проверка камерой: включить, дать настроиться, снять кадры, выключить и поискать человека."""

    def __init__(
        self,
        find: Callable[[MatLike], tuple[bool, float]],
        open_capture: Callable[[str], Capture] = _open_v4l2,
        in_use: Callable[[str], bool] = device_in_use,
        cameras: Callable[[], list[Camera]] = list_cameras,
        clock: Callable[[], float] = time.monotonic,
        mic_in_use: Callable[[], bool] = lambda: False,
    ) -> None:
        """mic_in_use нужен там, где in_use узнаёт не обо всех занятых камерах."""
        self._find = find
        self._open_capture = open_capture
        self._in_use = in_use
        self._cameras = cameras
        self._clock = clock
        self._mic_in_use = mic_in_use
        # Две проверки сразу делили бы камеру и модели OpenCV.
        self._checking = threading.Lock()

    def check(self, name: str | None, keep_frame: bool = False) -> CheckResult:
        """Проверяет камеру с именем name, а если такой нет или name None — первую.

        Не бросает исключений и ждёт конца проверки, начатой в другом потоке.
        """
        with self._checking:
            started = self._clock()
            try:
                check, confidence, frame = self._look(name)
            except Exception:
                log.exception("Проверка камерой прервана ошибкой")
                check, confidence, frame = Check.UNAVAILABLE, None, None
            seconds = self._clock() - started
        return CheckResult(check, confidence, seconds, frame if keep_frame else None)

    def _look(self, name: str | None) -> tuple[Check, float | None, MatLike | None]:
        """Ответ, уверенность и кадр, по которому дан ответ."""
        cameras = self._cameras()
        if not cameras:
            log.warning("Камер нет")
            return Check.UNAVAILABLE, None, None
        device = next((c.device for c in cameras if c.name == name), cameras[0].device)
        if self._in_use(device):
            return Check.BUSY, None, None
        frames = self._take_frames(device)
        if frames is None:
            # Камеру могли занять уже после первого вопроса. А занятый микрофон — признак
            # видеозвонка только теперь: некоторые программы держат его постоянно.
            if self._in_use(device) or self._mic_in_use():
                return Check.BUSY, None, None
            log.warning("Камера %s не даёт кадров", device)
            return Check.UNAVAILABLE, None, None
        if np.mean(frames) < _MIN_BRIGHTNESS:
            log.warning("Кадры камеры %s слишком тёмные", device)
            return Check.UNAVAILABLE, None, frames[-1]
        best = 0.0
        for frame in frames:
            found, confidence = self._find(frame)
            if found:
                return Check.PERSON, confidence, frame
            best = max(best, confidence)
        return Check.EMPTY, best, frames[-1]

    def _take_frames(self, device: str) -> list[MatLike] | None:
        """Снимает кадры после настройки яркости и выключает камеру; None — кадров нет."""
        capture = self._open_capture(device)
        try:
            frames: list[MatLike] = []
            settled = self._clock() + _SETTLE_S
            while len(frames) < _FRAMES:
                settling = self._clock() < settled
                ok, frame = capture.read()
                if not ok or frame is None:
                    return None
                if not settling:
                    frames.append(frame)
            return frames
        finally:
            capture.release()
