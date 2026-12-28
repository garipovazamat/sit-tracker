"""Заняты ли камера и микрофон другими программами."""

import json
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_PW_DUMP_TIMEOUT_S = 2


def device_in_use(device: str, proc: Path = Path("/proc")) -> bool:
    """Держит ли устройство device, например /dev/video0, другой процесс.

    Процессы других пользователей не видны.
    """
    own = str(os.getpid())
    return any(
        _has_open(process, device)
        for process in proc.iterdir()
        if process.name.isdigit() and process.name != own
    )


def _has_open(process: Path, device: str) -> bool:
    try:
        return any(_points_to(opened, device) for opened in (process / "fd").iterdir())
    except OSError:  # процесс чужого пользователя или уже закончился
        return False


def _points_to(link: Path, target: str) -> bool:
    try:
        return link.readlink() == Path(target)
    except OSError:  # файл закрыли, пока перебирали остальные
        return False


def mic_in_use(run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> bool:
    """Записывает ли сейчас какая-нибудь программа звук с микрофона, по данным PipeWire.

    Если узнать не удалось, False.
    """
    try:
        dump = run(["pw-dump"], capture_output=True, text=True, timeout=_PW_DUMP_TIMEOUT_S)
        return any(_is_recording_mic(item) for item in json.loads(dump.stdout))
    except Exception:  # любой сбой чужой программы не должен мешать предупреждению
        log.warning("Не удалось узнать, занят ли микрофон", exc_info=True)
        return False


def _is_recording_mic(item: dict[str, Any]) -> bool:
    info = item.get("info") or {}
    props = info.get("props") or {}
    return props.get("media.class") == "Audio/Source" and info.get("state") == "running"
