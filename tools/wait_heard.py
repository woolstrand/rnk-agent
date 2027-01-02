#!/usr/bin/env python3
"""Wait until the listener (tools/listen.py) hears something new.

Blocks until <state-dir>/heard.jsonl gets a new phrase that is not the
robot's own voice (``echo``), then prints the new phrases and, last, the
cursor to pass next time. Returns after --timeout seconds with nothing
new, so a supervisor can check on other things in between.

    .venv/bin/python tools/wait_heard.py --state-dir state/companion --since 0
    -> 13:58:25  Робот, ты меня слышишь?
       cursor 1798894705.3
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def new_phrases(path: Path, since: float, include_echo: bool) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("t", 0) <= since:
            continue
        if entry.get("echo") and not include_echo:
            continue
        out.append(entry)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--since", type=float, default=None,
                        help="cursor from the last call (default: now, i.e. only new speech)")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--echo", action="store_true", help="also show the robot's own voice")
    args = parser.parse_args()

    path = Path(args.state_dir) / "heard.jsonl"
    since = time.time() if args.since is None else args.since
    deadline = time.time() + args.timeout
    phrases: list[dict] = []
    while time.time() < deadline:
        phrases = new_phrases(path, since, args.echo)
        if phrases:
            # give a following phrase of the same utterance a moment to land
            time.sleep(1.5)
            phrases = new_phrases(path, since, args.echo)
            break
        time.sleep(0.3)
    for p in phrases:
        flag = " [echo]" if p.get("echo") else ""
        print(f"{p.get('time', '?')}  {p.get('text', '')}{flag}")
    cursor = max([since] + [p.get("t", 0) for p in phrases])
    print(f"cursor {cursor}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
