"""Список камер и проверка камерой с поддельной камерой, снимающей 4 кадра в секунду."""

from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from sit_tracker.camera import Camera, CameraChecker, CheckResult, list_cameras
from sit_tracker.presence import Check


def shot(brightness: int) -> MatLike:
    """Кадр, залитый одной яркостью."""
    return np.full((48, 64, 3), brightness, np.uint8)


WARMING_UP = [shot(0)] * 4
"""Первая секунда съёмки: камера ещё не настроила яркость, кадры чёрные."""


class FakeCamera:
    """Включённая камера: отдаёт кадры по порядку, каждый за 0.25 с по часам clock.

    None вместо кадра — кадр не прочитался.
    """

    def __init__(self, frames: Sequence[MatLike | None]) -> None:
        self._frames = iter(frames)
        self._now = 0.0
        self.released = False

    def clock(self) -> float:
        return self._now

    def read(self) -> tuple[bool, MatLike | None]:
        self._now += 0.25
        frame = next(self._frames)
        return frame is not None, frame

    def release(self) -> None:
        self.released = True


def answer_by_brightness(
    answers: dict[int, tuple[bool, float]],
) -> Callable[[MatLike], tuple[bool, float]]:
    """Поддельный поиск человека: по яркости кадра — есть ли человек и уверенность."""
    return lambda frame: answers[int(frame.max())]


def test_person_seen_only_on_the_last_of_four_frames_is_found() -> None:
    # arrange
    camera = FakeCamera([*WARMING_UP, shot(100), shot(101), shot(102), shot(103)])
    checker = CameraChecker(
        find=answer_by_brightness(
            {100: (False, 0.1), 101: (False, 0.2), 102: (False, 0.1), 103: (True, 0.8)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.PERSON, confidence=0.8, seconds=2.0, frame=None)
    assert camera.released is True


def test_nobody_on_any_frame_is_empty_with_the_highest_confidence() -> None:
    # arrange: средняя яркость четырёх кадров ровно 12 — ещё достаточно светло
    camera = FakeCamera([*WARMING_UP, shot(1), shot(2), shot(3), shot(42)])
    checker = CameraChecker(
        find=answer_by_brightness(
            {1: (False, 0.1), 2: (False, 0.3), 3: (False, 0.2), 42: (False, 0.1)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.EMPTY, confidence=0.3, seconds=2.0, frame=None)


def test_too_dark_room_is_unavailable_rather_than_empty() -> None:
    # arrange: средняя яркость четырёх кадров 11, хотя один из них светлый
    camera = FakeCamera([*WARMING_UP, shot(1), shot(2), shot(3), shot(38)])
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.02)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=2.0, frame=None)


def test_camera_held_by_another_program_is_busy_and_is_not_opened() -> None:
    # arrange
    open_capture = Mock()
    checker = CameraChecker(
        find=Mock(),
        open_capture=open_capture,
        in_use=Mock(return_value=True),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=0.0, frame=None)
    assert open_capture.mock_calls == []


def test_camera_taken_by_another_program_just_before_opening_is_busy(tmp_path: Path) -> None:
    # arrange: настоящий OpenCV не может открыть узел, которого нет
    checker = CameraChecker(
        find=Mock(),
        in_use=Mock(side_effect=[False, True]),
        cameras=lambda: [Camera("Webcam", str(tmp_path / "video0"))],
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=0.0, frame=None)


def test_camera_taken_by_another_program_while_reading_is_busy() -> None:
    # arrange
    camera = FakeCamera([*WARMING_UP, shot(100), None])
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.9)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(side_effect=[False, True]),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=1.5, frame=None)
    assert camera.released is True


def test_camera_unplugged_while_reading_is_unavailable() -> None:
    # arrange
    camera = FakeCamera([*WARMING_UP, shot(100), None])
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.9)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(side_effect=[False, False]),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=1.5, frame=None)


def test_camera_is_released_when_reading_raises() -> None:
    # arrange
    camera = Mock()
    camera.read.side_effect = cv2.error("cannot decode the frame")
    checker = CameraChecker(
        find=Mock(),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=0.0, frame=None)
    assert camera.release.mock_calls == [call()]


@pytest.mark.parametrize(
    ("cameras", "find"),
    [
        pytest.param(Mock(return_value=[]), Mock(return_value=(True, 0.9)), id="no_cameras"),
        pytest.param(
            Mock(side_effect=OSError(19, "No such device")),
            Mock(return_value=(True, 0.9)),
            id="camera_list_not_readable",
        ),
        pytest.param(
            Mock(return_value=[Camera("Webcam", "/dev/video0")]),
            Mock(side_effect=cv2.error("bad model")),
            id="recognition_failed",
        ),
    ],
)
def test_check_that_cannot_be_done_is_unavailable(cameras: Mock, find: Mock) -> None:
    # arrange
    camera = FakeCamera([*WARMING_UP, shot(100), shot(100), shot(100), shot(100)])
    checker = CameraChecker(
        find=find,
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=cameras,
        clock=camera.clock,
    )

    # act
    result = checker.check(None)

    # assert
    assert (result.check, result.confidence) == (Check.UNAVAILABLE, None)


