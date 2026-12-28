"""Проверка камерой, которой не ждёт интерфейс."""

from collections.abc import Callable

from PySide6.QtCore import QObject

from sit_tracker.camera import CheckResult


class BackgroundCheck(QObject):
    """Проверяет камеру в отдельном потоке, а ответ отдаёт в потоке, где создан сам."""

    def __init__(self, check: Callable[[str | None, bool], CheckResult]) -> None:
        """check(name, keep_frame) проверяет камеру; его вызывают из других потоков."""
        raise NotImplementedError

    @property
    def running(self) -> bool:
        """Есть ли проверки, на которые ещё нет ответа."""
        raise NotImplementedError

    def start(
        self, name: str | None, done: Callable[[CheckResult], None], keep_frame: bool = False
    ) -> None:
        """Начинает проверку камеры name и сразу возвращается; ответ один раз получает done."""
        raise NotImplementedError

    def stop(self) -> None:
        """Перестаёт отдавать ответы; начатые проверки при этом продолжаются."""
        raise NotImplementedError
