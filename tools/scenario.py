#!/usr/bin/env python3
"""Start, stop and switch play scenarios (see scenarios/README.md).

    .venv/bin/python tools/scenario.py start companion
    .venv/bin/python tools/scenario.py start hunt --minutes 5
    .venv/bin/python tools/scenario.py status
    .venv/bin/python tools/scenario.py stop

Each scenario runs its background processes with state in state/<name>/
and logs there. Only one scenario runs at a time: starting one stops the
other. Speech is not part of it: the supervisor speaks with tools/say.py
--log state/<name>/said.jsonl and hears with tools/wait_heard.py.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "bin" / "python")
STATE = ROOT / "state"
CURRENT = STATE / "scenario.json"


def listener(state_dir: Path) -> list[str]:
    return [PY, "-u", str(ROOT / "tools" / "listen.py"), "--state-dir", str(state_dir)]


def processes(name: str, state_dir: Path, minutes: float) -> dict[str, list[str]]:
    if name == "companion":
        return {"listen": listener(state_dir)}
    if name == "hunt":
        return {
            "listen": listener(state_dir),
            "hunt": [PY, "-u", str(ROOT / "tools" / "hunt.py"),
                     "--state-dir", str(state_dir), "--minutes", str(minutes)],
        }
    raise SystemExit(f"unknown scenario {name!r} (hunt, companion)")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def load_current() -> dict:
    try:
        return json.loads(CURRENT.read_text())
    except (OSError, ValueError):
        return {}


def stop() -> None:
    cur = load_current()
    if not cur:
        print("nothing running")
        return
    state_dir = Path(cur["state_dir"])
    if "hunt" in cur.get("pids", {}):
        # end the game cleanly (it stops the motors and saves the players)
        (state_dir / "control.json").write_text('{"stop": true}')
        deadline = time.time() + 8
        while alive(cur["pids"]["hunt"]) and time.time() < deadline:
            time.sleep(0.3)
    for name, pid in cur.get("pids", {}).items():
        if alive(pid):
            os.kill(pid, signal.SIGTERM)
    time.sleep(0.5)
    for name, pid in cur.get("pids", {}).items():
        if alive(pid):
            os.kill(pid, signal.SIGKILL)
    CURRENT.unlink(missing_ok=True)
    print(f"stopped {cur['name']}")


def start(name: str, minutes: float) -> None:
    if load_current():
        stop()
    state_dir = STATE / name
    state_dir.mkdir(parents=True, exist_ok=True)
    pids = {}
    for proc, cmd in processes(name, state_dir, minutes).items():
        log = open(state_dir / f"{proc}.log", "a")
        pids[proc] = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                      start_new_session=True).pid
    CURRENT.write_text(json.dumps({"name": name, "state_dir": str(state_dir),
                                   "pids": pids, "started": time.time()}))
    print(f"started {name}: {pids}, state in {state_dir}")


def status() -> None:
    cur = load_current()
    if not cur:
        print("nothing running")
        return
    procs = ", ".join(f"{n} {'up' if alive(p) else 'DOWN'}" for n, p in cur["pids"].items())
    print(f"{cur['name']} for {(time.time() - cur['started']) / 60:.1f} min: {procs}; "
          f"state in {cur['state_dir']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["start", "stop", "status"])
    parser.add_argument("name", nargs="?", choices=["hunt", "companion"])
    parser.add_argument("--minutes", type=float, default=5.0, help="hunt length")
    a = parser.parse_args()
    if a.command == "start":
        if not a.name:
            parser.error("start which scenario?")
        start(a.name, a.minutes)
    elif a.command == "stop":
        stop()
    else:
        status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
