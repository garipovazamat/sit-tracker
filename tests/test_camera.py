"""Список камер и проверка камерой, есть ли человек; настоящая камера не включается."""

from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from unittest.mock import Mock, call

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from common import linux_only
from sit_tracker.camera import Camera, CameraChecker, CheckResult, list_cameras
from sit_tracker.presence import Check


def make_frame(brightness: int) -> MatLike:
    """Кадр, залитый одной яркостью."""
    return np.full((48, 64, 3), brightness, np.uint8)


WARMING_UP = [make_frame(0)] * 4
"""Первая секунда съёмки при fps=4: камера ещё не настроила яркость, кадры чёрные."""


class FakeCamera:
    """Включённая камера: отдаёт кадры frames по порядку, fps кадров в секунду по часам clock.

    None вместо кадра — кадр не прочитался.
    """

    def __init__(self, fps: int, frames: Sequence[MatLike | None]) -> None:
        self._fps = fps
        self._frames = iter(frames)
        self._now = 0.0
        self.released = False

    def clock(self) -> float:
        return self._now

    def read(self) -> tuple[bool, MatLike | None]:
        self._now += 1 / self._fps
        frame = next(self._frames)
        return frame is not None, frame

    def release(self) -> None:
        self.released = True


def make_search(
    answers: dict[int, tuple[bool, float]],
) -> Callable[[MatLike], tuple[bool, float]]:
    """Поддельный поиск человека: по яркости кадра — есть ли человек и уверенность."""
    return lambda frame: answers[int(frame.max())]


