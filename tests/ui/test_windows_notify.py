"""Уведомления Windows; настоящая windows-toasts — только в test_windows_shows_notification."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from PySide6.QtWidgets import QApplication

from common import windows_only
from sit_tracker import windows
from sit_tracker.windows import Notifier

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Поддельная windows-toasts; показанные уведомления — в вызовах show_toast."""
    library = Mock()
    library.Toast = lambda text, **options: SimpleNamespace(text=text, **options)
    library.ToastAudio = library.ToastButton = SimpleNamespace
    for name in ("InteractableWindowsToaster", "Toast", "ToastAudio", "ToastButton"):
        monkeypatch.setattr(windows, name, getattr(library, name), raising=False)
    monkeypatch.setattr(windows, "register_hkey", library.register_hkey, raising=False)
    return library


def read_shown(library: Mock) -> list[SimpleNamespace]:
    """Показанные уведомления по порядку."""
    show_toast = library.InteractableWindowsToaster.return_value.show_toast
    return [shown.args[0] for shown in show_toast.mock_calls]


def test_notification_is_signed_with_program_name(library: Mock) -> None:
    # act
    Notifier().send("reminder", "Пора встать", "")

    # assert: без своего имени в реестре Windows подписала бы его «Command Prompt»
    assert library.register_hkey.mock_calls == [call("sit-tracker", "Учёт сидения")]
    assert library.InteractableWindowsToaster.mock_calls[0] == call("Учёт сидения", "sit-tracker")


def test_escaped_text_is_shown_without_escaping(library: Mock) -> None:
    # act: программа экранирует текст, потому что GNOME читает его как разметку
    Notifier().send("export", "Журнал выгружен", "Папка R&amp;D &lt;1&gt;")

    # assert
    assert [toast.text for toast in read_shown(library)] == [["Журнал выгружен", "Папка R&D <1>"]]


def test_only_notification_with_sound_is_heard(library: Mock) -> None:
    # act
    notifier = Notifier()
    notifier.send("reminder", "Пора встать", "", sound=True)
    notifier.send("in_call", "Пора встать", "", sound=False)

    # assert
    assert [toast.audio.silent for toast in read_shown(library)] == [False, True]


def test_click_on_notification_with_action_is_signalled_in_main_thread(
    library: Mock, qapp: QApplication
) -> None:
    # arrange
    notifier = Notifier()
    clicks: list[tuple[str, threading.Thread]] = []
    notifier.clicked.connect(lambda key: clicks.append((key, threading.current_thread())))
    notifier.send("evening", "Как вы себя чувствуете?", "", action="Ответить")
    notifier.send("reminder", "Пора встать", "")
    evening, reminder = read_shown(library)

    # act: в каком потоке приходит нажатие, windows-toasts не обещает; описание нажатия, которое
    # она передаёт, программа не использует
    click = threading.Thread(target=evening.on_activated, args=(None,))
    click.start()
    click.join()
    qapp.processEvents()

    # assert: окно, которое открывает нажатие, Qt разрешает создавать только в главном потоке
    assert clicks == [("evening", threading.main_thread())]
    assert [button.content for button in evening.actions] == ["Ответить"]
    assert reminder.on_activated is None


def test_notification_refused_by_windows_is_only_logged(
    library: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    # arrange: так бывает, когда служба уведомлений выключена
    toaster = library.InteractableWindowsToaster.return_value
    toaster.show_toast.side_effect = OSError("notification platform is unavailable")

    # act
    Notifier().send("reminder", "Пора встать", "")

    # assert
    assert [record.message for record in caplog.records] == ["Уведомление не показано"]


@windows_only(reason="показывает настоящее уведомление")
def test_windows_shows_notification(caplog: pytest.LogCaptureFixture) -> None:
    # arrange
    from windows_toasts import InteractableWindowsToaster, Toast  # есть только в Windows

    # act
    Notifier().send("test", "Журнал выгружен", "Папка R&amp;D &lt;1&gt;", action="Открыть")
    time.sleep(1)  # в центр уведомлений оно попадает не сразу

    # assert: там же могут быть и уведомления самой программы
    toaster = InteractableWindowsToaster("Учёт сидения", "sit-tracker")
    shown = {toast.tag: toast.text_fields for toast in toaster.get_action_center_toasts()}
    toaster.remove_toast(Toast(tag="test"))
    assert caplog.records == []
    assert shown["test"] == ("Журнал выгружен", "Папка R&D <1>")
