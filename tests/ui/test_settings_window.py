"""Окно настроек: поля, сохранение без потерь и проверка камеры.

Язык системы здесь английский (ui/conftest.py), а числа в окне всё равно пишутся с запятой.
"""

import numpy as np
import pytest
from PySide6.QtCore import QTime
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QTimeEdit

from sit_tracker.camera import Camera, CheckResult
from sit_tracker.presence import Check
from sit_tracker.settings import Mode, Settings
from sit_tracker.ui.settings_window import SettingsWindow
from ui_common import button, click, field, label_texts

pytestmark = pytest.mark.usefixtures("qapp")


def shown_frame(window: SettingsWindow) -> QLabel:
    """Место в окне, где показывается кадр."""
    return window.findChild(QLabel, "frame")


def test_fields_show_current_settings() -> None:
    # arrange: ни одно значение не совпадает с тем, что показало бы незаполненное поле
    settings = Settings(
        limit_min=45,
        repeat_min=7,
        camera_after_min=3.5,
        camera_every_min=1.5,
        confirm_min=2,
        no_input_limit_min=90,
        mode=Mode.HARD,
        sound_enabled=True,
        camera="Trust Webcam",
        evening_enabled=True,
        evening_time="21:15",
    )

    # act
    window = SettingsWindow(settings, [Camera("Trust Webcam", "/dev/video0")])

    # assert
    assert {
        label: field(window, label).text()
        for label in (
            "Предупреждать после",
            "Повторять каждые",
            "Проверять камерой после бездействия",
            "Повторять проверку камерой каждые",
            "Подтверждать уход в течение",
            "Считать ушедшим без ввода через",
        )
    } == {
        "Предупреждать после": "45 мин",
        "Повторять каждые": "7 мин",
        "Проверять камерой после бездействия": "3,5 мин",
        "Повторять проверку камерой каждые": "1,5 мин",
        "Подтверждать уход в течение": "2 мин",
        "Считать ушедшим без ввода через": "90 мин",
    }
    assert field(window, "Режим предупреждений").currentText() == "Жёстко"
    assert field(window, "Звук уведомлений").isChecked() is True
    assert field(window, "Камера").currentText() == "Trust Webcam"
    assert field(window, "Вечерний вопрос").isChecked() is True
    assert window.findChild(QTimeEdit).text() == "21:15"


def test_saved_settings_match_fields() -> None:
    # arrange
    window = SettingsWindow(
        Settings(
            limit_min=30,
            repeat_min=5,
            camera_after_min=2,
            camera_every_min=1,
            confirm_min=1,
            no_input_limit_min=120,
            mode=Mode.SOFT,
            sound_enabled=True,
            camera=None,
            evening_enabled=False,
            evening_time="18:30",
        ),
        [Camera("Trust Webcam", "/dev/video0")],
    )
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()

    # act
    field(window, "Предупреждать после").setValue(2.5)
    field(window, "Повторять каждые").setValue(7)
    field(window, "Проверять камерой после бездействия").setValue(3.5)
    field(window, "Повторять проверку камерой каждые").setValue(0.5)
    field(window, "Подтверждать уход в течение").setValue(2)
    field(window, "Считать ушедшим без ввода через").setValue(90)
    field(window, "Режим предупреждений").setCurrentText("Жёстко")
    field(window, "Звук уведомлений").setChecked(False)
    field(window, "Камера").setCurrentText("Trust Webcam")
    field(window, "Вечерний вопрос").setChecked(True)
    window.findChild(QTimeEdit).setTime(QTime(21, 15))
    click(window, "Сохранить")

    # assert
    assert saved == [
        Settings(
            limit_min=2.5,
            repeat_min=7,
            camera_after_min=3.5,
            camera_every_min=0.5,
            confirm_min=2,
            no_input_limit_min=90,
            mode=Mode.HARD,
            sound_enabled=False,
            camera="Trust Webcam",
            evening_enabled=True,
            evening_time="21:15",
        )
    ]
    assert window.isVisible() is False


def test_untouched_value_too_precise_for_its_field_is_saved_exactly() -> None:
    # arrange
    window = SettingsWindow(Settings(limit_min=2.3333, repeat_min=5), cameras=[])
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()

    # act
    shown = field(window, "Предупреждать после").text()
    field(window, "Повторять каждые").setValue(7)
    click(window, "Сохранить")

    # assert
    assert shown == "2,33 мин"
    assert saved == [Settings(limit_min=2.3333, repeat_min=7)]


def test_each_duration_field_has_limits_of_its_setting() -> None:
    # act
    window = SettingsWindow(Settings(), cameras=[])

    # assert: у каждого поля свои границы; значение за ними из файла настроек не прочиталось бы
    assert {
        label: (field(window, label).minimum(), field(window, label).maximum())
        for label in (
            "Предупреждать после",
            "Повторять каждые",
            "Проверять камерой после бездействия",
            "Повторять проверку камерой каждые",
            "Подтверждать уход в течение",
            "Считать ушедшим без ввода через",
        )
    } == {
        "Предупреждать после": (1, 240),
        "Повторять каждые": (1, 60),
        "Проверять камерой после бездействия": (0.5, 30),
        "Повторять проверку камерой каждые": (0.5, 30),
        "Подтверждать уход в течение": (0.5, 10),
        "Считать ушедшим без ввода через": (10, 600),
    }


