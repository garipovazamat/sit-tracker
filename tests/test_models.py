"""Модели: скачивание с проверкой контрольной суммы и проверка уже скачанного файла."""

import hashlib
import http.client
import io
import urllib.error
from pathlib import Path
from unittest.mock import ANY, MagicMock, Mock, call

import pytest

from sit_tracker.models import Model, ModelError, fetch, verified


def dropped_response(error: Exception) -> MagicMock:
    """Ответ сервера, чтение которого обрывается ошибкой error."""
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.side_effect = error
    return response


def test_downloaded_model_is_saved_under_its_name(tmp_path: Path) -> None:
    # arrange: папки для моделей ещё нет
    folder = tmp_path / "models"
    model = Model(
        file="tiny.onnx",
        url="https://example.test/models/tiny.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )
    opener = Mock(return_value=io.BytesIO(b"weights"))

    # act
    path = fetch(model, folder, opener=opener)

    # assert
    assert path == folder / "tiny.onnx"
    assert path.read_bytes() == b"weights"
    assert list(folder.iterdir()) == [path]
    assert verified(model, folder) == path
    # timeout: скачивание с зависшим сервером не ждёт вечно
    assert opener.mock_calls == [call("https://example.test/models/tiny.onnx", timeout=ANY)]


def test_download_with_wrong_checksum_leaves_nothing(tmp_path: Path) -> None:
    # arrange
    model = Model(
        file="tiny.onnx",
        url="https://example.test/models/tiny.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )
    opener = Mock(return_value=io.BytesIO(b"substituted weights"))

    # act
    with pytest.raises(ModelError):
        fetch(model, tmp_path, opener=opener)

    # assert
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "opener",
    [
        pytest.param(
            Mock(side_effect=urllib.error.URLError("Temporary failure in name resolution")),
            id="no_network",
        ),
        pytest.param(
            Mock(return_value=dropped_response(ConnectionResetError(104, "reset by peer"))),
            id="connection_reset",
        ),
        pytest.param(
            Mock(return_value=dropped_response(http.client.IncompleteRead(b"wei", 4))),
            id="server_closed_early",
        ),
    ],
)
def test_failed_download_leaves_nothing(tmp_path: Path, opener: Mock) -> None:
    # arrange
    model = Model(
        file="tiny.onnx",
        url="https://example.test/models/tiny.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )

    # act
    with pytest.raises(ModelError):
        fetch(model, tmp_path, opener=opener)

    # assert
    assert list(tmp_path.iterdir()) == []


def test_model_that_cannot_be_written_is_a_model_error(tmp_path: Path) -> None:
    # arrange: в папку нельзя писать
    folder = tmp_path / "models"
    folder.mkdir(mode=0o500)
    model = Model(
        file="tiny.onnx",
        url="https://example.test/models/tiny.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )
    opener = Mock(return_value=io.BytesIO(b"weights"))

    # act, assert
    with pytest.raises(ModelError):
        fetch(model, folder, opener=opener)


def test_missing_or_different_file_is_not_a_model(tmp_path: Path) -> None:
    # arrange
    (tmp_path / "corrupted.onnx").write_bytes(b"garbage")
    corrupted = Model(
        file="corrupted.onnx",
        url="https://example.test/models/corrupted.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )
    missing = Model(
        file="missing.onnx",
        url="https://example.test/models/missing.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )

    # act
    found = {"corrupted": verified(corrupted, tmp_path), "missing": verified(missing, tmp_path)}

    # assert
    assert found == {"corrupted": None, "missing": None}
