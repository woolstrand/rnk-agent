"""Live frames from the camera's RTSP stream (via go2rtc on this Mac by
default), decoded by ffmpeg in a background thread; ``latest()`` returns
the newest frame and when it arrived."""

from __future__ import annotations

import subprocess
import threading
import time

import numpy as np


class FrameReader(threading.Thread):
    def __init__(self, url: str, width: int = 640, height: int = 480, fps: int = 10):
        super().__init__(daemon=True)
        self.url, self.width, self.height, self.fps = url, width, height, fps
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._ts = 0.0
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None

    def run(self) -> None:
        size = self.width * self.height * 3
        while not self._stop.is_set():
            self._proc = subprocess.Popen(
                ["ffmpeg", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
                 "-rtsp_transport", "tcp", "-i", self.url,
                 "-vf", f"fps={self.fps},scale={self.width}:{self.height}",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            while not self._stop.is_set():
                buf = self._proc.stdout.read(size)
                if len(buf) < size:
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(self.height, self.width, 3)
                with self._lock:
                    self._frame, self._ts = frame, time.time()
            self._proc.kill()
            if not self._stop.is_set():
                time.sleep(1.0)  # stream dropped: reconnect

    def latest(self, newer_than: float = 0.0) -> tuple[np.ndarray | None, float]:
        with self._lock:
            if self._frame is None or self._ts <= newer_than:
                return None, self._ts
            return self._frame, self._ts

    def wait_frame(self, newer_than: float, timeout: float = 3.0) -> tuple[np.ndarray | None, float]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            frame, ts = self.latest(newer_than)
            if frame is not None:
                return frame, ts
            time.sleep(0.02)
        return None, 0.0

    def stop(self) -> None:
        self._stop.set()
        if self._proc:
            self._proc.kill()
