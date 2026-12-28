"""Поиск человека на снимках настоящими моделями; без моделей эти тесты пропускаются."""

import os
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from sit_tracker.detector import PersonDetector
from sit_tracker.models import FACE, PERSON, ModelError

IMAGES = Path(__file__).parent / "images"
MODELS = Path(os.environ.get("SIT_TRACKER_MODELS", Path.home() / ".local/share/sit-tracker/models"))

needs_models = pytest.mark.skipif(
    not ((MODELS / FACE.file).exists() and (MODELS / PERSON.file).exists()),
    reason=f"в {MODELS} нет моделей распознавания; их папку задаёт SIT_TRACKER_MODELS",
)

# Ожидаемая уверенность для фигуры посчитана расшифровкой nanodet.py из OpenCV Zoo, для лица —
# напрямую cv2.FaceDetectorYN. Допуск 0.03: она немного зависит от того, каким способом кадр
# уменьшен до размера, который принимает модель.


def load_image(name: str) -> MatLike:
    image = cv2.imread(str(IMAGES / name))
    assert image is not None
    return image


@needs_models
def test_person_facing_the_camera_is_found_by_face() -> None:
    # arrange
    frame = load_image("astronaut.png")

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: 0.94 — оценка лица; если бы искали только фигуру, человек тоже нашёлся бы, но с 0.45
    assert answer == (True, pytest.approx(0.94, abs=0.03))


@needs_models
@pytest.mark.parametrize(
    ("brightness_factor", "confidence"),
    [
        # Случай ловит завышенный порог: с порогом 0.5 вместо 0.35 человек не нашёлся бы.
        pytest.param(1.0, 0.49, id="normal_light"),
        # На затемнённом снимке эта модель увереннее. Случай ловит перепутанный порядок цветов
        # при нормировке: было бы 0.48, а при обычном свете разница не видна.
        pytest.param(0.15, 0.58, id="dim_light"),
    ],
)
def test_person_without_visible_face_is_found_by_figure(
    brightness_factor: float, confidence: float
) -> None:
    # arrange: верхние 230 строк снимка — голова, без них остаются плечи и туловище
    frame = (load_image("astronaut.png")[230:] * brightness_factor).astype(np.uint8)

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert
    assert answer == (True, pytest.approx(confidence, abs=0.03))


@needs_models
def test_picture_without_people_has_no_person() -> None:
    # arrange: чашка на столе, саму чашку модель находит с уверенностью 0.65
    frame = load_image("coffee.png")

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert
    assert answer == (False, pytest.approx(0.06, abs=0.03))


@needs_models
def test_too_small_person_is_not_counted() -> None:
    # arrange: человек ростом 25% кадра. Модели находят и лицо (0.76), и фигуру (0.53), но лицо
    # ниже 10% кадра, а фигура ниже 35%: такие находки отбрасываются
    frame = np.full((480, 640, 3), 128, np.uint8)
    frame[360:480, 500:620] = cv2.resize(
        load_image("astronaut.png"), (120, 120), interpolation=cv2.INTER_AREA
    )

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: 0.03 — лучшая оценка среди оставшихся, достаточно крупных рамок
    assert answer == (False, pytest.approx(0.03, abs=0.01))


@needs_models
def test_corrupted_face_model_is_refused(tmp_path: Path) -> None:
    # arrange: FACE — модель лица, она испорчена; PERSON — модель фигуры, она исправна
    (tmp_path / FACE.file).write_bytes(b"garbage")
    shutil.copy(MODELS / PERSON.file, tmp_path)

    # act, assert
    with pytest.raises(ModelError):
        PersonDetector(tmp_path)


@needs_models
def test_missing_figure_model_is_refused(tmp_path: Path) -> None:
    # arrange: скачивание прервали после модели лица FACE, модели фигуры PERSON в папке нет
    shutil.copy(MODELS / FACE.file, tmp_path)

    # act, assert
    with pytest.raises(ModelError):
        PersonDetector(tmp_path)
