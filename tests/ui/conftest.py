"""Приложение Qt для тестов интерфейса; на настоящем экране ничего не появляется."""

from collections.abc import Iterator
from contextlib import chdir

import pytest
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QApplication

SCREENS = """
{"screens": [
  {"name": "left", "x": 0, "y": 0, "width": 1920, "height": 1080,
   "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1},
  {"name": "right", "x": 1920, "y": 0, "width": 1280, "height": 1024,
   "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}
]}
"""


@pytest.fixture(scope="session")
def application(tmp_path_factory: pytest.TempPathFactory) -> QApplication:
    """Единственное на процесс приложение с двумя мониторами: left и right."""
    # Язык системы здесь нарочно английский: интерфейс должен быть русским и тогда.
    QLocale.setDefault(QLocale(QLocale.Language.English))
    screens = tmp_path_factory.mktemp("qt") / "screens.json"
    screens.write_text(SCREENS, encoding="utf-8")
    # Имя файла без папки: по двоеточию после буквы диска Qt оборвала бы путь.
    with chdir(screens.parent):
        return QApplication(["tests", "-platform", f"offscreen:configfile={screens.name}"])


@pytest.fixture
def qapp(application: QApplication) -> Iterator[QApplication]:
    """Приложение, в котором после теста не остаётся открытых окон."""
    yield application
    application.closeAllWindows()
