"""Команда setup: библиотека для Qt, скачивание моделей и ярлык."""

import ctypes
import hashlib
import io
import sys
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

from common import BrokenResponse, linux_only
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
    # Контрольная сумма сходится, только если скачано ровно это содержимое.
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


@linux_only(reason="libxcb-cursor нужна Qt только в Linux")
def test_without_library_nothing_is_downloaded_and_command_that_installs_it_is_printed(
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
def test_models_installed_with_program_are_not_downloaded(
    server: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: пакет .deb кладёт модели в папку самой программы
    models = tmp_path / "program" / "models"
    models.mkdir(parents=True)
    (models / "face.onnx").write_bytes(b"face weights")
    (models / "person.onnx").write_bytes(b"person weights")
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "program"))

    # act
    code = main(["setup"])

    # assert
    assert code == 0
    assert requested(server) == []


@pytest.mark.usefixtures("load_library")
@pytest.mark.parametrize(
    ("installed", "downloaded"),
    [
        pytest.param(
            {"person.onnx": b"person weights"}, ["https://example.test/face.onnx"], id="missing"
        ),
        pytest.param(
            {"face.onnx": b"face weights", "person.onnx": b"garbage"},
            ["https://example.test/person.onnx"],
            id="damaged",
        ),
    ],
)
def test_setup_downloads_only_model_that_is_missing_or_damaged(
    server: Mock, installed: dict[str, bytes], downloaded: list[str]
) -> None:
    # arrange
    (data_dir() / "models").mkdir()
    for name, content in installed.items():
        (data_dir() / "models" / name).write_bytes(content)

    # act
    code = main(["setup"])

    # assert
    assert code == 0
    assert requested(server) == downloaded
    assert installed_models() == {"face.onnx": b"face weights", "person.onnx": b"person weights"}


@linux_only(reason="в Windows ярлык делает установщик")
@pytest.mark.usefixtures("load_library", "server")
def test_shortcut_starts_program_from_folder_where_setup_was_run_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # arrange: после первой установки папку программы перенесли
    monkeypatch.setattr(sys, "executable", "/home/user/old/.venv/bin/python")
    main(["setup"])
    monkeypatch.setattr(sys, "executable", "/home/user/new/.venv/bin/python")

    # act
    code = main(["setup"])

    # assert
    assert code == 0
    text = shortcut().read_text(encoding="utf-8")
    assert "Name=Учёт сидения" in text.splitlines()
    assert 'Exec="/home/user/new/.venv/bin/sit-tracker"' in text.splitlines()
    assert "/home/user/old" not in text


@linux_only(reason="в Windows ярлык делает установщик")
@pytest.mark.usefixtures("load_library", "server")
def test_special_characters_of_path_are_escaped_in_shortcut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # arrange: все знаки, которым в ярлыке нужно экранирование; % среди них нет, потому что
    # программу с ним в пути GNOME не запускает при любой записи
    monkeypatch.setattr(sys, "executable", r'/home/user/мои $"`\программы/.venv/bin/python')

    # act
    main(["setup"])

    # assert: ярлык GNOME разбирает дважды, как файл и как команду, поэтому каждая обратная
    # черта команды в файле удвоена
    lines = shortcut().read_text(encoding="utf-8").splitlines()
    assert r'Exec="/home/user/мои \\$\\"\\`\\\\программы/.venv/bin/sit-tracker"' in lines


@pytest.mark.usefixtures("load_library")
def test_interrupted_download_is_reported_and_leaves_only_whole_models(
    server: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    # arrange: первая модель скачивается целиком, на середине второй связь обрывается
    server.open.side_effect = [
        io.BytesIO(b"face weights"),
        BrokenResponse(b"person", ConnectionResetError(104, "reset by peer")),
    ]

    # act
    code = main(["setup"])

    # assert
    assert code == 1
    assert "Модель person.onnx не скачалась" in capsys.readouterr().out
    assert installed_models() == {"face.onnx": b"face weights"}


@pytest.mark.usefixtures("server")
def test_setup_in_windows_only_downloads_models(
    load_library: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: libxcb-cursor в Windows нет и не нужна
    monkeypatch.setattr(sys, "platform", "win32")
    load_library.side_effect = OSError("libxcb-cursor.so.0")

    # act
    code = main(["setup"])

    # assert
    assert code == 0
    assert installed_models() == {"face.onnx": b"face weights", "person.onnx": b"person weights"}
    assert list(tmp_path.rglob("*.desktop")) == []
