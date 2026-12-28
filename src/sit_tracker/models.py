"""Модели распознавания: адреса, контрольные суммы и скачивание."""

import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

_ZOO = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
    "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/"
)


@dataclass(frozen=True)
class Model:
    """Файл модели с адресом, откуда он скачивается, и его контрольной суммой."""

    file: str
    """Имя файла в папке моделей."""
    url: str
    sha256: str


def _from_zoo(path: str, sha256: str) -> Model:
    """Модель OpenCV Zoo по пути в его папке models; имя файла — последняя часть пути."""
    return Model(file=path.rsplit("/", 1)[-1], url=_ZOO + path, sha256=sha256)


FACE = _from_zoo(
    "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
"""Поиск лица YuNet."""
PERSON = _from_zoo(
    "object_detection_nanodet/object_detection_nanodet_2022nov.onnx",
    "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186",
)
"""Поиск предметов NanoDet; класс 0 — человек."""


class ModelError(Exception):
    """Модели нет, она испорчена или не скачалась."""


def fetch(
    m: Model, folder: Path, opener: Callable[..., IO[bytes]] = urllib.request.urlopen
) -> Path:
    """Скачивает модель в folder, создавая папку, и возвращает путь к файлу.

    Если скачивание оборвалось или сумма не сошлась — ModelError, и в папке ничего не остаётся.
    """
    raise NotImplementedError


def verified(m: Model, folder: Path) -> Path | None:
    """Путь к модели в folder, если файл есть и его сумма сходится; иначе None."""
    raise NotImplementedError
