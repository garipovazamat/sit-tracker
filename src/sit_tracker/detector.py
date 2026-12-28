"""Поиск человека на кадре камеры."""

from pathlib import Path

import cv2
import numpy as np
from cv2.typing import MatLike
from numpy.typing import NDArray

from sit_tracker.models import FACE, PERSON, Model, ModelError, verified

_WIDTH = 320
"""Ширина, до которой сжимается кадр перед поиском."""

_FACE_CONFIDENCE = 0.6
_FACE_HEIGHT = 0.1
"""Наименьшая высота лица в долях кадра."""

_FIGURE_CONFIDENCE = 0.35
_FIGURE_HEIGHT = 0.35
"""Наименьшая высота фигуры в долях кадра."""

_NET_SIDE = 416
"""Сторона квадрата, который принимает NanoDet."""
_NET_MEAN = np.array([103.53, 116.28, 123.675], np.float32)
_NET_STD = np.array([57.375, 57.12, 58.395], np.float32)
_NET_STRIDES = (8, 16, 32)
"""Шаги трёх сеток NanoDet в точках: в каждой клетке сетки свои оценки классов и своя рамка."""
_NET_CLASSES = 80
_NET_PERSON = 0
"""Номер класса «человек»."""
_NET_BINS = 8
"""Расстояние от клетки до стороны рамки — распределение по стольким целым числам шагов."""


class PersonDetector:
    """Ищет на кадре лицо, а если его нет — фигуру человека; мелкие фигуры вдали не считаются."""

    def __init__(self, folder: Path) -> None:
        """Загружает модели из folder; если их там нет или они испорчены — ModelError."""
        self._faces = cv2.FaceDetectorYN.create(
            _find_model(FACE, folder), "", (_WIDTH, _WIDTH), score_threshold=_FACE_CONFIDENCE
        )
        self._figures = cv2.dnn.readNet(_find_model(PERSON, folder))

    def find(self, frame: MatLike) -> tuple[bool, float]:
        """Есть ли человек на кадре BGR и уверенность 0..1.

        Уверенность — оценка найденного лица, а если лица нет — лучшая оценка крупной фигуры.
        """
        height, width = frame.shape[:2]
        small = cv2.resize(
            frame, (_WIDTH, round(height * _WIDTH / width)), interpolation=cv2.INTER_AREA
        )
        face = self._rate_face(small)
        if face > 0:
            return True, face
        figure = self._rate_figure(small)
        return figure >= _FIGURE_CONFIDENCE, figure

    def _rate_face(self, image: MatLike) -> float:
        """Лучшая оценка крупного лица; 0, если такого нет."""
        height, width = image.shape[:2]
        self._faces.setInputSize((width, height))
        _, faces = self._faces.detect(image)
        if faces is None:
            return 0.0
        # Строка: x, y, ширина, высота, пять точек лица, оценка.
        large = faces[faces[:, 3] >= _FACE_HEIGHT * height]
        return float(large[:, 14].max(initial=0.0))

    def _rate_figure(self, image: MatLike) -> float:
        """Лучшая оценка крупной фигуры человека; 0, если крупных рамок нет."""
        height, width = image.shape[:2]
        scale = _NET_SIDE / max(height, width)
        # Кадр занимает верхний левый угол квадрата, остальное чёрное.
        used_height, used_width = round(height * scale), round(width * scale)
        square = np.zeros((_NET_SIDE, _NET_SIDE, 3), np.float32)
        square[:used_height, :used_width] = cv2.resize(image, (used_width, used_height))
        self._figures.setInput(cv2.dnn.blobFromImage((square - _NET_MEAN) / _NET_STD))
        outputs = self._figures.forward(self._figures.getUnconnectedOutLayersNames())
        # Порядок выходов зависит от версии OpenCV, поэтому таблицы различаются по размеру.
        tables = {output.shape[-2:]: output.reshape(output.shape[-2:]) for output in outputs}

        best = 0.0
        for stride in _NET_STRIDES:
            cells = (_NET_SIDE // stride) ** 2
            scores = tables[cells, _NET_CLASSES][:, _NET_PERSON]
            heights = _measure_heights(tables[cells, 4 * _NET_BINS], stride, used_height)
            large = heights >= _FIGURE_HEIGHT * used_height
            best = max(best, float(scores[large].max(initial=0.0)))
        return best


def _measure_heights(
    boxes: NDArray[np.floating], stride: int, used_height: int
) -> NDArray[np.floating]:
    """Высоты рамок одной сетки NanoDet в точках, без частей за верхним и нижним краем кадра."""
    side_cells = _NET_SIDE // stride
    # Стороны рамки: левая, верхняя, правая, нижняя.
    weights = np.exp(boxes.reshape(-1, 4, _NET_BINS))
    distances = weights @ np.arange(_NET_BINS) / weights.sum(axis=2) * stride
    centers = np.repeat(np.arange(side_cells), side_cells) * stride + (stride - 1) / 2
    top = (centers - distances[:, 1]).clip(0, used_height)
    bottom = (centers + distances[:, 3]).clip(0, used_height)
    heights: NDArray[np.floating] = bottom - top
    return heights


def _find_model(m: Model, folder: Path) -> str:
    path = verified(m, folder)
    if path is None:
        raise ModelError(f"В {folder} нет модели {m.file}, или она испорчена")
    return str(path)
