"""Модели: скачивание с проверкой контрольной суммы и проверка уже скачанного файла."""

import hashlib
import http.client
import io
import urllib.error
from pathlib import Path
from unittest.mock import ANY, Mock, call

import pytest

from sit_tracker.models import Model, ModelError, fetch, verified


class BrokenResponse(io.RawIOBase):
    """Ответ сервера, который передаёт начало файла received, а затем обрывается ошибкой error."""

    def __init__(self, received: bytes, error: Exception) -> None:
        self._read_part = Mock(side_effect=[received, error])

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: memoryview) -> int:
        part = self._read_part()
        buffer[: len(part)] = part
        return len(part)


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
    assert opener.mock_calls == [call("https://example.test/models/tiny.onnx", timeout=ANY)]
    # С timeout=None скачивание с зависшего сервера ждало бы вечно.
    assert opener.call_args.kwargs["timeout"] > 0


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
            Mock(return_value=BrokenResponse(b"wei", ConnectionResetError(104, "reset by peer"))),
            id="connection_reset",
        ),
        pytest.param(
            Mock(return_value=BrokenResponse(b"wei", http.client.IncompleteRead(b"wei", 4))),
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


def test_failure_to_save_the_model_raises_model_error(tmp_path: Path) -> None:
    # arrange: на месте файла модели лежит папка, поэтому записать его нельзя, как при полном
    # диске или без прав на папку; эта ошибка не зависит от того, кто запустил тест
    (tmp_path / "tiny.onnx").mkdir()
    model = Model(
        file="tiny.onnx",
        url="https://example.test/models/tiny.onnx",
        sha256=hashlib.sha256(b"weights").hexdigest(),
    )
    opener = Mock(return_value=io.BytesIO(b"weights"))

    # act, assert
    with pytest.raises(ModelError):
        fetch(model, tmp_path, opener=opener)


def test_missing_file_or_file_with_wrong_checksum_is_not_a_model(tmp_path: Path) -> None:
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
