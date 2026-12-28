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

# Ожидаемая уверенность для фигуры посчитана расшифровкой nanodet.py из OpenCV Zoo,
# для лица — напрямую cv2.FaceDetectorYN; допуск оставлен на способ сжатия кадра.


def load_image(name: str) -> MatLike:
    image = cv2.imread(str(IMAGES / name))
    assert image is not None
    return image


@needs_models
def test_person_facing_the_camera_is_found_by_face() -> None:
    # arrange: фигуру на этом снимке модель оценивает только в 0.45
    frame = load_image("astronaut.png")

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert
    assert answer == (True, pytest.approx(0.94, abs=0.03))


@needs_models
@pytest.mark.parametrize(
    ("light", "confidence"),
    [
        pytest.param(1.0, 0.49, id="normal_light"),
        pytest.param(0.15, 0.58, id="dim_light"),
    ],
)
def test_person_without_visible_face_is_found_by_figure(light: float, confidence: float) -> None:
    # arrange: верхние 230 строк снимка — голова, без них остаются плечи и туловище
    frame = (load_image("astronaut.png")[230:] * light).astype(np.uint8)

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
def test_small_figure_in_the_background_is_not_a_person() -> None:
    # arrange: человек ростом 25% кадра; модели видят и лицо (0.76), и фигуру (0.53)
    frame = np.full((480, 640, 3), 128, np.uint8)
    frame[360:480, 500:620] = cv2.resize(
        load_image("astronaut.png"), (120, 120), interpolation=cv2.INTER_AREA
    )

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert
    assert answer == (False, pytest.approx(0.03, abs=0.03))


@needs_models
def test_corrupted_model_is_refused(tmp_path: Path) -> None:
    # arrange
    (tmp_path / FACE.file).write_bytes(b"garbage")
    shutil.copy(MODELS / PERSON.file, tmp_path)

    # act, assert
    with pytest.raises(ModelError):
        PersonDetector(tmp_path)


@needs_models
def test_folder_with_only_one_of_two_models_is_refused(tmp_path: Path) -> None:
    # arrange: скачивание прервали после первой модели
    shutil.copy(MODELS / FACE.file, tmp_path)

    # act, assert
    with pytest.raises(ModelError):
        PersonDetector(tmp_path)
