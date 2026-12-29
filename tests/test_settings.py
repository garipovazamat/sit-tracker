"""Настройки: чтение, запись, испорченный файл, текст изменений и папки программы."""

import sys
from pathlib import Path

import pytest

from common import linux_only
from sit_tracker.settings import Mode, Settings, changed, config_dir, data_dir, load, save


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    # arrange
    path = tmp_path / "settings.json"

    # act
    settings = load(path)

    # assert
    assert settings == Settings()


def test_saved_settings_load_back_unchanged(tmp_path: Path) -> None:
    # arrange
    path = tmp_path / "settings.json"
    saved = Settings(
        limit_min=45,
        repeat_min=7,
        camera_after_min=3.5,
        camera_every_min=0.5,
        confirm_min=2,
        no_input_limit_min=90,
        mode=Mode.HARD,
        sound_enabled=False,
        camera="Trust Webcam",
        evening_enabled=False,
        evening_time="21:15",
    )

    # act
    save(path, saved)
    loaded = load(path)

    # assert
    assert loaded == saved


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("{битый".encode(), id="not_json"),
        pytest.param(b"[]", id="not_an_object"),
        pytest.param('{"camera": "Камера"}'.encode("cp1251"), id="not_utf8"),
    ],
)
def test_unreadable_file_is_kept_as_backup_and_defaults_used(
    tmp_path: Path, content: bytes
) -> None:
    # arrange
    path = tmp_path / "settings.json"
    path.write_bytes(content)

    # act
    settings = load(path)

    # assert
    assert settings == Settings()
    assert (tmp_path / "settings.json.bak").read_bytes() == content


def test_file_saved_with_byte_order_mark_is_read(tmp_path: Path) -> None:
    # arrange: некоторые редакторы начинают файл в UTF-8 с метки порядка байтов
    path = tmp_path / "settings.json"
    path.write_text('\ufeff{"repeat_min": 7}', encoding="utf-8")

    # act
    settings = load(path)

    # assert
    assert settings == Settings(repeat_min=7)


def test_invalid_and_unknown_fields_fall_back_to_defaults_and_file_stays_in_place(
    tmp_path: Path,
) -> None:
    # arrange: верно только no_input_limit_min, ключ «лишнее» настройкам неизвестен
    path = tmp_path / "settings.json"
    text = (
        '{"limit_min": -5, "repeat_min": true, "camera_after_min": "3", "no_input_limit_min": 90,'
        ' "mode": "xxx", "sound_enabled": 0, "camera": 5, "evening_enabled": "yes",'
        ' "evening_time": "25:99", "лишнее": 1}'
    )
    path.write_text(text, encoding="utf-8")

    # act
    settings = load(path)

    # assert: всё, кроме no_input_limit_min, — значения по умолчанию
    assert settings == Settings(no_input_limit_min=90)
    assert path.read_text(encoding="utf-8") == text


def test_changed_lists_only_differing_fields() -> None:
    # arrange
    old = Settings(limit_min=30, repeat_min=5)
    new = Settings(limit_min=45, repeat_min=5)

    # act
    difference = changed(old, new)

    # assert
    assert difference == {"limit_min": "45"}


def test_changed_without_old_settings_lists_every_field_as_text() -> None:
    # arrange
    new = Settings(
        limit_min=45,
        repeat_min=7,
        camera_after_min=3.5,
        camera_every_min=0.5,
        confirm_min=2,
        no_input_limit_min=90,
        mode=Mode.HARD,
        sound_enabled=False,
        camera=None,
        evening_enabled=False,
        evening_time="21:15",
    )

    # act
    difference = changed(None, new)

    # assert
    assert difference == {
        "limit_min": "45",
        "repeat_min": "7",
        "camera_after_min": "3.5",
        "camera_every_min": "0.5",
        "confirm_min": "2",
        "no_input_limit_min": "90",
        "mode": "hard",
        "sound_enabled": "false",
        "camera": "",
        "evening_enabled": "false",
        "evening_time": "21:15",
    }


@linux_only(reason="переменные XDG есть только в Linux")
def test_program_dirs_follow_xdg_variables_and_are_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    # act
    dirs = [data_dir(), config_dir()]

    # assert
    assert dirs == [tmp_path / "data" / "sit-tracker", tmp_path / "config" / "sit-tracker"]
    assert [dirs[0].is_dir(), dirs[1].is_dir()] == [True, True]


def test_windows_program_dirs_are_in_local_app_data_and_are_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # arrange: переменные XDG в Windows ничего не значат, хотя другие программы их задают
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    # act
    dirs = [data_dir(), config_dir()]

    # assert
    assert dirs == [tmp_path / "Local" / "sit-tracker", tmp_path / "Local" / "sit-tracker"]
    assert dirs[0].is_dir()