def test_second_check_waits_until_the_first_is_over() -> None:
    # arrange: пока включается камера Front, из другого потока запрошена проверка камеры Side
    frames = [*WARMING_UP, shot(100), shot(100), shot(100), shot(100)]
    camera = FakeCamera([*frames, *frames])
    side_checks: list[Future[CheckResult]] = []
    finished_too_early: set[Future[CheckResult]] = set()

    def open_front() -> FakeCamera:
        side_checks.append(pool.submit(checker.check, "Side"))
        finished_too_early.update(wait(side_checks, timeout=0.05).done)
        return camera

    open_by_device = {"/dev/video0": open_front, "/dev/video2": lambda: camera}
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.8)),
        open_capture=lambda device: open_by_device[device](),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Front", "/dev/video0"), Camera("Side", "/dev/video2")],
        clock=camera.clock,
    )

    # act
    with ThreadPoolExecutor() as pool:
        front = checker.check("Front")
        side = side_checks[0].result(timeout=5)

    # assert
    assert finished_too_early == set()
    assert [front.check, side.check] == [Check.PERSON, Check.PERSON]


def test_frame_with_the_person_is_returned_only_on_request() -> None:
    # arrange: человек только на втором из четырёх кадров
    person_frame = shot(101)
    frames = [*WARMING_UP, shot(100), person_frame, shot(102), shot(103)]
    camera = FakeCamera([*frames, *frames])
    checker = CameraChecker(
        find=answer_by_brightness(
            {100: (False, 0.1), 101: (True, 0.8), 102: (False, 0.1), 103: (False, 0.1)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    unrequested = checker.check(None, keep_frame=False).frame
    requested = checker.check(None, keep_frame=True).frame

    # assert
    assert unrequested is None
    assert requested is person_frame


@pytest.mark.parametrize(
    ("brightness", "check"),
    [
        pytest.param(100, Check.EMPTY, id="nobody"),
        pytest.param(5, Check.UNAVAILABLE, id="too_dark"),
    ],
)
def test_requested_frame_without_a_person_is_the_last_one(brightness: int, check: Check) -> None:
    # arrange
    last = shot(brightness)
    camera = FakeCamera([*WARMING_UP, shot(brightness), shot(brightness), shot(brightness), last])
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(None, keep_frame=True)

    # assert
    assert result.check is check
    assert result.frame is last


@pytest.mark.parametrize(
    ("name", "device"),
    [
        pytest.param("Side", "/dev/video2", id="connected"),
        pytest.param("Unplugged", "/dev/video0", id="missing_replaced_by_first"),
    ],
)
def test_camera_chosen_by_name_is_checked(name: str, device: str) -> None:
    # arrange
    in_use = Mock(return_value=False)
    camera = FakeCamera([*WARMING_UP, shot(100), shot(100), shot(100), shot(100)])
    open_capture = Mock(return_value=camera)
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=open_capture,
        in_use=in_use,
        cameras=lambda: [Camera("Front", "/dev/video0"), Camera("Side", "/dev/video2")],
        clock=camera.clock,
    )

    # act
    checker.check(name)

    # assert
    assert in_use.mock_calls == [call(device)]
    assert open_capture.mock_calls == [call(device)]


def test_cameras_are_listed_in_numeric_order_without_service_nodes(tmp_path: Path) -> None:
    # arrange: у камеры Front два узла, кадры снимает только узел с index 0
    nodes = {
        "video10": ("Side\n", "0\n"),
        "video2": ("Front\n", "0\n"),
        "video3": ("Front\n", "1\n"),
    }
    for node, (name, index) in nodes.items():
        (tmp_path / node).mkdir()
        (tmp_path / node / "name").write_text(name)
        (tmp_path / node / "index").write_text(index)

    # act
    cameras = list_cameras(tmp_path)

    # assert
    assert cameras == [Camera("Front", "/dev/video2"), Camera("Side", "/dev/video10")]


def test_camera_name_cut_in_the_middle_of_a_letter_is_readable(tmp_path: Path) -> None:
    # arrange: драйвер обрезает длинное имя по байтам, а буква «а» занимает два байта
    (tmp_path / "video0").mkdir()
    (tmp_path / "video0" / "index").write_text("0\n")
    (tmp_path / "video0" / "name").write_bytes("Камера".encode()[:-1] + b"\n")

    # act
    cameras = list_cameras(tmp_path)

    # assert
    assert cameras == [Camera("Камер\ufffd", "/dev/video0")]


def test_computer_that_never_had_a_camera_has_empty_list(tmp_path: Path) -> None:
    # arrange: без видеодрайвера ядро не создаёт папку video4linux
    sys_dir = tmp_path / "video4linux"

    # act
    cameras = list_cameras(sys_dir)

    # assert
    assert cameras == []
