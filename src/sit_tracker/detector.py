"""Поиск человека на кадре камеры."""

from pathlib import Path

import cv2
import numpy as np
from cv2.typing import MatLike

from sit_tracker.models import FACE, PERSON, Model, ModelError, verified

_THREADS = 4
"""Сколько потоков занимает поиск.

По умолчанию OpenCV берёт все ядра. На 16 ядрах фигура так ищется 0,03 с вместо 0,06, но
процессора уходит вдвое больше: лишние потоки в основном ждут друг друга.
"""

_FACE_WIDTH = 320
"""Ширина, до которой сжимается кадр для поиска лица."""
_FACE_CONFIDENCE = 0.6
_FACE_HEIGHT = 0.1
"""Наименьшая высота лица в долях кадра."""

_FIGURE_CONFIDENCE = 0.5
_FIGURE_HEIGHT = 0.35
"""Наименьшая высота фигуры в долях кадра."""

_NET_SIDE = 640
"""Сторона квадрата, который принимает YOLOX."""
_NET_MARGIN = 114
"""Яркость квадрата вокруг кадра: с такой YOLOX обучали."""
_NET_STRIDES = (8, 16, 32)
"""Шаги трёх сеток YOLOX в точках: в каждой клетке сетки одна рамка и её оценки."""
_CELL_STRIDES = np.repeat(_NET_STRIDES, [(_NET_SIDE // stride) ** 2 for stride in _NET_STRIDES])
"""Шаг сетки для каждой клетки; клетки всех сеток идут подряд, построчно."""
_CELL_ROWS = np.concatenate(
    [np.repeat(np.arange(_NET_SIDE // stride), _NET_SIDE // stride) for stride in _NET_STRIDES]
)
"""Номер строки в сетке для каждой клетки."""


class PersonDetector:
    """Ищет на кадре лицо, а если его нет — фигуру человека; мелкие фигуры вдали не считаются."""

    def __init__(self, folder: Path) -> None:
        """Загружает модели из folder; если их там нет или они испорчены — ModelError."""
        # Настройка общая на процесс и действует в любом его потоке; другой тяжёлой работы
        # у OpenCV в программе нет.
        cv2.setNumThreads(_THREADS)
        self._faces = cv2.FaceDetectorYN.create(
            _find_model(FACE, folder),
            "",
            (_FACE_WIDTH, _FACE_WIDTH),
            score_threshold=_FACE_CONFIDENCE,
        )
        self._figures = cv2.dnn.readNet(_find_model(PERSON, folder))

    def find(self, frame: MatLike) -> tuple[bool, float]:
        """Есть ли человек на кадре BGR и уверенность 0..1.

        Уверенность — оценка найденного лица, а если лица нет — лучшая оценка крупной фигуры.
        """
        face = self._rate_face(frame)
        if face > 0:
            return True, face
        figure = self._rate_figure(frame)
        return figure >= _FIGURE_CONFIDENCE, figure

    def _rate_face(self, frame: MatLike) -> float:
        """Лучшая оценка крупного лица; 0, если такого нет."""
        height, width = frame.shape[:2]
        small_height = round(height * _FACE_WIDTH / width)
        small = cv2.resize(frame, (_FACE_WIDTH, small_height), interpolation=cv2.INTER_AREA)
        self._faces.setInputSize((_FACE_WIDTH, small_height))
        _, faces = self._faces.detect(small)
        if faces is None:
            return 0.0
        # Строка: x, y, ширина, высота, пять точек лица, оценка.
        large = faces[faces[:, 3] >= _FACE_HEIGHT * small_height]
        return float(large[:, 14].max(initial=0.0))

    def _rate_figure(self, frame: MatLike) -> float:
        """Лучшая оценка крупной фигуры человека; 0, если крупных рамок нет."""
        height, width = frame.shape[:2]
        scale = _NET_SIDE / max(height, width)
        # Кадр занимает верхний левый угол квадрата.
        used_height, used_width = round(height * scale), round(width * scale)
        square = np.full((_NET_SIDE, _NET_SIDE, 3), _NET_MARGIN, np.uint8)
        square[:used_height, :used_width] = cv2.resize(frame, (used_width, used_height))
        # Модель ждёт цвета в порядке RGB.
        self._figures.setInput(cv2.dnn.blobFromImage(square, swapRB=True))
        # Строка: x, y, ширина, высота, оценка «здесь есть предмет», оценки 80 классов; первый
        # класс — человек.
        cells = self._figures.forward()[0]
        # Середина рамки отсчитана в шагах сетки от клетки, высота — логарифм числа шагов.
        middle = (cells[:, 1] + _CELL_ROWS) * _CELL_STRIDES
        half = np.exp(cells[:, 3]) * _CELL_STRIDES / 2
        # Части рамки за краем кадра не считаются.
        seen = (middle + half).clip(0, used_height) - (middle - half).clip(0, used_height)
        scores = cells[:, 4] * cells[:, 5]
        return float(scores[seen >= _FIGURE_HEIGHT * used_height].max(initial=0.0))


def _find_model(m: Model, folder: Path) -> str:
    path = verified(m, folder)
    if path is None:
        raise ModelError(f"В {folder} нет модели {m.file}, или она испорчена")
    return str(path)
