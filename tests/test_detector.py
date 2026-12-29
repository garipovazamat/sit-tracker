"""Поиск человека на снимках настоящими моделями; без моделей эти тесты пропускаются."""

import os
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from common import windows_only
from sit_tracker.detector import PersonDetector
from sit_tracker.models import FACE, PERSON, ModelError

IMAGES = Path(__file__).parent / "images"
MODELS = Path(os.environ.get("SIT_TRACKER_MODELS", Path.home() / ".local/share/sit-tracker/models"))

needs_models = pytest.mark.skipif(
    not ((MODELS / FACE.file).exists() and (MODELS / PERSON.file).exists()),
    reason=f"в {MODELS} нет моделей распознавания; их папку задаёт SIT_TRACKER_MODELS",
)

# Ожидаемая уверенность для фигуры посчитана расшифровкой yolox.py из OpenCV Zoo, для лица —
# напрямую cv2.FaceDetectorYN. Допуск 0.03: она немного зависит от того, каким способом кадр
# уменьшен до размера, который принимает модель.


def load_image(name: str) -> MatLike:
    image = cv2.imread(str(IMAGES / name))
    assert image is not None
    return image


def place_on_gray(image: MatLike, height: int) -> MatLike:
    """Серый кадр 640×480, внизу посередине которого стоит image, сжатый до height точек."""
    width = round(image.shape[1] * height / image.shape[0])
    left = (640 - width) // 2
    frame = np.full((480, 640, 3), 128, np.uint8)
    frame[480 - height :, left : left + width] = cv2.resize(
        image, (width, height), interpolation=cv2.INTER_AREA
    )
    return frame


@needs_models
def test_user_is_found_by_face_when_only_head_is_visible() -> None:
    # arrange: в кадре одна голова высотой 29% кадра. Для фигуры это мало, нужно 35%, а лицо
    # в 16% кадра достаточно крупное: ему хватает 10%
    frame = place_on_gray(load_image("astronaut.png")[:200, 130:320], height=140)

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: 0.92 — уверенность для лица; если бы искали только фигуру, было бы (False, 0.00)
    assert answer == (True, pytest.approx(0.92, abs=0.03))


@needs_models
def test_person_without_visible_face_is_found_at_40_percent_of_frame_height() -> None:
    # arrange: верхние 230 строк снимка — голова, без них остаются плечи и туловище; в кадре они
    # занимают 40% высоты. От высоты квадрата 640×640, в котором ищет модель, это только 30%,
    # поэтому с долей, посчитанной от него, человек не нашёлся бы
    frame = place_on_gray(load_image("astronaut.png")[230:], height=192)

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert
    assert answer == (True, pytest.approx(0.94, abs=0.03))


@needs_models
def test_person_without_visible_face_is_found_when_light_shines_into_camera() -> None:
    # arrange: ниже 300-й строки снимка — туловище без головы; свет в объектив оставил от
    # контраста десятую часть
    frame = (load_image("astronaut.png")[300:] * 0.1 + 200).astype(np.uint8)

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: такая уверенность бывает, только если модель получила цвета в порядке RGB и сам
    # кадр, а не сжатый до 320 точек для поиска лица: иначе было бы 0.26 и 0.36, при обычном
    # свете разницы почти нет
    assert answer == (True, pytest.approx(0.57, abs=0.03))


@needs_models
def test_cup_is_not_taken_for_person() -> None:
    # arrange: чашка на столе, саму чашку модель находит с уверенностью 0.84
    frame = load_image("coffee.png")

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: 0.00 — наибольшая уверенность, что на снимке человек
    assert answer == (False, pytest.approx(0.0, abs=0.03))


@needs_models
def test_too_small_person_is_not_counted() -> None:
    # arrange: человек ростом 25% кадра. Модели находят и лицо (0.76), и фигуру (0.86), но лицо
    # ниже 10% кадра, а фигура ниже 35%: такие находки отбрасываются
    frame = place_on_gray(load_image("astronaut.png"), height=120)

    # act
    answer = PersonDetector(MODELS).find(frame)

    # assert: 0.00 — наибольшая уверенность среди оставшихся, достаточно крупных рамок
    assert answer == (False, pytest.approx(0.0, abs=0.03))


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


@needs_models
@windows_only(reason="в Linux OpenCV открывает файл с любым именем")
def test_models_are_loaded_from_folder_with_russian_name(tmp_path: Path) -> None:
    # arrange: в путь к папке программы входит имя пользователя
    folder = tmp_path / "Иван"
    shutil.copytree(MODELS, folder)

    # act
    answer = PersonDetector(folder).find(np.full((480, 640, 3), 128, np.uint8))

    # assert
    assert answer == (False, pytest.approx(0, abs=0.03))
