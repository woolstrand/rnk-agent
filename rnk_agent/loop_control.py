"""Thread-safe pause/resume signal shared between agent_loop.run_loop
(main thread) and the dashboard's Flask routes (background thread)."""

from __future__ import annotations

import threading


class LoopControl:
    def __init__(self) -> None:
        self._paused = threading.Event()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()