@pytest.mark.parametrize(
    ("typed", "limit_min"),
    [
        pytest.param("2,5", 2.5, id="comma"),
        pytest.param("2.5", 2.5, id="dot"),
    ],
)
def test_typed_number_is_saved(typed: str, limit_min: float) -> None:
    # arrange
    window = SettingsWindow(Settings(limit_min=30), cameras=[])
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()
    limit = field(window, "Предупреждать после")

    # act
    limit.selectAll()
    QTest.keyClicks(limit, typed)
    click(window, "Сохранить")

    # assert
    assert saved == [Settings(limit_min=limit_min)]


def test_typed_number_below_minimum_is_replaced_with_minimum() -> None:
    # arrange
    window = SettingsWindow(Settings(limit_min=30), cameras=[])
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()
    limit = field(window, "Предупреждать после")

    # act: порог не бывает меньше 1 минуты
    limit.selectAll()
    QTest.keyClicks(limit, "0,5")
    click(window, "Сохранить")

    # assert
    assert saved == [Settings(limit_min=1)]


def test_cancelled_changes_are_not_saved() -> None:
    # arrange
    window = SettingsWindow(Settings(limit_min=30), cameras=[])
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()
    field(window, "Предупреждать после").setValue(45)

    # act
    click(window, "Отмена")

    # assert
    assert saved == []
    assert window.isVisible() is False


def test_chosen_camera_that_is_disconnected_stays_in_list_and_is_kept() -> None:
    # arrange
    window = SettingsWindow(
        Settings(camera="Trust Webcam"), cameras=[Camera("HP Webcam", "/dev/video0")]
    )
    saved: list[Settings] = []
    window.saved.connect(saved.append)
    window.show()
    cameras = field(window, "Камера")

    # act
    offered = [cameras.itemText(index) for index in range(cameras.count())]
    chosen = cameras.currentText()
    click(window, "Сохранить")

    # assert
    assert offered == ["Первая рабочая", "HP Webcam", "Trust Webcam (не подключена)"]
    assert chosen == "Trust Webcam (не подключена)"
    assert saved == [Settings(camera="Trust Webcam")]


def test_camera_chosen_in_field_is_checked_and_button_is_blocked_until_answer() -> None:
    # arrange
    window = SettingsWindow(Settings(camera=None), [Camera("Trust Webcam", "/dev/video0")])
    asked: list[str | None] = []
    window.test_camera.connect(asked.append)
    window.show()

    # act
    click(window, "Проверить камеру")
    enabled_before_answer = button(window, "Проверить камеру").isEnabled()
    window.show_check(CheckResult(Check.PERSON, confidence=0.9, seconds=1.2))
    enabled_after_answer = button(window, "Проверить камеру").isEnabled()
    field(window, "Камера").setCurrentText("Trust Webcam")
    click(window, "Проверить камеру")

    # assert: None — «Первая рабочая»
    assert asked == [None, "Trust Webcam"]
    assert enabled_before_answer is False
    assert enabled_after_answer is True


@pytest.mark.parametrize(
    ("check", "seconds", "text"),
    [
        pytest.param(Check.PERSON, 1.24, "Вижу человека (1,2 с)", id="person"),
        pytest.param(Check.EMPTY, 2.0, "Никого не вижу (2,0 с)", id="empty"),
        pytest.param(Check.BUSY, 0.04, "Камера занята другой программой (0,0 с)", id="busy"),
        pytest.param(
            Check.UNAVAILABLE, 0.3, "Камера недоступна или слишком темно (0,3 с)", id="unavailable"
        ),
    ],
)
def test_check_answer_is_shown_with_its_duration(check: Check, seconds: float, text: str) -> None:
    # arrange
    window = SettingsWindow(Settings(), cameras=[])
    window.show()

    # act
    window.show_check(CheckResult(check, confidence=None, seconds=seconds))

    # assert
    assert text in label_texts(window)


def test_frame_is_shown_in_true_colors_and_dropped_when_window_closes() -> None:
    # arrange: в кадре OpenCV каналы идут в порядке «синий, зелёный, красный»
    red_frame = np.full((480, 640, 3), (0, 0, 255), dtype=np.uint8)
    window = SettingsWindow(Settings(), cameras=[])
    window.show()

    # act
    window.show_check(CheckResult(Check.PERSON, confidence=0.9, seconds=1.2, frame=red_frame))
    shown = shown_frame(window).pixmap().toImage()
    window.close()

    # assert
    assert shown.pixelColor(shown.rect().center()).name() == "#ff0000"
    assert shown_frame(window).pixmap().isNull()


def test_frame_that_comes_after_window_closed_is_not_kept() -> None:
    # arrange
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    window = SettingsWindow(Settings(), cameras=[])
    window.show()
    click(window, "Проверить камеру")
    window.close()

    # act
    window.show_check(CheckResult(Check.PERSON, confidence=0.9, seconds=1.2, frame=frame))

    # assert
    assert shown_frame(window).pixmap().isNull()


def test_new_answer_replaces_text_and_frame_of_previous_one() -> None:
    # arrange
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    window = SettingsWindow(Settings(), cameras=[])
    window.show()
    window.show_check(CheckResult(Check.PERSON, confidence=0.9, seconds=1.2, frame=frame))
    before = label_texts(window)

    # act
    window.show_check(CheckResult(Check.BUSY, confidence=None, seconds=0.1, frame=None))

    # assert
    assert "Вижу человека (1,2 с)" in before
    assert "Вижу человека (1,2 с)" not in label_texts(window)
    assert "Камера занята другой программой (0,1 с)" in label_texts(window)
    assert shown_frame(window).pixmap().isNull()
