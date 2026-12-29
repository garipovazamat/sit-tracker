"""Общие фикстуры тестов и окружение, в котором тесты не видны пользователю."""

import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from sit_tracker.journal import Journal

# Qt и D-Bus читают окружение один раз на процесс, поэтому оно задаётся до всех тестов.
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
# В Windows Qt без экрана сама шрифтов не находит.
os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"


@pytest.fixture(autouse=True)
def isolated_user_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Направляет папки программ во временный каталог, чтобы тесты не писали в домашнюю папку."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "isolated_config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "isolated_data"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "isolated_runtime"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "isolated_local"))


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "journal.db"


@pytest.fixture
def journal(db_path: Path) -> Iterator[Journal]:
    with closing(Journal(db_path)) as journal:
        yield journal
