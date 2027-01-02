#!/usr/bin/env python3
"""Speak a phrase through the robot's speaker, the same way the agent does.

Synthesizes the text on this Mac (macOS `say`, Russian text gets the
`tts.cyrillic_voice`) and uploads it to the rnk-rpi, which plays it on its
default output: the Bluetooth speaker when it is connected.

    .venv/bin/python tools/say.py "Hello, I am RNK"
    .venv/bin/python tools/say.py --volume 1.5 "Привет!"
    .venv/bin/python tools/say.py --check        # only show the output device
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rnk_agent.config import load_config  # noqa: E402
from rnk_agent.platform_client import PlatformClient, PlatformError  # noqa: E402
from rnk_agent.tts import pick_voice  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("text", nargs="*", help="what to say")
    parser.add_argument("--volume", type=float, default=1.0, help="gain, 0-4 (default 1.0)")
    parser.add_argument("--voice", help="override the macOS voice")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument(
        "--log", help="append what was said to this JSONL file (tools/listen.py uses it to spot echo)"
    )
    parser.add_argument("--check", action="store_true", help="only report the output device")
    parser.add_argument("--allow-builtin", action="store_true",
                        help="speak even when no Bluetooth speaker is connected (the Pi's "
                             "built-in output usually has nothing attached)")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    if args.voice:
        config.tts.voice = args.voice
        config.tts.cyrillic_voice = ""
    client = PlatformClient(config.platform, config.tts)

    try:
        out = client.audio_output()
        where = "Bluetooth" if out.get("bluetooth") else "built-in (no Bluetooth speaker)"
        print(f"output: {out.get('name')} [{where}]")
        if not out.get("bluetooth") and not args.allow_builtin and not args.check:
            # playing anyway "succeeds" silently; a supervisor must notice
            print("error: no Bluetooth speaker connected, nothing would be heard "
                  "(--allow-builtin to play anyway)", file=sys.stderr)
            return 2
    except PlatformError as exc:
        print(f"output: unknown ({exc})")

    if args.check:
        return 0
    text = " ".join(args.text).strip()
    if not text:
        parser.error("nothing to say")
    print(f"voice: {pick_voice(text, config.tts) or 'system default'}")
    try:
        result = client.say(text, args.volume)
    except PlatformError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{result.get('status')}: {result.get('bytes')} bytes")
    if args.log:
        with open(args.log, "a", encoding="utf-8") as log:
            log.write(json.dumps({"t": round(time.time(), 1), "text": text}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
