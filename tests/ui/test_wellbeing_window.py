"""Окно вечернего вопроса."""

import pytest

from sit_tracker.ui.wellbeing_window import WellbeingWindow
from ui_common import click, field

pytestmark = pytest.mark.usefixtures("qapp")


def test_answer_is_three_ratings_in_order_back_neck_head() -> None:
    # arrange
    window = WellbeingWindow()
    answers: list[tuple[int, int, int]] = []
    window.answered.connect(lambda *answer: answers.append(answer))
    window.show()

    # act
    field(window, "Спина").setValue(3)
    field(window, "Шея").setValue(5)
    field(window, "Голова").setValue(10)
    click(window, "Сохранить")

    # assert
    assert answers == [(3, 5, 10)]
    assert window.isVisible() is False


def test_skipped_question_gives_no_answer() -> None:
    # arrange
    window = WellbeingWindow()
    answers: list[tuple[int, int, int]] = []
    window.answered.connect(lambda *answer: answers.append(answer))
    window.show()
    field(window, "Спина").setValue(3)

    # act
    click(window, "Пропустить")

    # assert
    assert answers == []
    assert window.isVisible() is False
