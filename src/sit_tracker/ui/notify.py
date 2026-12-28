"""Уведомления рабочего стола."""

import logging

from PySide6.QtCore import QObject, QProcess, Signal

from sit_tracker.ui.texts import APP_NAME

log = logging.getLogger(__name__)


class Notifier(QObject):
    """Показывает уведомления программой notify-send; её сбой попадает только в лог."""

    clicked = Signal(str)
    """Нажато уведомление с действием; значение — его key."""

    def __init__(self) -> None:
        super().__init__()
        self._last_ids: dict[str, str] = {}
        """Номер последнего показанного уведомления по key."""

    def send(
        self,
        key: str,
        title: str,
        body: str,
        sound: bool = False,
        action: str | None = None,
    ) -> None:
        """Показывает уведомление вместо прежнего с тем же key.

        action — подпись кнопки; с ней уведомление ждёт нажатия.
        """
        # GNOME сообщает о нажатии всем: прежний процесс принял бы его за своё.
        for previous in self.findChildren(_NotifySend, key):
            previous.cancel()
        options = ["--print-id", "--app-name", APP_NAME]
        if key in self._last_ids:
            options += ["--replace-id", self._last_ids[key]]
        if sound:
            options += ["--hint", "string:sound-name:message-new-instant"]
        if action is not None:
            # default — нажатие на само уведомление, кнопку для него GNOME не рисует.
            options += ["--action", f"default={action}", "--action", f"button={action}"]
        process = _NotifySend(key, self)
        process.shown.connect(self._last_ids.__setitem__)
        process.clicked.connect(self.clicked)
        # Без stdbuf ждущий notify-send напечатал бы номер, только когда завершится.
        process.start("stdbuf", ["-oL", "notify-send", *options, "--", title, body])


class _NotifySend(QProcess):
    """Процесс notify-send: показывает одно уведомление и, если есть действие, ждёт нажатия.

    Удаляется, когда завершится, и завершается вместе с владельцем.
    """

    shown = Signal(str, str)
    """key и номер уведомления."""
    clicked = Signal(str)

    def __init__(self, key: str, owner: QObject) -> None:
        super().__init__(owner)
        self.setObjectName(key)
        self._lines_read = 0
        self._cancelled = False
        self.readyReadStandardOutput.connect(self._read_lines)
        self.errorOccurred.connect(self._report_not_started)
        self.finished.connect(self._report_failure_and_delete)
        owner.destroyed.connect(self._stop)

    def cancel(self) -> None:
        """Перестаёт ждать нажатия; само уведомление остаётся на экране."""
        self._cancelled = True
        self.kill()

    def _read_lines(self) -> None:
        """Первая строка — номер, вторая — нажатие; о нём GNOME может сообщить и дважды."""
        while self.canReadLine() and not self._cancelled:
            line = self.readLine().toStdString().strip()
            self._lines_read += 1
            if self._lines_read == 1:
                self.shown.emit(self.objectName(), line)
            elif self._lines_read == 2:
                self.clicked.emit(self.objectName())

    def _report_not_started(self, error: QProcess.ProcessError) -> None:
        # После остальных ошибок приходит и finished.
        if error is QProcess.ProcessError.FailedToStart:
            log.warning("Уведомление не показано, %s: %s", self.program(), self.errorString())
            self.deleteLater()

    def _report_failure_and_delete(self, exit_code: int) -> None:
        if exit_code != 0 and not self._cancelled:
            message = bytes(self.readAllStandardError().data()).decode(errors="replace").strip()
            log.warning("Уведомление не показано, код %d: %s", exit_code, message)
        self.deleteLater()

    def _stop(self) -> None:
        self.cancel()
        self.waitForFinished(1000)
