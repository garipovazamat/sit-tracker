"""Общие фикстуры тестов."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_user_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Направляет XDG-папки во временный каталог, чтобы тесты не писали в домашнюю папку."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "isolated_config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "isolated_data"))
