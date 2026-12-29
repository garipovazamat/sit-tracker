"""Занятость камеры по /proc и микрофона по ответу pw-dump."""

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any
from unittest.mock import ANY, Mock, call

import pytest

from common import linux_only
from sit_tracker.media import device_in_use, mic_in_use

pytestmark = linux_only(reason="/proc и pw-dump есть только в Linux")


class SortedPath(Path):
    """Папка, которая перечисляет содержимое по именам, а не в порядке файловой системы."""

    def iterdir(self) -> Iterator[Path]:
        return iter(sorted(super().iterdir()))


def test_device_opened_by_another_process_is_in_use(tmp_path: Path) -> None:
    # arrange: вместо камеры обычный файл, его держит дочерний процесс cat
    device = tmp_path / "video0"
    device.touch()
    with (
        device.open() as opened,
        subprocess.Popen(["cat"], stdin=subprocess.PIPE, pass_fds=[opened.fileno()]),
    ):
        # act: поиск по настоящим процессам этого компьютера
        in_use = device_in_use(str(device), proc=Path("/proc"))

    # assert
    assert in_use is True


def test_device_opened_only_by_this_program_is_not_in_use(tmp_path: Path) -> None:
    # arrange: в /proc есть ссылка self на папку нашего же процесса: если принять её за другой
    # процесс, программа сочтёт занятой камеру, которую держит сама;
    # другой процесс держит соседнюю камеру /dev/video1
    own_files = tmp_path / str(os.getpid()) / "fd"
    own_files.mkdir(parents=True)
    (own_files / "5").symlink_to("/dev/video0")
    (tmp_path / "self").symlink_to(str(os.getpid()))
    other_files = tmp_path / "4242" / "fd"
    other_files.mkdir(parents=True)
    (other_files / "7").symlink_to("/dev/video1")

    # act
    in_use = device_in_use("/dev/video0", proc=tmp_path)

    # assert
    assert in_use is False


def test_process_with_unreadable_files_does_not_hide_the_device(tmp_path: Path) -> None:
    # arrange: файлы процесса 1 прочитать нельзя, как у процессов root; вместо запрета здесь
    # на месте папки fd обычный файл: ошибка не зависит от прав того, кто запустил тест
    (tmp_path / "1").mkdir()
    (tmp_path / "1" / "fd").touch()
    files = tmp_path / "4242" / "fd"
    files.mkdir(parents=True)
    (files / "5").symlink_to("/dev/video0")

    # act: процесс 1 проверяется раньше процесса 4242
    in_use = device_in_use("/dev/video0", proc=SortedPath(tmp_path))

    # assert
    assert in_use is True


def test_file_closed_during_the_search_does_not_hide_the_device(tmp_path: Path) -> None:
    # arrange: файл 0 процесс закрыл, пока их перебирали; вместо исчезнувшей ссылки здесь
    # обычный файл, его тоже нельзя прочитать как ссылку
    files = tmp_path / "4242" / "fd"
    files.mkdir(parents=True)
    (files / "0").touch()
    (files / "5").symlink_to("/dev/video0")

    # act: файл 0 проверяется раньше файла 5
    in_use = device_in_use("/dev/video0", proc=SortedPath(tmp_path))

    # assert
    assert in_use is True


def test_mic_is_in_use_while_a_program_records() -> None:
    # arrange: Audio/Source — микрофон; running — с него пишут, suspended — он выключен;
    # у части объектов PipeWire info пустой
    dump = [
        {"id": 30, "type": "PipeWire:Interface:Metadata", "info": None},
        {"id": 51, "info": {"state": "suspended", "props": {"media.class": "Audio/Source"}}},
        {"id": 52, "info": {"state": "running", "props": {"media.class": "Audio/Source"}}},
    ]
    run = Mock(return_value=CompletedProcess(["pw-dump"], 0, stdout=json.dumps(dump)))

    # act
    in_use = mic_in_use(run)

    # assert
    assert in_use is True
    assert run.mock_calls == [call(["pw-dump"], capture_output=True, text=True, timeout=ANY)]
    # С timeout=None зависший PipeWire остановил бы программу.
    assert run.call_args.kwargs["timeout"] > 0


def test_mic_is_free_while_only_sound_is_played() -> None:
    # arrange: музыка играет в колонки (Audio/Sink); с микрофонов (Audio/Source) не пишут:
    # один выключен (suspended), другой включён, но его никто не слушает (idle)
    dump = [
        {"id": 50, "info": {"state": "running", "props": {"media.class": "Audio/Sink"}}},
        {"id": 51, "info": {"state": "suspended", "props": {"media.class": "Audio/Source"}}},
        {"id": 52, "info": {"state": "idle", "props": {"media.class": "Audio/Source"}}},
    ]
    run = Mock(return_value=CompletedProcess(["pw-dump"], 0, stdout=json.dumps(dump)))

    # act
    in_use = mic_in_use(run)

    # assert
    assert in_use is False


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        pytest.param(
            {"id": 50, "info": {"state": "running", "props": {"media.class": "Audio/Sink"}}},
            {"id": 52, "info": {"state": "running", "props": {"media.class": "Audio/Source"}}},
            True,
            id="recorded_mic_appeared",
        ),
        pytest.param(
            {"id": 52, "info": {"state": "suspended", "props": {"media.class": "Audio/Source"}}},
            {"id": 52, "info": {"state": "running", "props": {"media.class": "Audio/Source"}}},
            True,
            id="recording_began",
        ),
        pytest.param(
            {"id": 52, "info": {"state": "running", "props": {"media.class": "Audio/Source"}}},
            {"id": 52, "info": None},
            False,
            id="recorded_mic_disappeared",
        ),
    ],
)
def test_mic_is_judged_by_its_latest_record_when_devices_change_during_pw_dump(
    first: dict[str, Any], second: dict[str, Any], expected: bool
) -> None:
    # arrange: об изменениях за время своей работы pw-dump печатает ещё один массив
    run = Mock(
        return_value=CompletedProcess(
            ["pw-dump"], 0, stdout=f"{json.dumps([first])}\n{json.dumps([second])}\n"
        )
    )

    # act
    in_use = mic_in_use(run)

    # assert
    assert in_use is expected


@pytest.mark.parametrize(
    "run",
    [
        pytest.param(Mock(side_effect=FileNotFoundError(2, "pw-dump")), id="not_installed"),
        pytest.param(Mock(side_effect=subprocess.TimeoutExpired("pw-dump", 2)), id="timed_out"),
        # Если PipeWire не запущен, pw-dump ничего не выводит и завершается с кодом 255.
        pytest.param(
            Mock(return_value=CompletedProcess(["pw-dump"], 255, stdout="")),
            id="pipewire_not_running",
        ),
        pytest.param(
            Mock(return_value=CompletedProcess(["pw-dump"], 0, stdout="[]\nне JSON")),
            id="not_json_after_objects",
        ),
    ],
)
def test_mic_counts_as_free_when_pw_dump_fails(run: Mock, caplog: pytest.LogCaptureFixture) -> None:
    # «Свободен» — менее вредная ошибка: окно предупреждения может появиться во время звонка.
    # При ответе «занят» неисправный pw-dump молча отключил бы эти окна насовсем.

    # act
    in_use = mic_in_use(run)

    # assert
    assert in_use is False
    assert caplog.messages == ["Не удалось узнать, занят ли микрофон"]
