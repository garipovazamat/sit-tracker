"""Модели распознавания: адреса, контрольные суммы и скачивание."""

import hashlib
import http.client
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

_ZOO = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
    "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/"
)
_TIMEOUT_S = 30
"""Сколько ждать ответа сервера, который молчит."""


@dataclass(frozen=True)
class Model:
    """Файл модели с адресом, откуда он скачивается, и его контрольной суммой."""

    file: str
    """Имя файла в папке моделей."""
    url: str
    sha256: str


def _build_zoo_model(path: str, sha256: str) -> Model:
    """Модель OpenCV Zoo по пути в его папке models; имя файла — последняя часть пути."""
    return Model(file=path.rsplit("/", 1)[-1], url=_ZOO + path, sha256=sha256)


FACE = _build_zoo_model(
    "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
"""Поиск лица YuNet."""
PERSON = _build_zoo_model(
    "object_detection_nanodet/object_detection_nanodet_2022nov.onnx",
    "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186",
)
"""Поиск предметов NanoDet, среди них человек."""


class ModelError(Exception):
    """Модели нет, она испорчена или не скачалась."""


def fetch(
    m: Model, folder: Path, opener: Callable[..., IO[bytes]] = urllib.request.urlopen
) -> Path:
    """Скачивает модель в folder, создавая папку, и возвращает путь к файлу.

    Если не удалось, ModelError; недокачанный или подменённый файл в папку не попадает.
    """
    path = folder / m.file
    try:
        with opener(m.url, timeout=_TIMEOUT_S) as response:
            content = response.read()
        if not _is_intact(content, m):
            raise ModelError(f"Контрольная сумма скачанной модели {m.file} не сошлась")
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except (OSError, http.client.HTTPException) as error:
        raise ModelError(f"Модель {m.file} не скачалась в {folder}: {error}") from error
    return path


def verified(m: Model, folder: Path) -> Path | None:
    """Путь к модели в folder, если файл есть и его сумма сходится; иначе None."""
    path = folder / m.file
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return None
    return path if _is_intact(content, m) else None


def _is_intact(content: bytes, m: Model) -> bool:
    return hashlib.sha256(content).hexdigest() == m.sha256
