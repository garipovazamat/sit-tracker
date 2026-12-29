"""Настройки программы и их файл."""

import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class Mode(StrEnum):
    """Режим предупреждений."""

    SOFT = "soft"
    ESCALATING = "escalating"
    HARD = "hard"


@dataclass(frozen=True)
class Settings:
    """Настройки программы; длительности в минутах."""

    limit_min: float = 30
    """Предупреждать после стольких минут непрерывного сидения."""
    repeat_min: float = 5
    """Повторять предупреждение через столько минут."""
    camera_after_min: float = 2
    """Проверять камерой после стольких минут без ввода."""
    camera_every_min: float = 1
    """Повторять проверку камерой через столько минут."""
    confirm_min: float = 1
    """Подтверждать уход в течение стольких минут."""
    no_input_limit_min: float = 120
    """Считать ушедшим после стольких минут без ввода."""
    mode: Mode = Mode.SOFT
    sound_enabled: bool = True
    """Могут ли уведомления быть со звуком."""
    camera: str | None = None
    """Имя камеры; None — первая рабочая."""
    evening_enabled: bool = True
    """Задавать ли вечерний вопрос о самочувствии."""
    evening_time: str = "18:30"
    """Время вечернего вопроса, ЧЧ:ММ."""


RANGES: dict[str, tuple[float, float]] = {
    "limit_min": (1, 240),
    "repeat_min": (1, 60),
    "camera_after_min": (0.5, 30),
    "camera_every_min": (0.5, 30),
    "confirm_min": (0.5, 10),
    "no_input_limit_min": (10, 600),
}
"""Допустимые значения числовых настроек, включая границы."""

_HH_MM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def load(path: Path) -> Settings:
    """Читает настройки; неверное или отсутствующее поле получает значение по умолчанию.

    Нечитаемый файл сохраняется рядом с суффиксом «.bak», и возвращаются настройки по умолчанию.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Settings()
    except ValueError as error:  # сюда входят и ошибки JSON, и ошибки UTF-8
        return _keep_aside(path, error)
    if not isinstance(data, dict):
        return _keep_aside(path, "в файле не объект JSON")
    values: dict[str, Any] = {}  # проверены _checked: тип каждого значения совпадает с полем
    for field in fields(Settings):
        if field.name in data:
            try:
                values[field.name] = _checked(field.name, data[field.name])
            except ValueError:
                log.warning(
                    "Настройка %s=%r неверна, взято значение по умолчанию",
                    field.name,
                    data[field.name],
                )
    return replace(Settings(), **values)


def _keep_aside(path: Path, reason: object) -> Settings:
    """Переименовывает нечитаемый файл настроек в «.bak» и даёт настройки по умолчанию."""
    backup = path.with_name(path.name + ".bak")
    path.replace(backup)
    log.warning("Файл настроек %s не прочитан (%s), он сохранён как %s", path, reason, backup)
    return Settings()


def _checked(name: str, value: object) -> object:
    """Значение поля name из файла в том виде, в каком его хранит Settings.

    Если значение не подходит полю, ValueError.
    """
    match name:
        case _ if name in RANGES:
            low, high = RANGES[name]
            # bool в Python — тоже int, но true вместо числа — ошибка в файле.
            if (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and low <= value <= high
            ):
                return float(value)
        case "mode" if isinstance(value, str):
            return Mode(value)
        case "camera" if value is None or isinstance(value, str):
            return value
        case "sound_enabled" | "evening_enabled" if isinstance(value, bool):
            return value
        case "evening_time" if isinstance(value, str) and _HH_MM.fullmatch(value):
            return value
    raise ValueError(name)


def save(path: Path, s: Settings) -> None:
    """Записывает настройки целиком: файл либо прежний, либо новый."""
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(asdict(s), file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def changed(old: Settings | None, new: Settings) -> dict[str, str]:
    """Поля new, отличающиеся от old, со значениями в виде текста; без old — все поля.

    Числа пишутся без лишнего «.0», логические значения — true и false, отсутствие камеры —
    пустой строкой.
    """
    return {
        field.name: _as_text(getattr(new, field.name))
        for field in fields(Settings)
        if old is None or getattr(old, field.name) != getattr(new, field.name)
    }


def _as_text(value: object) -> str:
    match value:
        case None:
            return ""
        case bool():
            return json.dumps(value)
        case int() | float():
            return f"{value:g}"
        case _:
            return str(value)


def data_dir() -> Path:
    """Папка журнала и моделей; создаётся, если её нет."""
    return _program_dir("XDG_DATA_HOME", Path(".local", "share"))


def config_dir() -> Path:
    """Папка настроек; создаётся, если её нет."""
    return _program_dir("XDG_CONFIG_HOME", Path(".config"))


def _program_dir(variable: str, default_in_home: Path) -> Path:
    """Папка программы внутри той, что задана в variable; в Windows — внутри LOCALAPPDATA."""
    if sys.platform == "win32":
        variable, default_in_home = "LOCALAPPDATA", Path("AppData", "Local")
    base = os.environ.get(variable) or Path.home() / default_in_home
    folder = Path(base) / "sit-tracker"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
