#!/usr/bin/env python3
"""Transcribe what the robot's camera mic hears into a log, for a supervisor.

Runs the agent's own speech pipeline (Pi audio feed -> VAD -> local
Whisper) and appends one JSON line per phrase to <state-dir>/heard.jsonl:

    {"t": 1798823330.1, "time": "18:10:04", "text": "...", "echo": false}

"echo" is true when the phrase closely matches something tools/say.py
spoke recently (it logs to <state-dir>/said.jsonl), i.e. the mic most
likely picked up the robot's own speaker.

    .venv/bin/python -u tools/listen.py --state-dir state/hunt
"""

from __future__ import annotations

import argparse
import difflib
import json
import signal
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rnk_agent.config import load_config  # noqa: E402
from rnk_agent.speech_pipeline import SpeechPipeline  # noqa: E402

ECHO_WINDOW_S = 25.0
ECHO_SIMILARITY = 0.5


def _norm(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def recent_said(path: Path, now: float) -> list[str]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines()[-20:]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if now - entry.get("t", 0) <= ECHO_WINDOW_S:
            out.append(entry.get("text", ""))
    return out


def is_echo(text: str, said: list[str]) -> bool:
    heard = _norm(text)
    for phrase in said:
        spoken = _norm(phrase)
        if heard and spoken and (
            heard in spoken
            or difflib.SequenceMatcher(None, heard, spoken).ratio() >= ECHO_SIMILARITY
        ):
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", default=str(ROOT / "state" / "hunt"))
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    args = parser.parse_args()

    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    heard_path = state / "heard.jsonl"
    said_path = state / "said.jsonl"
    config = load_config(Path(args.config))
    log = heard_path.open("a", encoding="utf-8", buffering=1)

    def on_transcript(text: str) -> None:
        now = time.time()
        entry = {
            "t": round(now, 1),
            "time": time.strftime("%H:%M:%S", time.localtime(now)),
            "text": text,
            "echo": is_echo(text, recent_said(said_path, now)),
        }
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    pipeline = SpeechPipeline(config.audio_stream, config.vad, config.stt, on_transcript)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    pipeline.start()
    print(f"listening, writing to {heard_path}", flush=True)
    try:
        while not stop.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    pipeline.stop()
    log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
