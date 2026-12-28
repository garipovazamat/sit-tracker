"""Заняты ли камера и микрофон другими программами."""

import subprocess
from collections.abc import Callable
from pathlib import Path


def device_in_use(device: str, proc: Path = Path("/proc")) -> bool:
    """Держит ли устройство device, например /dev/video0, другой процесс.

    Процессы других пользователей не видны.
    """
    raise NotImplementedError


def mic_in_use(run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> bool:
    """Записывает ли сейчас какая-нибудь программа звук с микрофона, по данным PipeWire.

    Если узнать не удалось, False.
    """
    raise NotImplementedError
