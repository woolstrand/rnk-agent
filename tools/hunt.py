#!/usr/bin/env python3
"""Hunt game: the robot chases people around the room on its own.

Fast local loop (no LLM): live frames from the camera stream (go2rtc on
this Mac: start the rnk-server control panel first), Apple Vision finds
people, the nearest one gets chased: snap turns, full-speed lunges that
stop just short of the feet, touches scored on bumps. Players are told
apart by clothing colours and get codenames, kept in a targets file
between games. All speech is Russian and never blocks the robot.

    .venv/bin/python tools/hunt.py                   # 5-minute game
    .venv/bin/python tools/hunt.py --minutes 2 --dry-run --save-frames /tmp/hunt
    Ctrl-C ends the game (the robot stops and announces the score).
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
    ap.add_argument("--targets", default=str(ROOT / "state" / "hunt_targets.json"),
                    help="players file (codenames + colours), loaded and saved")
    ap.add_argument("--speed", type=float, default=1.0, help="lunge speed 0.1-1.0")
    ap.add_argument("--max-lunge", type=float, default=120.0, help="longest lunge, cm")
    ap.add_argument("--dry-run", action="store_true", help="see and talk, but don't drive")
    ap.add_argument("--save-frames", help="save every decision frame here (debugging)")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    args = ap.parse_args()

    config = load_config(Path(args.config))
    platform = PlatformClient(config.platform, config.tts)
    targets_path = Path(args.targets)
    targets_path.parent.mkdir(parents=True, exist_ok=True)
    registry = Registry.load(targets_path)
    print(f"known players: {', '.join(t.codename for t in registry.targets) or 'none'}")

    hunt = Hunt(platform, registry, HuntConfig(
        stream_url=args.stream, duration_s=args.minutes * 60, move_speed=args.speed,
        max_lunge_cm=args.max_lunge, dry_run=args.dry_run,
        save_frames=Path(args.save_frames) if args.save_frames else None,
    ))
    try:
        hunt.run()
    finally:
        registry.save(targets_path)
        print(f"score {hunt.score}; players saved to {targets_path}")
        for t in registry.targets:
            print(f"  {t.codename}: {t.description}, seen {t.sightings}x, touched {t.touches}x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