def test_person_seen_only_on_the_last_of_four_frames_is_found() -> None:
    # arrange
    camera = FakeCamera(
        fps=4,
        frames=[*WARMING_UP, make_frame(100), make_frame(101), make_frame(102), make_frame(103)],
    )
    checker = CameraChecker(
        find=make_search(
            {100: (False, 0.1), 101: (False, 0.2), 102: (False, 0.1), 103: (True, 0.8)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert: seconds — 8 кадров по 0.25 с
    assert result == CheckResult(Check.PERSON, confidence=0.8, seconds=2.0, frame=None)
    assert camera.released is True


def test_nobody_on_any_frame_is_empty_with_the_highest_confidence() -> None:
    # arrange
    camera = FakeCamera(
        fps=4,
        frames=[*WARMING_UP, make_frame(100), make_frame(101), make_frame(102), make_frame(103)],
    )
    checker = CameraChecker(
        find=make_search(
            {100: (False, 0.1), 101: (False, 0.3), 102: (False, 0.2), 103: (False, 0.1)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.EMPTY, confidence=0.3, seconds=2.0, frame=None)


def test_first_second_is_skipped_at_any_frame_rate() -> None:
    # arrange: 32 кадра в секунду, примерно как у настоящей камеры, а не 4, как в других тестах;
    # всю первую секунду кадры чёрные
    camera = FakeCamera(
        fps=32,
        frames=[
            *[make_frame(0)] * 32,
            make_frame(100),
            make_frame(100),
            make_frame(100),
            make_frame(100),
        ],
    )
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert: seconds — 36 кадров по 1/32 с
    assert result == CheckResult(Check.EMPTY, confidence=0.1, seconds=1.125, frame=None)


@pytest.mark.parametrize(
    ("brightness", "check", "confidence"),
    [
        pytest.param([1, 2, 3, 38], Check.UNAVAILABLE, None, id="average_11_is_too_dark"),
        pytest.param([1, 2, 3, 42], Check.EMPTY, 0.1, id="average_12_is_light_enough"),
    ],
)
def test_room_darker_than_12_on_average_is_unavailable_rather_than_empty(
    brightness: list[int], check: Check, confidence: float | None
) -> None:
    # arrange: brightness — яркость каждого из четырёх кадров по шкале 0–255;
    # в среднем по четырём кадрам выходит 11 и 12
    camera = FakeCamera(fps=4, frames=[*WARMING_UP, *map(make_frame, brightness)])
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(check, confidence=confidence, seconds=2.0, frame=None)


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
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=0.0, frame=None)
    assert open_capture.mock_calls == []


@linux_only(reason="камеру открывает Video4Linux")
def test_camera_taken_by_another_program_just_before_opening_is_busy(tmp_path: Path) -> None:
    # arrange: open_capture не передан, поэтому камеру открывает настоящий OpenCV; узла камеры
    # не существует, и открыть его он не может
    checker = CameraChecker(
        find=Mock(),
        in_use=Mock(side_effect=[False, True]),  # свободна до открытия, занята после неудачи
        cameras=lambda: [Camera("Webcam", str(tmp_path / "video0"))],
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=0.0, frame=None)


def test_camera_taken_by_another_program_while_reading_is_busy() -> None:
    # arrange: кадр с человеком уже снят, но ответ даётся только по всем четырём кадрам:
    # сбой чтения отменяет проверку целиком
    camera = FakeCamera(fps=4, frames=[*WARMING_UP, make_frame(100), None])
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.9)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(side_effect=[False, True]),  # свободна до открытия, занята после сбоя
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert: seconds — 6 чтений по 0.25 с, последнее неудачное
    assert result == CheckResult(Check.BUSY, confidence=None, seconds=1.5, frame=None)
    assert camera.released is True


def test_camera_unplugged_while_reading_is_unavailable() -> None:
    # arrange: как и при занятой камере, снятый до сбоя кадр с человеком не учитывается
    camera = FakeCamera(fps=4, frames=[*WARMING_UP, make_frame(100), None])
    checker = CameraChecker(
        find=Mock(return_value=(True, 0.9)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(side_effect=[False, False]),  # и после сбоя никем не занята
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert: seconds — 6 чтений по 0.25 с, последнее неудачное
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
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=0.0, frame=None)
    assert camera.release.mock_calls == [call()]


def test_computer_without_cameras_is_unavailable() -> None:
    # arrange
    checker = CameraChecker(
        find=Mock(),
        open_capture=Mock(),
        in_use=Mock(return_value=False),
        cameras=Mock(return_value=[]),
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=0.0, frame=None)


def test_error_while_listing_cameras_is_unavailable() -> None:
    # arrange: камеру выдернули, пока читался список
    checker = CameraChecker(
        find=Mock(),
        open_capture=Mock(),
        in_use=Mock(return_value=False),
        cameras=Mock(side_effect=OSError(19, "No such device")),
        clock=lambda: 0.0,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=0.0, frame=None)


def test_error_while_searching_for_a_person_is_unavailable() -> None:
    # arrange
    camera = FakeCamera(
        fps=4,
        frames=[*WARMING_UP, make_frame(100), make_frame(100), make_frame(100), make_frame(100)],
    )
    checker = CameraChecker(
        find=Mock(side_effect=cv2.error("bad model")),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None)

    # assert
    assert result == CheckResult(Check.UNAVAILABLE, confidence=None, seconds=2.0, frame=None)


def test_second_check_waits_until_the_first_is_over() -> None:
    # arrange: пока включается камера Front, из другого потока запрошена проверка камеры Side;
    # обе камеры изображает один объект, потому что часы clock у проверок общие
    frames = [*WARMING_UP, make_frame(100), make_frame(100), make_frame(100), make_frame(100)]
    camera = FakeCamera(fps=4, frames=[*frames, *frames])
    side_checks: list[Future[CheckResult]] = []
    finished_too_early: set[Future[CheckResult]] = set()

    def open_front() -> FakeCamera:
        side_checks.append(pool.submit(checker.check, name="Side"))
        # При верном коде Side не закончит раньше Front, сколько ни жди, поэтому тест не мигает;
        # ожидание лишь даёт ошибочному коду время закончить.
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
        front = checker.check(name="Front")
        side = side_checks[0].result(timeout=5)

    # assert
    assert finished_too_early == set()
    assert [front.check, side.check] == [Check.PERSON, Check.PERSON]


def test_frame_with_the_person_is_returned_only_on_request() -> None:
    # arrange: человек только на втором из четырёх кадров
    person_frame = make_frame(101)
    frames = [*WARMING_UP, make_frame(100), person_frame, make_frame(102), make_frame(103)]
    camera = FakeCamera(fps=4, frames=[*frames, *frames])
    checker = CameraChecker(
        find=make_search(
            {100: (False, 0.1), 101: (True, 0.8), 102: (False, 0.1), 103: (False, 0.1)}
        ),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    unrequested = checker.check(name=None, keep_frame=False).frame
    requested = checker.check(name=None, keep_frame=True).frame

    # assert
    assert unrequested is None
    assert requested is person_frame


@pytest.mark.parametrize(
    ("brightness", "check"),
    [
        pytest.param([100, 101, 102, 103], Check.EMPTY, id="nobody"),
        pytest.param([5, 6, 7, 8], Check.UNAVAILABLE, id="too_dark"),
    ],
)
def test_requested_frame_without_a_person_is_the_last_one(
    brightness: list[int], check: Check
) -> None:
    # arrange
    frames = [make_frame(value) for value in brightness]
    camera = FakeCamera(fps=4, frames=[*WARMING_UP, *frames])
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=Mock(return_value=camera),
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Webcam", "/dev/video0")],
        clock=camera.clock,
    )

    # act
    result = checker.check(name=None, keep_frame=True)

    # assert
    assert result.check is check
    assert result.frame is frames[-1]


def test_camera_chosen_by_name_is_checked() -> None:
    # arrange
    in_use = Mock(return_value=False)
    camera = FakeCamera(
        fps=4,
        frames=[*WARMING_UP, make_frame(100), make_frame(100), make_frame(100), make_frame(100)],
    )
    open_capture = Mock(return_value=camera)
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=open_capture,
        in_use=in_use,
        cameras=lambda: [Camera("Front", "/dev/video0"), Camera("Side", "/dev/video2")],
        clock=camera.clock,
    )

    # act
    checker.check(name="Side")

    # assert
    assert in_use.mock_calls == [call("/dev/video2")]
    assert open_capture.mock_calls == [call("/dev/video2")]


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(None, id="nothing_chosen"),
        pytest.param("Unplugged", id="chosen_one_missing"),
    ],
)
def test_first_camera_is_checked_when_there_is_no_chosen_one(name: str | None) -> None:
    # arrange
    camera = FakeCamera(
        fps=4,
        frames=[*WARMING_UP, make_frame(100), make_frame(100), make_frame(100), make_frame(100)],
    )
    open_capture = Mock(return_value=camera)
    checker = CameraChecker(
        find=Mock(return_value=(False, 0.1)),
        open_capture=open_capture,
        in_use=Mock(return_value=False),
        cameras=lambda: [Camera("Front", "/dev/video0"), Camera("Side", "/dev/video2")],
        clock=camera.clock,
    )

    # act
    checker.check(name=name)

    # assert
    assert open_capture.mock_calls == [call("/dev/video0")]


@linux_only(reason="/sys/class/video4linux есть только в Linux")
def test_only_nodes_that_give_frames_are_listed_in_numeric_order(tmp_path: Path) -> None:
    # arrange: tmp_path изображает /sys/class/video4linux. Узел — устройство /dev/videoN;
    # у каждого там своя папка videoN с файлами name (имя камеры) и index (номер узла у камеры).
    # У камеры Front два узла; кадры снимаются только с узла, у которого index 0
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
    cameras = list_cameras(sys_dir=tmp_path)

    # assert
    assert cameras == [Camera("Front", "/dev/video2"), Camera("Side", "/dev/video10")]


@linux_only(reason="/sys/class/video4linux есть только в Linux")
def test_camera_name_cut_in_the_middle_of_a_letter_does_not_break_the_list(tmp_path: Path) -> None:
    # arrange: драйвер обрезает длинное имя по байтам, а буква «а» занимает два байта
    (tmp_path / "video0").mkdir()
    (tmp_path / "video0" / "index").write_text("0\n")
    (tmp_path / "video0" / "name").write_bytes("Камера".encode()[:-1] + b"\n")

    # act
    cameras = list_cameras(sys_dir=tmp_path)

    # assert: на месте обрезанной буквы знак замены
    assert cameras == [Camera("Камер\ufffd", "/dev/video0")]


@linux_only(reason="/sys/class/video4linux есть только в Linux")
def test_computer_that_never_had_a_camera_has_empty_list(tmp_path: Path) -> None:
    # arrange: без видеодрайвера ядро не создаёт папку video4linux
    sys_dir = tmp_path / "video4linux"

    # act
    cameras = list_cameras(sys_dir=sys_dir)

    # assert
    assert cameras == []
