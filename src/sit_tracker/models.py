"""Модели распознавания: адреса, контрольные суммы и скачивание."""

import hashlib
import http.client
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

_TIMEOUT_S = 30
"""Сколько ждать ответа сервера, который молчит."""


@dataclass(frozen=True)
class Model:
    """Файл модели с адресом, откуда он скачивается, и его контрольной суммой."""

    file: str
    """Имя файла в папке моделей."""
    url: str
    sha256: str


FACE = Model(
    file="face_detection_yunet_2023mar.onnx",
    url=(
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx"
    ),
    sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
"""Поиск лица YuNet."""
PERSON = Model(
    file="object_detection_yolox_2022nov.onnx",
    # Страница самой OpenCV. Хранилище GitHub, где лежит модель лица, отдавало этот файл
    # по 30 КБ/с, то есть 20 минут.
    url=(
        "https://huggingface.co/opencv/object_detection_yolox/resolve/"
        "78c368f74ce73ee28fc7a1be418a598c71b58b52/object_detection_yolox_2022nov.onnx"
    ),
    sha256="c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
)
"""Поиск предметов YOLOX-S, среди них человек."""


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
