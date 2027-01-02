"""The hunt's reflexes: chase people around the room, fast, no LLM in the loop.

Every cycle takes the newest live frame (taken after the last motion
ended), finds people (Apple Vision), picks the nearest, and turns toward
them and/or lunges at full speed ("sport" motion profile) to reach just
past their feet. A lunge that bumps a close player scores a touch; one
after which the player is still right in front scores a tag.

The script is silent and only moves. A supervisor (Claude, or a person)
watches and steers it through files in ``state_dir``:

  events.jsonl   one JSON object per event (flushed at once): start,
                 detect, new_player, touch, tag, obstacle, blocked, stall, ...
  status.json    the current state, rewritten every cycle
  latest.jpg     the last decision frame, with the chosen box drawn
  control.json   read whenever it changes; keys (all optional):
                   paused: bool          stop moving (keeps watching)
                   stop: bool            end the game
                   speed: 0.1-1.0        lunge speed
                   max_lunge_cm: number
                   prefer: codename      chase this player when visible
                   ignore: [codenames]   never chase these
                   rename: {old: new}    e.g. {"P1": "Комета"}

The supervisor does all the talking (tools/say.py), naming new players
(P1, P2, ... until renamed) and reacting to events.

Camera: fixed at pan 0 and ``tilt`` for the whole game, so the overlay
geometry (feet row -> distance, column -> rotate angle) is fetched once.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from rnk_agent.platform_client import PlatformClient, PlatformError

from .appearance import signature, similarity
from .detect import Box, detect_people
from .geometry import DENSE_LINES_CM, ViewGeometry
from .stream import FrameReader
from .targets import Registry, Target


@dataclass
class HuntConfig:
    stream_url: str = "rtsp://localhost:8554/cam1"
    state_dir: Path = Path("state/hunt")
    tilt: float = -0.55
    duration_s: float = 300.0
    move_speed: float = 1.0
    rotate_speed: float = 1.0  # the sport profile caps turns at 0.9
    profile: str = "sport"
    # Kids never stand still in the centre: within aim_tolerance_deg lunge
    # straight away; within turn_and_lunge_deg turn and lunge in one go,
    # without waiting for a fresh frame; beyond that, turn only. (With a
    # 10 deg tolerance and re-aiming after every turn the robot mostly
    # rotated on the spot, field test 2026-12-30.)
    aim_tolerance_deg: float = 15.0
    turn_and_lunge_deg: float = 70.0
    # Aim this far past the feet: the platform is soft and weak, so reaching
    # a player is the point (the old "stop 10 cm short" rule is gone).
    overshoot_cm: float = 10.0
    # Short moves never reached speed and stalled at the start in the
    # field test (counted as false touches): keep lunges long enough.
    min_lunge_cm: float = 20.0
    max_lunge_cm: float = 120.0
    close_cm: float = 55.0  # a bump counts as a touch if the target was this close
    touch_min_travel_cm: float = 8.0  # ... and the robot really moved before it
    touch_cooldown_s: float = 6.0  # the same player can't be touched/tagged again sooner
    # Tag: after a lunge without a bump, the next settled frame still shows
    # the chased player's feet this close and roughly ahead -> a point.
    # Only registered players can be tagged (not "?" detections).
    tag_cm: float = 25.0
    tag_max_bearing_deg: float = 35.0
    # After a bump, a "player" that hasn't moved is an obstacle (a chair the
    # detector took for a person was rammed and scored again and again,
    # field test 2026-12-30): its colours are ignored for this long.
    obstacle_ttl_s: float = 30.0
    obstacle_still_iou: float = 0.6
    obstacle_turn_deg: float = 100.0
    reverse_cm: float = 25.0  # back off when the camera is blocked / after a bump
    search_step_deg: float = 60.0
    # After a motion the video lags: new images reach the Mac ~1.4 s after
    # the motion ends, and then take ~2 s more to sharpen (the camera's
    # encoder rebuilding quality after a big scene change). Deciding earlier
    # sees stale or smeared frames and misses people right in front.
    stream_latency_s: float = 1.5  # ignore frames arriving sooner than this after a motion
    settle_max_s: float = 3.0      # ...and take one once sharpness stops rising, or at this
    settle_gain: float = 0.03      # "stops rising": less than this relative gain per frame
    min_confidence: float = 0.45
    min_box_height: float = 0.15
    new_target_frames: int = 3  # unmatched sightings in a row before a new player id
    dry_run: bool = False
    save_frames: Path | None = None


@dataclass
class MotionOutcome:
    distance_cm: float = 0.0
    contact: bool = False
    stalled: bool = False


def plan(bearing: float, dist: float, cfg: HuntConfig) -> tuple[int, int | None]:
    """(rotate degrees or 0, lunge cm or None) for a target at ``bearing``
    whose feet are ``dist`` cm ahead (floor distance along the camera axis).

    Within ``aim_tolerance_deg``: lunge without turning. Within
    ``turn_and_lunge_deg``: turn, then lunge right away; the lunge covers
    the straight-line distance (dist / cos(bearing), at most 2x). Beyond:
    turn only.
    """
    if abs(bearing) > cfg.turn_and_lunge_deg:
        return round(bearing), None
    turn = round(bearing) if abs(bearing) > cfg.aim_tolerance_deg else 0
    reach = dist / max(math.cos(math.radians(bearing)), 0.5)  # edges are least reliable
    lunge = min(cfg.max_lunge_cm, max(cfg.min_lunge_cm, reach + cfg.overshoot_cm))
    return turn, round(lunge)


def is_touch(out: MotionOutcome, dist: float, cfg: HuntConfig) -> bool:
    """A lunge touched the target: it was close, the robot really moved
    (a stall at the start is just a failed start), and the wheels felt it
    (contact suspected or the motion stalled on the way)."""
    return (dist <= cfg.close_cm and out.distance_cm >= cfg.touch_min_travel_cm
            and (out.contact or out.stalled))


def is_tag(feet_cm: float | None, bearing: float, cfg: HuntConfig) -> bool:
    """After a lunge, a player seen this close and roughly ahead was reached."""
    return feet_cm is not None and feet_cm <= cfg.tag_cm and abs(bearing) <= cfg.tag_max_bearing_deg


def iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a.right, b.right) - max(a.left, b.left))
    iy = max(0.0, min(a.bottom, b.bottom) - max(a.top, b.top))
    inter = ix * iy
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Obstacle:
    signature: np.ndarray
    until: float


class Hunt:
    def __init__(self, platform: PlatformClient, registry: Registry, config: HuntConfig):
        self.p, self.reg, self.cfg = platform, registry, config
        self.frames = FrameReader(config.stream_url)
        self.geom: ViewGeometry | None = None
        self.score = 0
        self.motion_end = 0.0
        self.paused = False
        self.stopped = False
        self.prefer: str | None = None
        self.ignore: set[str] = set()
        self.obstacles: list[Obstacle] = []
        self.last_touch: dict[str, float] = {}
        self.counts = {"decisions": 0, "lunges": 0, "turns": 0, "touches": 0, "tags": 0,
                       "obstacles": 0, "stalls": 0, "blocked": 0}
        self._next_frame: np.ndarray | None = None  # settled frame already taken after a lunge
        self.current: dict = {}
        self._pending: list[np.ndarray] = []
        self._search_dir = 1
        self._misses = 0
        self._n = 0
        self._control_mtime = 0.0
        self._next_id = 1 + sum(1 for t in registry.targets if t.codename.startswith("P"))
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self._events = (self.cfg.state_dir / "events.jsonl").open("a", buffering=1)

    # -- supervisor interface ------------------------------------------------

    def event(self, name: str, /, **data) -> None:
        record = {"t": round(time.time(), 2), "event": name, **data}
        self._events.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps(record, ensure_ascii=False), flush=True)

    def _write_status(self) -> None:
        status = {"t": round(time.time(), 2), "score": self.score, "paused": self.paused,
                  "current": self.current, "counts": self.counts,
                  "players": [{"codename": t.codename, "description": t.description,
                               "touches": t.touches, "sightings": t.sightings,
                               "last_seen_ago_s": round(time.time() - t.last_seen, 1) if t.last_seen else None}
                              for t in self.reg.targets],
                  "obstacles": len(self.obstacles), "prefer": self.prefer, "ignore": sorted(self.ignore),
                  "speed": self.cfg.move_speed, "max_lunge_cm": self.cfg.max_lunge_cm}
        tmp = self.cfg.state_dir / "status.json.tmp"
        tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1))
        tmp.replace(self.cfg.state_dir / "status.json")

    def _read_control(self) -> None:
        path = self.cfg.state_dir / "control.json"
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return
        if mtime == self._control_mtime:
            return
        self._control_mtime = mtime
        try:
            ctl = json.loads(path.read_text() or "{}")
        except json.JSONDecodeError as exc:
            self.event("control_error", error=str(exc))
            return
        if "paused" in ctl and bool(ctl["paused"]) != self.paused:
            self.paused = bool(ctl["paused"])
            if self.paused and not self.cfg.dry_run:
                try:
                    self.p.stop()
                except PlatformError:
                    pass
        self.stopped = bool(ctl.get("stop", False))
        if "speed" in ctl:
            self.cfg.move_speed = min(1.0, max(0.1, float(ctl["speed"])))
        if "max_lunge_cm" in ctl:
            self.cfg.max_lunge_cm = min(150.0, max(20.0, float(ctl["max_lunge_cm"])))
        self.prefer = ctl.get("prefer") or None
        self.ignore = set(ctl.get("ignore") or [])
        for old, new in (ctl.get("rename") or {}).items():
            for t in self.reg.targets:
                if t.codename == old and new:
                    t.codename = new
                    self.event("renamed", old=old, new=new)
        self.event("control", paused=self.paused, stop=self.stopped, speed=self.cfg.move_speed,
                   max_lunge_cm=self.cfg.max_lunge_cm, prefer=self.prefer, ignore=sorted(self.ignore))

    # -- robot ---------------------------------------------------------------

    def _wait_report(self, cmd_id, timeout: float = 10.0, poll_s: float = 0.05) -> dict:
        """Poll fast until this command's motion report is out."""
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

    def _motion(self, kind: str, value: float) -> MotionOutcome:
        if self.cfg.dry_run:
            self.motion_end = time.time()
            return MotionOutcome()
        speed = self.cfg.move_speed if kind == "move" else self.cfg.rotate_speed
        try:
            send = self.p.move if kind == "move" else self.p.rotate
            cmd_id = send(value, speed, profile=self.cfg.profile).get("id")
            report = self._wait_report(cmd_id)
            stalled = report.get("outcome") in ("error", "failed")
            out = MotionOutcome(abs(float(report.get("distance_cm") or 0.0)),
                                bool(report.get("contact_suspected")) or stalled, stalled)
            if stalled:
                self.counts["stalls"] += 1
                self.event("stall", kind=kind, value=value, travelled_cm=out.distance_cm,
                           error=report.get("error"))
                self.p.reset_errors()
        except PlatformError as exc:
            self.event("motion_error", kind=kind, value=value, error=str(exc))
            out = MotionOutcome(stalled=True)
            try:
                self.p.reset_errors()
            except PlatformError:
                pass
        self.motion_end = time.time()
        return out

    # -- seeing --------------------------------------------------------------

    @staticmethod
    def _obstructed(frame: np.ndarray) -> bool:
        gray = frame.mean(axis=2)[::4, ::4]
        return gray.std() < 14 or gray.mean() < 25

    @staticmethod
    def _sharpness(frame: np.ndarray) -> float:
        g = frame.mean(axis=2)[::2, ::2]
        return float(np.abs(np.diff(g, axis=1)).mean() + np.abs(np.diff(g, axis=0)).mean())

    def _fresh_frame(self) -> np.ndarray | None:
        """A frame that shows the world after the last motion: arrived at
        least stream_latency_s after it, and no longer sharpening."""
        cfg = self.cfg
        frame, ts = self.frames.wait_frame(self.motion_end + cfg.stream_latency_s)
        cap = self.motion_end + cfg.settle_max_s
        if frame is None or ts >= cap:
            return frame
        sharp = self._sharpness(frame)
        while time.time() < cap:
            nxt, nts = self.frames.wait_frame(ts, timeout=max(0.05, cap - time.time()))
            if nxt is None:
                break
            nsharp = self._sharpness(nxt)
            frame, ts = nxt, nts
            if nsharp < sharp * (1 + cfg.settle_gain):
                break
            sharp = nsharp
        return frame

    def _is_obstacle(self, sig: np.ndarray | None) -> bool:
        now = time.time()
        self.obstacles = [o for o in self.obstacles if o.until > now]
        return sig is not None and any(similarity(sig, o.signature) >= 0.75 for o in self.obstacles)

    def _people(self, frame: np.ndarray) -> list[tuple[Box, np.ndarray | None]]:
        out = []
        for b in detect_people(frame, self.cfg.min_confidence):
            if b.height < self.cfg.min_box_height:
                continue
            sig = signature(frame, b)
            if self._is_obstacle(sig):
                continue
            out.append((b, sig))
        return out

    def _identify(self, sig: np.ndarray | None) -> Target | None:
        if sig is None:
            return None
        target, score = self.reg.match(sig)
        now = time.time()
        if target is not None:
            self._pending.clear()
            self.reg.update(target, sig)
            target.sightings += 1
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
            target.codename = f"P{self._next_id}"
            self._next_id += 1
            target.last_seen = now
            self.event("new_player", id=target.codename, colours=target.description,
                       frame=str(self.cfg.state_dir / "latest.jpg"))
            return target
        return None

    def _save(self, frame: np.ndarray, box: Box | None, text: str) -> None:
        from PIL import Image, ImageDraw

        img = Image.fromarray(frame)
        d = ImageDraw.Draw(img)
        if box is not None:
            w, h = img.size
            d.rectangle((box.left * w, box.top * h, box.right * w, box.bottom * h), outline=(255, 0, 0), width=3)
        d.rectangle((0, 0, 8 + 7 * len(text), 22), fill=(0, 0, 0))
        d.text((6, 5), text, fill=(255, 255, 0))
        img.save(self.cfg.state_dir / "latest.jpg", quality=80)
        if self.cfg.save_frames:
            self._n += 1
            img.save(self.cfg.save_frames / f"{self._n:04d}.jpg", quality=80)

    def _choose(self, people: list[tuple[Box, np.ndarray | None]]):
        """(box, sig, target) to chase: the preferred player if visible,
        else the nearest one not ignored."""
        options = []
        for box, sig in people:
            target = self._identify(sig) if sig is not None else None
            if target is not None and target.codename in self.ignore:
                continue
            options.append((box, sig, target))
        if not options:
            return None
        if self.prefer:
            for opt in options:
                if opt[2] is not None and opt[2].codename == self.prefer:
                    return opt
        return max(options, key=lambda o: o[0].bottom)  # nearest feet

    def _still_there(self, before: Box) -> bool:
        """After a bump: does the bumped "player" stay put (an obstacle)?"""
        time.sleep(0.8)
        frame = self._fresh_frame()
        if frame is None:
            return False
        boxes = detect_people(frame, self.cfg.min_confidence)
        if not boxes:
            return False
        near = max(boxes, key=lambda b: b.bottom)
        time.sleep(0.6)
        frame2, _ = self.frames.wait_frame(time.time())
        if frame2 is None:
            return False
        boxes2 = detect_people(frame2, self.cfg.min_confidence)
        near_cm = self.geom.distance_cm(near.bottom)
        close = near_cm is not None and near_cm <= self.cfg.close_cm + self.cfg.reverse_cm + 20
        return close and any(iou(near, b) >= self.cfg.obstacle_still_iou for b in boxes2)

    # -- the game ------------------------------------------------------------

    def setup(self) -> None:
        if self.cfg.save_frames:
            self.cfg.save_frames.mkdir(parents=True, exist_ok=True)
        if not self.cfg.dry_run:
            self.p.reset_errors()
        self.p.camera_ptz_absolute(pan=0.0, tilt=self.cfg.tilt)
        self.p.wait_until_camera_idle(target=(0.0, self.cfg.tilt))
        self.geom = ViewGeometry(self.p.camera_overlay(0.0, self.cfg.tilt, DENSE_LINES_CM))
        self.frames.start()
        if self.frames.wait_frame(0.0, timeout=15.0)[0] is None:
            raise RuntimeError(f"no frames from {self.cfg.stream_url}")
        self.motion_end = time.time()
        self.event("start", players=[t.codename for t in self.reg.targets],
                   duration_s=self.cfg.duration_s, profile=self.cfg.profile, dry_run=self.cfg.dry_run)

    def step(self) -> None:
        cfg = self.cfg
        self._read_control()
        self._write_status()
        if self.paused:
            time.sleep(0.3)
            return
        frame, self._next_frame = self._next_frame, None
        if frame is None:
            frame = self._fresh_frame()
        if frame is None:
            return
        if self._obstructed(frame):
            self.counts["blocked"] += 1
            self.event("blocked")
            self._motion("move", -cfg.reverse_cm)
            return

        people = self._people(frame)
        choice = self._choose(people) if people else None
        if choice is None:
            self._misses += 1
            self.current = {}
            if self._misses >= 2:
                self._misses = 0
                self._save(frame, None, "search")
                self.event("search", turn=cfg.search_step_deg * self._search_dir)
                self._motion("rotate", cfg.search_step_deg * self._search_dir)
            return
        self._misses = 0

        box, sig, target = choice
        name = target.codename if target else "?"
        bearing = self.geom.bearing_deg(box.cx)
        dist = self.geom.distance_cm(box.bottom)
        dist = 300.0 if dist is None else dist
        self._search_dir = 1 if bearing >= 0 else -1
        self.counts["decisions"] += 1
        turn, lunge = plan(bearing, dist, cfg)
        self.current = {"player": name, "bearing_deg": round(bearing), "feet_cm": round(dist),
                        "turn": turn, "lunge": lunge, "people_visible": len(people)}
        self._save(frame, box, f"{name} bearing {bearing:+.0f} dist {dist:.0f}")
        self.event("chase", **self.current)

        if turn:
            self.counts["turns"] += 1
            self._motion("rotate", turn)
        if lunge is None:
            return
        self.counts["lunges"] += 1
        out = self._motion("move", lunge)
        if not (out.contact or out.stalled):
            self._check_tag(target, name, dist)
            return
        if not is_touch(out, dist, cfg):
            self._motion("move", -cfg.reverse_cm)
            return
        # Bumped something close after a real lunge: a player, or an obstacle?
        self._motion("move", -cfg.reverse_cm)
        if self._still_there(box):
            if sig is not None:
                self.obstacles.append(Obstacle(sig, time.time() + cfg.obstacle_ttl_s))
            self.counts["obstacles"] += 1
            self.event("obstacle", looked_like=name, ignored_for_s=cfg.obstacle_ttl_s)
            self._motion("rotate", cfg.obstacle_turn_deg * -self._search_dir)
            return
        self._score("touch", target, name, travelled_cm=round(out.distance_cm))

    def _score(self, kind: str, target, name: str, **extra) -> None:
        now = time.time()
        if target is not None and now - self.last_touch.get(target.codename, 0) < self.cfg.touch_cooldown_s:
            self.event(f"{kind}_ignored", player=name, reason="cooldown")
            return
        if target is not None:
            self.last_touch[target.codename] = now
            target.touches += 1
        self.score += 1
        self.counts["touches" if kind == "touch" else "tags"] += 1
        self.event(kind, player=name, score=self.score, **extra)

    def _check_tag(self, target, name: str, dist_before: float) -> None:
        """After a lunge without a bump: is the chased player still right in
        front (reached), or did they get away? The frame is kept for the
        next decision, so this costs no extra wait."""
        frame = self._fresh_frame()
        self._next_frame = frame
        if frame is None:
            return
        best = None  # (feet_cm, bearing) of the closest person matching the target
        for box, sig in self._people(frame):
            if target is None or sig is None or similarity(sig, target.signature) < 0.55:
                continue
            feet = self.geom.distance_cm(box.bottom)
            bearing = self.geom.bearing_deg(box.cx)
            if feet is not None and (best is None or feet < best[0]):
                best = (feet, bearing)
        if target is not None and best is not None and is_tag(best[0], best[1], self.cfg):
            self._score("tag", target, name, feet_cm=round(best[0]))
        elif dist_before <= self.cfg.close_cm + 20:
            self.event("miss", player=name, feet_cm=round(dist_before))

    def run(self) -> None:
        self.setup()
        end = time.time() + self.cfg.duration_s
        try:
            while time.time() < end and not self.stopped:
                self.step()
        except KeyboardInterrupt:
            self.event("interrupted")
        finally:
            if not self.cfg.dry_run:
                try:
                    self.p.stop()
                except PlatformError:
                    pass
            self.frames.stop()
            self._write_status()
            self.event("end", score=self.score, counts=self.counts)
            self._events.close()
