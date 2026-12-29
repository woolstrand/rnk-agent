#!/usr/bin/env python3
"""Field-exploration helper for the rnk platform.

Usage:
  rnk.py look <pan> <tilt> <name> [note]   aim camera (absolute), wait, snapshot
  rnk.py snap <name> [note]                snapshot at current aim
  rnk.py move <cm> [speed] [note]          move, wait, log controller result
  rnk.py rotate <deg> [speed] [note]       rotate, wait, log controller result
  rnk.py status

Every action is appended to <FIELD_DIR>/log.jsonl; snapshots are saved as
<FIELD_DIR>/frames/NNN_<name>.jpg and the path is printed.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

PI = "http://192.168.1.20:5000/rnk"
FIELD_DIR = os.environ["FIELD_DIR"]
FRAMES = os.path.join(FIELD_DIR, "frames")
LOG = os.path.join(FIELD_DIR, "log.jsonl")
os.makedirs(FRAMES, exist_ok=True)


def req(method, path, body=None, timeout=15):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(PI + path, data=data, method=method,
                               headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read()
        ctype = resp.headers.get("Content-Type", "")
    return json.loads(raw) if "json" in ctype else raw


def log(entry):
    entry["t"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def next_index():
    return len([n for n in os.listdir(FRAMES) if n.endswith(".jpg")]) + 1


def wait_camera(timeout=15):
    deadline = time.time() + timeout
    st = req("GET", "/camera/status")
    while st.get("moving") and time.time() < deadline:
        time.sleep(0.4)
        st = req("GET", "/camera/status")
    time.sleep(1.5)  # status reports "not moving" slightly before the image settles
    return req("GET", "/camera/status")


def snap(name, note=""):
    st = req("GET", "/camera/status")
    img = req("GET", "/camera/snapshot?scaled=true", timeout=20)
    path = os.path.join(FRAMES, f"{next_index():03d}_{name}.jpg")
    with open(path, "wb") as f:
        f.write(img)
    log({"action": "snapshot", "file": os.path.relpath(path, FIELD_DIR),
         "pan": st.get("pan"), "tilt": st.get("tilt"), "note": note})
    print(path, f"(pan={st.get('pan'):.2f} tilt={st.get('tilt'):.2f})")


def look(pan, tilt, name, note=""):
    req("POST", "/camera/ptz/absolute", {"pan": float(pan), "tilt": float(tilt)})
    time.sleep(0.8)
    wait_camera()
    snap(name, note)


def controller_result():
    try:
        out = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "woolstrand@192.168.1.20",
             "journalctl -u rnk-rpi --since '-2min' --no-pager | grep -E ' ran |motion error' | tail -1"],
            capture_output=True, text=True, timeout=15).stdout.strip()
        return out.split("app.scheduler: ", 1)[-1]
    except Exception as exc:  # noqa: BLE001
        return f"(could not read log: {exc})"


def motion(kind, value, speed=0.4, note=""):
    st0 = req("GET", "/schedule")
    if st0.get("error"):
        print("ACTIVE MOTOR ERROR, not moving:", st0["error"])
        return
    req("POST", "/schedule", {kind: float(value), "speed": float(speed)})
    time.sleep(0.3)
    deadline = time.time() + 60
    st = req("GET", "/schedule")
    while st.get("busy") and time.time() < deadline:
        time.sleep(0.3)
        st = req("GET", "/schedule")
    result = controller_result()
    log({"action": kind, "value": float(value), "speed": float(speed),
         "error": st.get("error"), "controller": result, "note": note})
    print(result)
    if st.get("error"):
        print("MOTOR ERROR:", st["error"]["message"])


def main(argv):
    cmd = argv[1]
    if cmd == "look":
        look(argv[2], argv[3], argv[4], " ".join(argv[5:]))
    elif cmd == "snap":
        snap(argv[2], " ".join(argv[3:]))
    elif cmd in ("move", "rotate"):
        speed = float(argv[3]) if len(argv) > 3 else 0.4
        motion(cmd, argv[2], speed, " ".join(argv[4:]))
    elif cmd == "status":
        print(req("GET", "/camera/status"), req("GET", "/schedule"))
    elif cmd == "reset":
        req("POST", "/errors/reset")
        log({"action": "errors_reset"})
        print("errors reset")


if __name__ == "__main__":
    main(sys.argv)
