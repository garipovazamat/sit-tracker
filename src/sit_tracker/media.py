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
        return any(_is_recording_mic(item) for item in _read_objects(dump.stdout))
    except Exception:  # любой сбой чужой программы не должен мешать предупреждению
        log.warning("Не удалось узнать, занят ли микрофон", exc_info=True)
        return False


def _read_objects(dump: str) -> list[dict[str, Any]]:
    """Последнее известное состояние каждого объекта PipeWire из вывода pw-dump.

    Если за время работы pw-dump объекты меняются, он печатает подряд несколько массивов JSON;
    запись из более позднего заменяет прежнюю с тем же id.
    """
    decoder = json.JSONDecoder()
    latest: dict[int, dict[str, Any]] = {}
    rest = dump.lstrip()
    while True:  # хотя бы один массив есть всегда: пустой вывод — это сбой
        objects, end = decoder.raw_decode(rest)
        latest.update((item["id"], item) for item in objects)
        rest = rest[end:].lstrip()
        if not rest:
            return list(latest.values())


def _is_recording_mic(item: dict[str, Any]) -> bool:
    info = item.get("info") or {}
    props = info.get("props") or {}
    return props.get("media.class") == "Audio/Source" and info.get("state") == "running"
