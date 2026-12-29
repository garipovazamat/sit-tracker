"""То, что программа берёт у своей системы: у Windows — в модуле windows, у Linux — в остальных."""

import sys

if sys.platform == "win32":
    from sit_tracker.windows import (
        CameraChecker,
        Notifier,
        device_in_use,
        idle_seconds,
        list_cameras,
        mic_in_use,
    )
else:
    from sit_tracker.camera import CameraChecker, list_cameras
    from sit_tracker.media import device_in_use, mic_in_use
    from sit_tracker.system import idle_seconds
    from sit_tracker.ui.notify import Notifier

__all__ = [
    "CameraChecker",
    "Notifier",
    "device_in_use",
    "idle_seconds",
    "list_cameras",
    "mic_in_use",
]
