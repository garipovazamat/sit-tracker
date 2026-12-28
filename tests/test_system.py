"""Часы программы и время без ввода."""

from types import SimpleNamespace

import pytest

from sit_tracker.system import Clock, idle_seconds


def test_clock_follows_time_since_boot_when_system_clock_is_changed() -> None:
    # arrange
    system = SimpleNamespace(wall=1_000_000.0, boot=500.0)
    clock = Clock(wall=lambda: system.wall, boot=lambda: system.boot)

    # act: прошло 12.5 с, и за это время системные часы перевели на час назад
    system.boot = 512.5
    system.wall = 996_412.5
    now = clock.now()

    # assert
    assert now == 1_000_012.5


def test_idle_time_is_unknown_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    # arrange
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")

    # act
    idle = idle_seconds()

    # assert
    assert idle is None
