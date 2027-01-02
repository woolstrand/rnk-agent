#!/usr/bin/env python3
"""Quick robot commands for a supervisor fulfilling requests by hand.

    .venv/bin/python tools/robot.py move 50             # cm, + forward
    .venv/bin/python tools/robot.py rotate -90          # deg, + clockwise (right)
    .venv/bin/python tools/robot.py look 0.25 -0.5 out.jpg   # pan (+ right), tilt, save frame
    .venv/bin/python tools/robot.py look - - out.jpg    # current aim, just a frame
    .venv/bin/python tools/robot.py stop

move/rotate wait for the motion to finish and print its report (distance,
heading change, contact). look waits until the camera has really arrived
(its "moving" flag is unreliable) and saves a frame with the distance and
direction overlay. Options: --speed (0-1], --sport (game motion profile).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rnk_agent.config import load_config  # noqa: E402
from rnk_agent.platform_client import PlatformClient, PlatformError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["move", "rotate", "look", "stop"])
    parser.add_argument("args", nargs="*")
    parser.add_argument("--speed", type=float, default=None)
    parser.add_argument("--sport", action="store_true")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    a = parser.parse_args()

    p = PlatformClient(load_config(Path(a.config)).platform)
    profile = "sport" if a.sport else None
    try:
        if a.command == "stop":
            print(json.dumps(p.stop()))
        elif a.command in ("move", "rotate"):
            if len(a.args) != 1:
                parser.error(f"{a.command} takes one number")
            value = float(a.args[0])
            sub = (p.move if a.command == "move" else p.rotate)(value, speed=a.speed, profile=profile)
            report = p.motion_report(p.wait_until_idle(sub.get("id")), sub.get("id")) or {}
            keep = ("outcome", "distance_cm", "heading_change_deg", "duration_s",
                    "contact_suspected", "contact_reasons", "error")
            print(json.dumps({k: report.get(k) for k in keep}, ensure_ascii=False))
        else:  # look
            if len(a.args) != 3:
                parser.error("look takes: pan tilt outfile (use - to keep pan/tilt)")
            pan, tilt, out = a.args
            if pan != "-" or tilt != "-":
                status = p.camera_status()
                target = (float(pan) if pan != "-" else float(status["pan"]),
                          float(tilt) if tilt != "-" else float(status["tilt"]))
                p.camera_ptz_absolute(*target)
                p.wait_until_camera_idle(target=target)
            Path(out).write_bytes(p.camera_snapshot(overlay=True))
            print(out)
    except PlatformError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
