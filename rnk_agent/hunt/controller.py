"""The hunt: chase people around the room, fast, with no LLM in the loop.

Every cycle takes the newest live frame (taken after the last motion
ended), finds people (Apple Vision), picks the nearest, and either snaps
toward them or lunges at full speed to stop just short of their feet.
Players are recognised by clothing colours and get codenames; a lunge that
bumps a close player scores a touch. Speech runs in its own thread and
never holds the robot up.

Camera: fixed at pan 0 and ``tilt`` for the whole game, so the overlay
geometry (feet row -> distance, column -> rotate angle) is fetched once.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from rnk_agent.platform_client import PlatformClient, PlatformError

from . import phrases
from .announcer import Announcer
from .appearance import signature, similarity
from .detect import Box, detect_people
from .geometry import DENSE_LINES_CM, ViewGeometry
from .stream import FrameReader
from .targets import Registry, Target


@dataclass
class HuntConfig:
    stream_url: str = "rtsp://localhost:8554/cam1"
    tilt: float = -0.55
    duration_s: float = 300.0
    move_speed: float = 1.0
    rotate_speed: float = 0.6
    # Kids never stand still in the centre: within aim_tolerance_deg lunge
    # straight away; within turn_and_lunge_deg turn and lunge in one go,
    # without waiting for a fresh frame; beyond that, turn only. (With a
    # 10 deg tolerance and re-aiming after every turn the robot mostly
    # rotated on the spot, field test 2026-12-30.)
    aim_tolerance_deg: float = 15.0
    turn_and_lunge_deg: float = 70.0
    stop_short_cm: float = 10.0  # aim lunges this far short of the feet
    # Short moves never reach speed and stalled at the start in the field
    # test (counted as false touches); keep lunges long enough to get going.
    min_lunge_cm: float = 20.0
    max_lunge_cm: float = 120.0
    close_cm: float = 55.0  # a bump counts as a touch if the target was this close
    touch_min_travel_cm: float = 8.0  # ... and the robot really moved before it
    reverse_cm: float = 25.0  # back off when the camera is blocked / after a bump
    search_step_deg: float = 60.0
    stream_latency_s: float = 0.4  # use frames at least this much newer than a motion's end
    min_confidence: float = 0.45
    min_box_height: float = 0.15
    new_target_frames: int = 3  # unmatched sightings in a row before a new codename
    reannounce_s: float = 25.0
    dry_run: bool = False
    save_frames: Path | None = None


def plan(bearing: float, dist: float, cfg: HuntConfig) -> tuple[int, int | None]:
    """(rotate degrees or 0, lunge cm or None) for a target at ``bearing``
    whose feet are ``dist`` cm ahead (floor distance along the camera axis).

    Within ``aim_tolerance_deg``: lunge without turning. Within
    ``turn_and_lunge_deg``: turn, then lunge right away; the lunge covers
    the straight-line distance (dist / cos(bearing)). Beyond: turn only.
    """
    if abs(bearing) > cfg.turn_and_lunge_deg:
        return round(bearing), None
    turn = round(bearing) if abs(bearing) > cfg.aim_tolerance_deg else 0
    reach = dist / max(math.cos(math.radians(bearing)), 0.5)  # edges are least reliable: at most 2x
    lunge = min(cfg.max_lunge_cm, max(cfg.min_lunge_cm, reach - cfg.stop_short_cm))
    return turn, round(lunge)


def is_touch(out: "MotionOutcome", dist: float, cfg: HuntConfig) -> bool:
    """A lunge touched the target: it was close, the robot really moved
    (a stall at the start is just a failed start), and the wheels felt it
    (contact suspected or the motion stalled on the way)."""
    return (dist <= cfg.close_cm and out.distance_cm >= cfg.touch_min_travel_cm
            and (out.contact or out.stalled))


@dataclass
class MotionOutcome:
    distance_cm: float = 0.0
    contact: bool = False
    stalled: bool = False


class Hunt:
    def __init__(self, platform: PlatformClient, registry: Registry, config: HuntConfig):
        self.p, self.reg, self.cfg = platform, registry, config
        self.voice = Announcer(platform)
        self.lines = phrases.PhraseBook()
        self.frames = FrameReader(config.stream_url)
        self.geom: ViewGeometry | None = None
        self.score = 0
        self.motion_end = 0.0
        self._pending: list[np.ndarray] = []
        self._search_dir = 1
        self._misses = 0
        self._n = 0

    # -- robot ---------------------------------------------------------------

    def _motion(self, kind: str, value: float) -> MotionOutcome:
        if self.cfg.dry_run:
            print(f"  (dry run) {kind} {value:+.0f}")
            self.motion_end = time.time()
            return MotionOutcome()
        speed = self.cfg.move_speed if kind == "move" else self.cfg.rotate_speed
        try:
            cmd_id = (self.p.move if kind == "move" else self.p.rotate)(value, speed).get("id")
            report = self._wait_report(cmd_id)
            stalled = report.get("outcome") in ("error", "failed")
            out = MotionOutcome(abs(float(report.get("distance_cm") or 0.0)),
                                bool(report.get("contact_suspected")) or stalled, stalled)
            if stalled:
                print(f"  motion stopped after {out.distance_cm:.0f} cm: {report.get('error')}")
                self.p.reset_errors()
        except PlatformError as exc:
            print(f"  motion failed: {exc}")
            out = MotionOutcome(stalled=True)
            try:
                self.p.reset_errors()
            except PlatformError:
                pass
        self.motion_end = time.time()
        return out

    def _wait_report(self, cmd_id, timeout: float = 10.0, poll_s: float = 0.05) -> dict:
        """Poll fast until this command's motion report is out (the shared
        wait_until_idle polls at the agent's slower pace)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.p.schedule_status()
            report = status.get("last_motion") or {}
            if status.get("busy"):
                time.sleep(poll_s)
                continue
            if status.get("error"):
                message = str(status["error"].get("message", status["error"]))
                base = report if report.get("id") == cmd_id else {}
                return {**base, "outcome": "error", "error": message}
            if report.get("id") == cmd_id:
                return report
            time.sleep(poll_s)
        raise PlatformError(f"motion {cmd_id} did not finish within {timeout}s")

    # -- seeing --------------------------------------------------------------

    @staticmethod
    def _obstructed(frame: np.ndarray) -> bool:
        gray = frame.mean(axis=2)[::4, ::4]
        return gray.std() < 14 or gray.mean() < 25

    def _fresh_frame(self) -> np.ndarray | None:
        frame, _ = self.frames.wait_frame(self.motion_end + self.cfg.stream_latency_s)
        return frame

    def _people(self, frame: np.ndarray) -> list[Box]:
        return [b for b in detect_people(frame, self.cfg.min_confidence)
                if b.height >= self.cfg.min_box_height]

    def _identify(self, frame: np.ndarray, box: Box) -> Target | None:
        sig = signature(frame, box)
        if sig is None:
            return None
        target, score = self.reg.match(sig)
        now = time.time()
        if target is not None:
            self._pending.clear()
            self.reg.update(target, sig)
            target.sightings += 1
            if now - target.last_announced > self.cfg.reannounce_s:
                self.voice.say(self.lines.spotted(target.codename), chance=0.85)
                target.last_announced = now
            target.last_seen = now
            return target
        # unknown: only register after a few consistent sightings
        if self._pending and similarity(sig, self._pending[-1]) < 0.5:
            self._pending.clear()
        self._pending.append(sig)
        if len(self._pending) >= self.cfg.new_target_frames:
            mean = np.mean(self._pending, axis=0)
            self._pending.clear()
            target = self.reg.add(mean / mean.sum())
            target.last_seen = target.last_announced = now
            print(f"  NEW TARGET {target.codename}: {target.description}")
            self.voice.say(self.lines.new_target(target.description, target.codename), important=True)
            return target
        return None

    def _save(self, frame: np.ndarray, box: Box | None, text: str) -> None:
        if not self.cfg.save_frames:
            return
        from PIL import Image, ImageDraw

        img = Image.fromarray(frame)
        d = ImageDraw.Draw(img)
        if box is not None:
            w, h = img.size
            d.rectangle((box.left * w, box.top * h, box.right * w, box.bottom * h), outline=(255, 0, 0), width=3)
        d.text((8, 8), text, fill=(255, 255, 0))
        self._n += 1
        img.save(self.cfg.save_frames / f"{self._n:04d}.jpg")

    # -- the game ------------------------------------------------------------

    def setup(self) -> None:
        self.cfg.save_frames and self.cfg.save_frames.mkdir(parents=True, exist_ok=True)
        if not self.cfg.dry_run:
            self.p.reset_errors()
        self.p.camera_ptz_absolute(pan=0.0, tilt=self.cfg.tilt)
        self.p.wait_until_camera_idle(target=(0.0, self.cfg.tilt))
        self.geom = ViewGeometry(self.p.camera_overlay(0.0, self.cfg.tilt, DENSE_LINES_CM))
        self.voice.start()
        self.frames.start()
        if self.frames.wait_frame(0.0, timeout=15.0)[0] is None:
            raise RuntimeError(f"no frames from {self.cfg.stream_url}")
        self.motion_end = time.time()

    def step(self) -> None:
        cfg = self.cfg
        frame = self._fresh_frame()
        if frame is None:
            return
        if self._obstructed(frame):
            print("camera blocked: backing off")
            self.voice.say(self.lines.line(phrases.BLOCKED), important=True)
            self._motion("move", -cfg.reverse_cm)
            return

        people = self._people(frame)
        if not people:
            self._misses += 1
            if self._misses >= 2:
                self._misses = 0
                self.voice.say(self.lines.line(phrases.SEARCH if random.random() < 0.7 else phrases.CHATTER), chance=0.3)
                self._save(frame, None, "search")
                self._motion("rotate", cfg.search_step_deg * self._search_dir)
            return
        self._misses = 0

        box = max(people, key=lambda b: b.bottom)  # nearest feet
        target = self._identify(frame, box)
        name = target.codename if target else "?"
        bearing = self.geom.bearing_deg(box.cx)
        dist = self.geom.distance_cm(box.bottom)
        dist = 300.0 if dist is None else dist
        self._search_dir = 1 if bearing >= 0 else -1
        self._save(frame, box, f"{name} bearing {bearing:+.0f} dist {dist:.0f}")
        print(f"{name}: bearing {bearing:+.0f} deg, feet {dist:.0f} cm")

        turn, lunge = plan(bearing, dist, cfg)
        if turn:
            self._motion("rotate", turn)
        if lunge is None:
            return
        if random.random() < 0.3:
            self.voice.say(self.lines.line(phrases.CHASE))
        out = self._motion("move", lunge)
        if is_touch(out, dist, cfg):
            self.score += 1
            if target:
                target.touches += 1
            print(f"  TOUCH {name}! score {self.score}")
            self.voice.say(self.lines.touch(target.codename if target else None, self.score), important=True)
            self._motion("move", -cfg.reverse_cm)  # jump back for the next round
        elif out.stalled:
            self._motion("move", -cfg.reverse_cm)
        elif dist <= cfg.close_cm + 20:
            self.voice.say(self.lines.line(phrases.MISS), chance=0.5)

    def run(self) -> None:
        self.setup()
        self.voice.say(self.lines.line(phrases.INTRO), important=True)
        end = time.time() + self.cfg.duration_s
        try:
            while time.time() < end:
                self.step()
        except KeyboardInterrupt:
            print("stopped by user")
        finally:
            if not self.cfg.dry_run:
                try:
                    self.p.stop()
                except PlatformError:
                    pass
            self.voice.say(self.lines.outro(self.score), important=True)
            self.voice.drain()
            self.frames.stop()
            self.voice.stop()
