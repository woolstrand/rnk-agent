"""Read-only Flask app that serves rnk-agent's per-step JSON/JPEG records
(written by agent_loop.run_loop under `loop.log_dir`) to the dashboard UI.

Runs two ways:
  - embedded: `run_dashboard()` is started in a daemon thread by run_loop()
    while the agent is live.
  - standalone: `python -m rnk_agent.web.server --log-dir logs` serves the
    same files after the fact, with no agent process required.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from rnk_agent.loop_control import LoopControl

STATIC_DIR = Path(__file__).resolve().parent / "static"
# step JSON files are named "{iteration:05d}_{ts}.json" (see agent_loop._write_step_record)
_STEP_ID_RE = re.compile(r"^[0-9]{5}_[0-9A-Za-z]+$")


def create_app(log_dir: Path, control: LoopControl | None = None) -> Flask:
    # must be absolute: Flask's send_from_directory resolves relative paths
    # against app.root_path (rnk_agent/web/), not the process's cwd or log_dir's
    # own location, which silently 404s every frame if left relative
    log_dir = Path(log_dir).resolve()
    steps_dir = log_dir / "steps"
    frames_dir = log_dir / "frames"
    # standalone viewer (no live agent_loop) still gets a working, harmless control
    control = control or LoopControl()

    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/steps")
    def list_steps():
        steps = []
        for path in steps_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            steps.append({"id": path.stem, "iteration": data.get("iteration"), "timestamp": data.get("timestamp")})
        # iteration numbers restart from 1 on every agent run, so they alone don't
        # sort/identify steps across restarts - the timestamp (and, as a tie-break,
        # the id) does
        steps.sort(key=lambda s: (s["timestamp"] or "", s["id"]))
        return jsonify(steps)

    @app.get("/api/steps/<string:step_id>")
    def get_step(step_id: str):
        if not _STEP_ID_RE.match(step_id):
            abort(404)
        path = steps_dir / f"{step_id}.json"
        if not path.is_file():
            abort(404)
        return jsonify(json.loads(path.read_text()))

    @app.get("/api/frames/<path:relpath>")
    def get_frame(relpath: str):
        return send_from_directory(log_dir, relpath)

    @app.get("/api/loop-status")
    def loop_status():
        return jsonify({"paused": control.paused, "overlay": control.overlay})

    @app.post("/api/overlay")
    def set_overlay():
        """Switch the distance overlay on the model's frames (from the next
        step on; the prompt's mark instructions follow it)."""
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload.get("enabled"), bool):
            abort(400, description='must POST {"enabled": true|false}')
        control.set_overlay(payload["enabled"])
        return jsonify({"overlay": control.overlay})

    @app.post("/api/loop/pause")
    def loop_pause():
        control.pause()
        return jsonify({"paused": True})

    @app.post("/api/loop/resume")
    def loop_resume():
        control.resume()
        return jsonify({"paused": False})

    @app.post("/api/clear-history")
    def clear_history():
        # server-side check on top of the dashboard's own confirmation dialog,
        # so this is never triggerable by a bare/accidental POST
        payload = request.get_json(silent=True) or {}
        if payload.get("confirm") is not True:
            abort(400, description="must POST {\"confirm\": true} to clear history")

        cleared_steps = 0
        for path in steps_dir.glob("*.json"):
            path.unlink(missing_ok=True)
            cleared_steps += 1
        cleared_frames = 0
        for path in frames_dir.glob("*.jpg"):
            path.unlink(missing_ok=True)
            cleared_frames += 1
        return jsonify({"cleared_steps": cleared_steps, "cleared_frames": cleared_frames})

    return app


def run_dashboard(log_dir: Path, host: str, port: int, control: LoopControl | None = None) -> None:
    create_app(log_dir, control).run(host=host, port=port, threaded=True, use_reloader=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone viewer for rnk-agent step logs")
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    print(f"Serving dashboard for {args.log_dir} at http://{args.host}:{args.port}")
    run_dashboard(args.log_dir, args.host, args.port)


if __name__ == "__main__":
    main()
