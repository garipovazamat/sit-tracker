"""Поиск человека на кадре камеры."""

from pathlib import Path

from cv2.typing import MatLike


class PersonDetector:
    """Ищет на кадре лицо, а если его нет — фигуру человека; мелкие фигуры вдали не считаются."""

    def __init__(self, folder: Path) -> None:
        """Загружает модели из folder; если их там нет или они испорчены — ModelError."""
        raise NotImplementedError

    def find(self, frame: MatLike) -> tuple[bool, float]:
        """Есть ли человек на кадре BGR и уверенность 0..1.

        Уверенность — оценка найденного лица, а если лица нет — лучшая оценка крупной фигуры.
        """
        raise NotImplementedError
