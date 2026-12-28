"""Команда setup: библиотека для Qt, скачивание моделей и ярлык."""

import ctypes
import hashlib
import io
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

from sit_tracker import setup_cmd
from sit_tracker.__main__ import main
from sit_tracker.models import Model
from sit_tracker.settings import data_dir


@pytest.fixture
def load_library(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Загрузка системных библиотек; по умолчанию любая библиотека есть."""
    load = Mock()
    monkeypatch.setattr(ctypes, "CDLL", load)
    return load


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Сервер моделей face.onnx и person.onnx: open(url) отвечает содержимым файла."""
    models = tuple(
        Model(
            f"{name}.onnx", f"https://example.test/{name}.onnx", hashlib.sha256(content).hexdigest()
        )
        for name, content in (("face", b"face weights"), ("person", b"person weights"))
    )
    monkeypatch.setattr(setup_cmd, "MODELS", models)
    server = Mock()
    server.open.side_effect = lambda url, *_: io.BytesIO(
        {
            "https://example.test/face.onnx": b"face weights",
            "https://example.test/person.onnx": b"person weights",
        }[url]
    )
    monkeypatch.setattr(urllib.request, "_opener", server)
    return server


def requested(server: Mock) -> list[str]:
    """Адреса, с которых скачивали."""
    return [call.args[0] for call in server.open.mock_calls]


def installed_models() -> dict[str, bytes]:
    """Содержимое папки моделей."""
    return {path.name: path.read_bytes() for path in (data_dir() / "models").glob("*")}


def shortcut() -> Path:
    return data_dir().parent / "applications" / "sit-tracker.desktop"


def test_missing_library_is_reported_with_command_that_installs_it(
    load_library: Mock, server: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    # arrange
    load_library.side_effect = OSError("libxcb-cursor.so.0: cannot open shared object file")

    # act
    code = main(["setup"])

    # assert
    assert code == 1
    assert "sudo apt install libxcb-cursor0" in capsys.readouterr().out
    assert requested(server) == []


@pytest.mark.usefixtures("load_library")
def test_setup_downloads_only_models_that_are_missing_or_damaged(server: Mock) -> None:
    # arrange: модель лица целая, модель человека испорчена
    models = data_dir() / "models"
    models.mkdir()
    (models / "face.onnx").write_bytes(b"face weights")
    (models / "person.onnx").write_bytes(b"garbage")

    # act
    code = main(["setup"])

    # assert
    assert code == 0
    assert requested(server) == ["https://example.test/person.onnx"]
    assert installed_models() == {"face.onnx": b"face weights", "person.onnx": b"person weights"}


@pytest.mark.usefixtures("load_library", "server")
def test_shortcut_starts_program_from_environment_where_setup_was_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # arrange: в пути есть пробел и знак процента, у которого в ярлыке особый смысл
    monkeypatch.setattr(sys, "executable", "/home/user/мои 100% программы/.venv/bin/python")

    # act: повторная установка заменяет ярлык
    codes = [main(["setup"]), main(["setup"])]

    # assert
    assert codes == [0, 0]
    lines = shortcut().read_text(encoding="utf-8").splitlines()
    assert "Name=Учёт сидения" in lines
    assert 'Exec="/home/user/мои 100%% программы/.venv/bin/sit-tracker"' in lines


@pytest.mark.usefixtures("load_library")
def test_failed_download_is_reported_and_leaves_no_file(
    server: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    # arrange
    server.open.side_effect = urllib.error.URLError("Temporary failure in name resolution")

    # act
    code = main(["setup"])

    # assert
    assert code == 1
    assert "face.onnx" in capsys.readouterr().out
    assert installed_models() == {}
