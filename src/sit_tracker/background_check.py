"""Проверка камерой, которой не ждёт интерфейс."""

import itertools
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from sit_tracker.camera import CheckResult


class BackgroundCheck(QObject):
    """Проверяет камеру в отдельном потоке, а ответ отдаёт в потоке, где создан сам."""

    _checked = Signal(int, object)
    """Номер проверки и ответ; приходит из её потока."""

    def __init__(self, check: Callable[[str | None, bool], CheckResult]) -> None:
        """check(name, keep_frame) проверяет камеру; его вызывают из других потоков."""
        super().__init__()
        self._check = check
        self._numbers = itertools.count()
        self._waiting: dict[int, Callable[[CheckResult], None]] = {}
        """Кто ждёт ответа на проверку с этим номером.

        В поток проверки получатель не передаётся: последняя ссылка на него могла бы остаться там,
        а окно, которое ждёт ответа, Qt разрешает удалять только в главном потоке.
        """
        self._stopped = False
        self._checked.connect(self._hand_over, Qt.ConnectionType.QueuedConnection)

    @property
    def running(self) -> bool:
        """Есть ли проверки, на которые ещё нет ответа."""
        return bool(self._waiting)

    def start(
        self, name: str | None, done: Callable[[CheckResult], None], keep_frame: bool = False
    ) -> None:
        """Начинает проверку камеры name и сразу возвращается; ответ один раз получает done."""
        number = next(self._numbers)
        self._waiting[number] = done
        # daemon: завершение программы не ждёт зависшую камеру.
        threading.Thread(target=self._run, args=(number, name, keep_frame), daemon=True).start()

    def stop(self) -> None:
        """Перестаёт отдавать ответы; начатые проверки при этом продолжаются."""
        self._stopped = True

    def _run(self, number: int, name: str | None, keep_frame: bool) -> None:
        self._checked.emit(number, self._check(name, keep_frame))

    def _hand_over(self, number: int, result: CheckResult) -> None:
        done = self._waiting.pop(number)
        if not self._stopped:
            done(result)
