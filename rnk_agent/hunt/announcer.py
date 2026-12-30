"""Speech that never blocks the robot: phrases are synthesized and sent in
a background thread. Stale chatter is dropped, important lines jump the
queue, and routine lines can be skipped at random so the robot doesn't
narrate every move."""

from __future__ import annotations

import queue
import random
import threading
import time


class Announcer(threading.Thread):
    #: estimated speaking rate for the pause between phrases
    CHARS_PER_S = 14.0
    LEAD_IN_S = 0.9  # rnk-rpi plays this much noise before each sound

    def __init__(self, platform, volume: float = 1.5, stale_s: float = 4.0,
                 routine_gap_s: float = 8.0):
        super().__init__(daemon=True)
        self._platform, self._volume, self._stale_s = platform, volume, stale_s
        self._routine_gap_s = routine_gap_s
        self._q: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = 0
        self._busy_until = 0.0
        self._last_routine = 0.0
        self._in_flight = False
        self._stop = threading.Event()

    def say(self, text: str, important: bool = False, chance: float = 1.0) -> None:
        """Queue a phrase. ``important`` lines go first and never expire;
        routine ones are spoken with probability ``chance``, at most one per
        ``routine_gap_s``, and dropped if they wait longer than ``stale_s``."""
        if not important and (random.random() > chance
                              or time.time() - self._last_routine < self._routine_gap_s):
            return
        self._seq += 1
        self._q.put((0 if important else 1, self._seq, time.time(), text))

    @property
    def speaking(self) -> bool:
        return time.time() < self._busy_until

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                prio, _, queued_at, text = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            wait = self._busy_until - time.time()
            if wait > 0:
                time.sleep(wait)
            if prio == 1 and (time.time() - queued_at > self._stale_s
                              or time.time() - self._last_routine < self._routine_gap_s):
                continue
            self._in_flight = True
            try:
                self._platform.say(text, self._volume)
            except Exception as exc:  # never kill the game over speech
                print(f"[say error] {exc}")
                continue
            finally:
                self._in_flight = False
            if prio == 1:
                self._last_routine = time.time()
            print(f"[say] {text}")
            self._busy_until = time.time() + self.LEAD_IN_S + len(text) / self.CHARS_PER_S

    def drain(self, timeout: float = 15.0) -> None:
        deadline = time.time() + timeout
        while (not self._q.empty() or self._in_flight or self.speaking) and time.time() < deadline:
            time.sleep(0.1)

    def stop(self) -> None:
        self._stop.set()
