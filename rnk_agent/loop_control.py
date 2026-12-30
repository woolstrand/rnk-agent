"""Thread-safe controls shared between agent_loop.run_loop (main thread)
and the dashboard's Flask routes (background thread): pause/resume, and
whether the model sees the distance overlay on its frames."""

from __future__ import annotations

import threading


class LoopControl:
    def __init__(self, overlay: bool = True) -> None:
        self._paused = threading.Event()
        self._overlay = threading.Event()
        if overlay:
            self._overlay.set()

    @property
    def overlay(self) -> bool:
        return self._overlay.is_set()

    def set_overlay(self, enabled: bool) -> None:
        if enabled:
            self._overlay.set()
        else:
            self._overlay.clear()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()
