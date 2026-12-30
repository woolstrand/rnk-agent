"""Thin HTTP client for the rnk-rpi API (see the rnk-server/api_docs README).

Kept deliberately dumb: one method per endpoint, no retry/backoff magic.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import requests

from rnk_agent.config import PlatformConfig, TTSConfig
from rnk_agent.tts import TTSError, synthesize


class PlatformError(RuntimeError):
    """Raised when the rnk-rpi API returns an error or is unreachable."""


@dataclass
class ScheduleResult:
    raw: dict[str, Any]


class PlatformClient:
    last_snapshot_overlay: str | None = None

    def __init__(self, config: PlatformConfig, tts_config: TTSConfig | None = None):
        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._timeout = config.request_timeout_s
        self._tts_config = tts_config or TTSConfig()

    # -- low level -----------------------------------------------------

    def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        try:
            resp = requests.request(method, url, timeout=self._timeout, **kwargs)
        except requests.RequestException as exc:
            raise PlatformError(f"{method} {path} failed: {exc}") from exc

        if not resp.ok:
            try:
                detail = resp.json()
            except ValueError:
                detail = resp.text
            raise PlatformError(f"{method} {path} -> {resp.status_code}: {detail}")

        if resp.headers.get("content-type", "").startswith("application/json"):
            return resp.json()
        return {}

    # -- motion ----------------------------------------------------------

    def move(self, cm: float, speed: float | None = None, profile: str | None = None) -> dict[str, Any]:
        """``profile``: "precise" (platform default) or "sport" (games)."""
        body: dict[str, Any] = {"move": cm}
        if speed is not None:
            body["speed"] = speed
        if profile:
            body["profile"] = profile
        return self._request("POST", "/rnk/schedule", json=body)

    def rotate(self, deg: float, speed: float | None = None, profile: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"rotate": deg}
        if speed is not None:
            body["speed"] = speed
        if profile:
            body["profile"] = profile
        return self._request("POST", "/rnk/schedule", json=body)

    def stop(self) -> dict[str, Any]:
        """Stop the current motion and clear the queue."""
        return self._request("POST", "/rnk/stop")

    def schedule_status(self) -> dict[str, Any]:
        return self._request("GET", "/rnk/schedule")

    def reset_errors(self) -> dict[str, Any]:
        """Clear a recorded stall/obstacle error, re-enabling new move/rotate commands."""
        return self._request("POST", "/rnk/errors/reset")

    def reset_pose(self) -> dict[str, Any]:
        """Make the current position/heading the origin of the odometry pose."""
        return self._request("POST", "/rnk/pose/reset")

    @staticmethod
    def motion_report(status: dict[str, Any], command_id: int | None) -> dict[str, Any] | None:
        """The platform's report for ``command_id`` (actual wheel travel,
        heading change, duration, suspected contact), if ``status`` (from
        GET /rnk/schedule) has it. Older platform versions have none."""
        report = status.get("last_motion")
        if not isinstance(report, dict):
            return None
        if command_id is not None and report.get("id") != command_id:
            return None
        return report

    def wait_until_idle(self, command_id: int | None = None) -> dict[str, Any]:
        """Poll GET /rnk/schedule until the queue is empty and nothing is running.

        Raises PlatformError if the platform recorded a motion error (stall,
        obstacle) - so the move/rotate that caused it is reported as failed
        right away instead of "ok" - or if it's still moving at the timeout.
        The error says how far the wheels got, if the platform reports it.
        """
        deadline = time.monotonic() + self._config.poll_timeout_s
        status = self.schedule_status()
        while status.get("busy") and time.monotonic() < deadline:
            time.sleep(self._config.poll_interval_s)
            status = self.schedule_status()
        error = status.get("error")
        if error:
            message = f"motion failed: {error.get('message', error)}"
            report = self.motion_report(status, command_id)
            if report:
                message += (
                    f" - before stopping the wheels moved {report.get('distance_cm')} cm on "
                    f"average (left {report.get('left_cm')}, right {report.get('right_cm')}), "
                    f"heading changed {report.get('heading_change_deg')} deg"
                )
            raise PlatformError(message)
        if status.get("busy"):
            raise PlatformError(
                f"platform still moving after {self._config.poll_timeout_s}s; "
                "the motion may not have finished"
            )
        return status

    # -- camera ------------------------------------------------------------

    @staticmethod
    def _to_agent_pan(response: dict[str, Any]) -> dict[str, Any]:
        """rnk-rpi's ONVIF camera pans opposite to our pan convention (positive
        = look right) - this is the one place both directions of that flip
        happen, so every pan value crossing the boundary (sent or echoed back
        in a command result/status) stays in our convention."""
        if isinstance(response.get("pan"), (int, float)):
            return {**response, "pan": -response["pan"]}
        return response

    def camera_ptz_absolute(self, pan: float, tilt: float, zoom: float | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"pan": -pan, "tilt": tilt}
        if zoom is not None:
            payload["zoom"] = zoom
        return self._to_agent_pan(self._request("POST", "/rnk/camera/ptz/absolute", json=payload))

    def camera_ptz_relative(self, pan: float, tilt: float, zoom: float | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"pan": -pan, "tilt": tilt}
        if zoom is not None:
            payload["zoom"] = zoom
        return self._to_agent_pan(self._request("POST", "/rnk/camera/ptz/relative", json=payload))

    def camera_ptz_stop(self) -> dict[str, Any]:
        return self._to_agent_pan(self._request("POST", "/rnk/camera/ptz/stop"))

    def camera_home(self) -> dict[str, Any]:
        return self._to_agent_pan(self._request("POST", "/rnk/camera/home", json={}))

    def camera_status(self) -> dict[str, Any]:
        return self._to_agent_pan(self._request("GET", "/rnk/camera/status"))

    # Camera status pan/tilt within this of the commanded target = arrived.
    _PTZ_ARRIVE_TOL = 0.03
    # Position change below this between polls = not moving.
    _PTZ_STILL_TOL = 0.005
    _PTZ_MAX_WAIT_S = 20.0

    def wait_until_camera_idle(self, target: tuple[float, float] | None = None) -> dict[str, Any]:
        """Wait for a PTZ move to really finish.

        The camera's own "moving" flag is unreliable: it often reads false
        while a large pan is still in progress (field_notes/2026-12-29,
        section 5), so snapshots came out mid-pan or blurred. Wait until
        the reported pan/tilt reach ``target`` (agent pan convention), or,
        when there is no target or it can't be reached (mechanical limit),
        until the position stops changing for two consecutive polls.
        """
        if target is not None:
            target = (max(-1.0, min(1.0, target[0])), max(-1.0, min(1.0, target[1])))
        deadline = time.monotonic() + min(self._config.poll_timeout_s, self._PTZ_MAX_WAIT_S)
        prev: tuple[float, float] | None = None
        still_polls = 0
        status = self.camera_status()
        while time.monotonic() < deadline:
            pan, tilt = status.get("pan"), status.get("tilt")
            numeric = isinstance(pan, (int, float)) and isinstance(tilt, (int, float))
            if not numeric:
                if not status.get("moving"):
                    break  # nothing better to go on
            else:
                pos = (float(pan), float(tilt))
                arrived = target is not None and all(
                    abs(p - t) <= self._PTZ_ARRIVE_TOL for p, t in zip(pos, target)
                )
                if arrived and not status.get("moving"):
                    break
                if prev is not None and all(abs(p - q) <= self._PTZ_STILL_TOL for p, q in zip(pos, prev)):
                    still_polls += 1
                    if still_polls >= 2 and not status.get("moving"):
                        break
                else:
                    still_polls = 0
                prev = pos
            time.sleep(self._config.poll_interval_s)
            status = self.camera_status()
        return status

    def camera_snapshot(self, overlay: bool = False) -> bytes:
        """A JPEG frame. With ``overlay`` the rnk-rpi draws the distance
        overlay on it; ``last_snapshot_overlay`` then says whether it did
        ("drawn") or could not ("unavailable": plain frame served)."""
        url = f"{self._base_url}/rnk/camera/snapshot"
        params = {"scaled": "true"} if self._config.snapshot_scaled else {}
        if overlay:
            params["overlay"] = "true"
        try:
            resp = requests.get(url, params=params, timeout=self._timeout)
        except requests.RequestException as exc:
            raise PlatformError(f"GET /rnk/camera/snapshot failed: {exc}") from exc
        if not resp.ok:
            raise PlatformError(f"GET /rnk/camera/snapshot -> {resp.status_code}: {resp.text}")
        self.last_snapshot_overlay = resp.headers.get("X-Overlay") if overlay else None
        return resp.content

    def camera_overlay(self, pan: float | None = None, tilt: float | None = None,
                       lines: list[float] | None = None) -> dict[str, Any]:
        """Overlay marks (GET /rnk/camera/overlay) for the camera's current
        position, or for ``pan``/``tilt`` (agent convention, converted here).
        ``lines`` replaces the floor lines' distances. Directions in the
        result are body-relative words/rotate degrees: no sign conversion."""
        params: dict[str, Any] = {}
        if pan is not None and tilt is not None:
            params["pan"], params["tilt"] = -pan, tilt
        if lines:
            params["lines"] = ",".join(f"{d:g}" for d in lines)
        return self._request("GET", "/rnk/camera/overlay", params=params or None)

    # -- speech ------------------------------------------------------------

    def audio_output(self) -> dict[str, Any]:
        """Which output the platform plays audio on (GET /rnk/audio/output).

        ``bluetooth`` is true when speech goes to the Bluetooth speaker; false
        means it fell back to the Pi's built-in output.
        """
        return self._request("GET", "/rnk/audio/output")

    def say(self, text: str, volume: float) -> dict[str, Any]:
        """Speak through the platform's speaker.

        Synthesizes ``text`` locally (macOS `say`, see rnk_agent.tts) and
        uploads the resulting audio to the rnk-rpi, which plays it on the
        platform's speaker (POST /rnk/audio/play). ``volume`` is applied by
        the rnk-rpi during playback.
        """
        try:
            audio = synthesize(text, self._tts_config)
        except TTSError as exc:
            raise PlatformError(str(exc)) from exc
        result = self._request(
            "POST",
            "/rnk/audio/play",
            files={"audio": ("speech.aiff", audio, "audio/aiff")},
            data={"volume": str(volume)},
        )
        return {**result, "text": text, "volume": volume}

