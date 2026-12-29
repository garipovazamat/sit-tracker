"""Проверяет, что программа из пакета находит человека: check_detector.py <папка снимков>."""

import sys
from pathlib import Path

import cv2

from sit_tracker.detector import PersonDetector
from sit_tracker.setup_cmd import models_dir

images = Path(sys.argv[1])
detector = PersonDetector(models_dir())
assert detector.find(cv2.imread(str(images / "astronaut.png"))[230:])[0], "человек не найден"
assert not detector.find(cv2.imread(str(images / "coffee.png")))[0], "чашка принята за человека"
