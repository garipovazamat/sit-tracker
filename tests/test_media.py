"""Занятость камеры по /proc и микрофона по ответу pw-dump."""

import json
import os
import subprocess
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import ANY, Mock, call

import pytest

from sit_tracker.media import device_in_use, mic_in_use


def test_device_opened_by_another_process_is_in_use(tmp_path: Path) -> None:
    # arrange: вместо камеры обычный файл, его держит дочерний процесс cat;
    # в настоящем /proc есть и процессы root, чьи файлы прочитать нельзя
    device = tmp_path / "video0"
    device.touch()
    with (
        device.open() as opened,
        subprocess.Popen(["cat"], stdin=subprocess.PIPE, pass_fds=[opened.fileno()]),
    ):
        # act
        in_use = device_in_use(str(device))

    # assert
    assert in_use is True


def test_device_opened_only_by_this_program_is_not_in_use(tmp_path: Path) -> None:
    # arrange: другой процесс держит соседнюю камеру /dev/video1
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


def test_files_closed_during_the_search_do_not_hide_the_device(tmp_path: Path) -> None:
    # arrange: все файлы, кроме камеры, процесс закрыл, пока их перебирали; вместо исчезнувших
    # ссылок здесь обычные файлы, их тоже нельзя прочитать как ссылку
    files = tmp_path / "4242" / "fd"
    files.mkdir(parents=True)
    for closed in (0, 1, 2, 3, 4, 6, 7, 8, 9):
        (files / str(closed)).touch()
    (files / "5").symlink_to("/dev/video0")

    # act
    in_use = device_in_use("/dev/video0", proc=tmp_path)

    # assert
    assert in_use is True


def test_mic_is_in_use_while_a_program_records() -> None:
    # arrange: у части объектов PipeWire info пустой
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
    # timeout: зависший PipeWire не останавливает программу
    assert run.mock_calls == [call(["pw-dump"], capture_output=True, text=True, timeout=ANY)]


def test_mic_is_free_while_only_sound_is_played() -> None:
    # arrange: музыка играет в колонки (Audio/Sink), оба микрофона (Audio/Source) не пишут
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
    "run",
    [
        pytest.param(Mock(side_effect=FileNotFoundError(2, "pw-dump")), id="not_installed"),
        pytest.param(Mock(side_effect=subprocess.TimeoutExpired("pw-dump", 2)), id="timed_out"),
        pytest.param(
            Mock(return_value=CompletedProcess(["pw-dump"], 255, stdout="")),
            id="pipewire_not_running",
        ),
    ],
)
def test_mic_counts_as_free_when_pw_dump_fails(run: Mock) -> None:
    # act
    in_use = mic_in_use(run)

    # assert
    assert in_use is False
