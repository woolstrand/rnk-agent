#!/usr/bin/env python3
"""Hunt game reflexes: the robot chases people around the room.

Fast local loop, no LLM and no speech: live frames from the camera stream
(go2rtc on this Mac: start the rnk-server control panel first), Apple
Vision finds people, the nearest is chased with turns and full-speed
"sport" lunges that stop just short of the feet; touches are scored on
real bumps, things that don't move after a bump become obstacles.

A supervisor (Claude) watches and steers it through files in --state-dir
(see rnk_agent/hunt/controller.py): events.jsonl, status.json, latest.jpg,
and control.json (pause, stop, speed, prefer/ignore players, rename P1 ->
a codename). The supervisor does all the talking (tools/say.py).

    .venv/bin/python tools/hunt.py --minutes 5
    .venv/bin/python tools/hunt.py --dry-run          # see, don't drive
    Ctrl-C, or {"stop": true} in control.json, ends the game.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
warnings.filterwarnings("ignore")

from rnk_agent.config import load_config  # noqa: E402
from rnk_agent.hunt.controller import Hunt, HuntConfig  # noqa: E402
from rnk_agent.hunt.targets import Registry  # noqa: E402
from rnk_agent.platform_client import PlatformClient  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--minutes", type=float, default=5.0)
    ap.add_argument("--stream", default=HuntConfig.stream_url, help="RTSP URL of the camera stream")
    ap.add_argument("--state-dir", default=str(ROOT / "state" / "hunt"),
                    help="events.jsonl, status.json, latest.jpg, control.json, players.json")
    ap.add_argument("--speed", type=float, default=1.0, help="lunge speed 0.1-1.0")
    ap.add_argument("--max-lunge", type=float, default=120.0, help="longest lunge, cm")
    ap.add_argument("--profile", default="sport", choices=["sport", "precise"])
    ap.add_argument("--dry-run", action="store_true", help="see, but don't drive")
    ap.add_argument("--save-frames", help="also keep every decision frame here")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    args = ap.parse_args()

    config = load_config(Path(args.config))
    platform = PlatformClient(config.platform, config.tts)
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    players = state_dir / "players.json"
    legacy = ROOT / "state" / "hunt_targets.json"
    registry = Registry.load(players if players.exists() else legacy)
    control = state_dir / "control.json"
    control.write_text("{}\n")  # every game starts unpaused, no preferences

    hunt = Hunt(platform, registry, HuntConfig(
        stream_url=args.stream, state_dir=state_dir, duration_s=args.minutes * 60,
        move_speed=args.speed, max_lunge_cm=args.max_lunge, profile=args.profile,
        dry_run=args.dry_run, save_frames=Path(args.save_frames) if args.save_frames else None,
    ))
    try:
        hunt.run()
    finally:
        registry.save(players)
    return 0


if __name__ == "__main__":
    sys.exit(main())
