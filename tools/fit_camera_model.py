"""Fit the camera model behind the distance overlay (rnk-rpi app/camera/overlay.py).

Measure: put an object on the floor in front of the robot, move the robot
to known distances (measured from the robot's front edge, e.g. backing
away in encoder-measured steps from contact), and note the image row
(640x480 frame) where the object's base meets the floor, at one or more
tilts. Then:

    python tools/fit_camera_model.py points.json

points.json = [[tilt, distance_cm, row], ...]. Without an argument the
2026-12-29 field measurements are used. f_px and tilt_deg_per_unit come
from independent measurements (rotation/pan and tilt series) and are kept
fixed; height, edge offset and the level tilt are fitted. Paste the printed
values into rnk-rpi's app/camera/constants.py (OVERLAY_*) and redeploy; the
agent, the web control panel and snapshots all use that one model.
Measure rows on plain frames (snapshot without overlay).
"""

from __future__ import annotations

import json
import math
import sys

FIELD_2026_12_29 = [
    (-0.85, 10, 440), (-0.85, 20, 360), (-0.85, 30, 295), (-0.85, 50, 222),
    (-0.85, 75, 188), (-0.85, 100, 170), (-0.6, 50, 340), (-0.6, 100, 278),
    (-0.6, 300, 232),
]
F_PX = 418.0
TILT_DEG_PER_UNIT = 56.0


def row(params, tilt, dist_cm):
    h, offset, tilt_level = params
    below_level = math.atan2(h, dist_cm + offset)
    pitch = math.radians((tilt - tilt_level) * TILT_DEG_PER_UNIT)
    return 240.0 + F_PX * (below_level + pitch)


def nelder_mead(f, x0, step, iters=4000):
    pts = [list(x0)] + [[v + (step[i] if i == j else 0) for i, v in enumerate(x0)] for j in range(len(x0))]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = sorted(range(len(pts)), key=vals.__getitem__)
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        c = [sum(p[i] for p in pts[:-1]) / (len(pts) - 1) for i in range(len(x0))]
        refl = [ci + (ci - wi) for ci, wi in zip(c, pts[-1])]
        fr = f(refl)
        if fr < vals[0]:
            exp = [ci + 2 * (ci - wi) for ci, wi in zip(c, pts[-1])]
            fe = f(exp)
            pts[-1], vals[-1] = (exp, fe) if fe < fr else (refl, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = refl, fr
        else:
            con = [ci + 0.5 * (wi - ci) for ci, wi in zip(c, pts[-1])]
            fc = f(con)
            if fc < vals[-1]:
                pts[-1], vals[-1] = con, fc
            else:
                pts = [[b + 0.5 * (v - b) for b, v in zip(pts[0], p)] for p in pts]
                vals = [f(p) for p in pts]
    return pts[0], vals[0]


def main() -> None:
    data = FIELD_2026_12_29
    if len(sys.argv) > 1:
        with open(sys.argv[1]) as fh:
            data = [tuple(p) for p in json.load(fh)]

    def loss(p):
        if p[0] <= 0:
            return 1e12
        return sum((row(p, t, d) - r) ** 2 for t, d, r in data)

    best = min(
        (nelder_mead(loss, [h, o, -0.5], [3, 5, 0.05]) for h in (8, 15, 25) for o in (0, 15, 30)),
        key=lambda pv: pv[1],
    )
    (h, offset, level), sse = best
    print(f"rms error: {math.sqrt(sse / len(data)):.1f} px over {len(data)} points")
    for t, d, r in data:
        print(f"  tilt {t:+.2f} {d:5.0f} cm: measured row {r:3.0f}, model {row(best[0], t, d):5.0f}")
    print("\n# rnk-rpi app/camera/constants.py")
    print(f"OVERLAY_F_PX = {F_PX}")
    print(f"OVERLAY_HEIGHT_CM = {h:.1f}")
    print(f"OVERLAY_EDGE_OFFSET_CM = {offset:.1f}")
    print(f"OVERLAY_TILT_LEVEL = {level:.3f}")
    print(f"OVERLAY_TILT_DEG_PER_UNIT = {TILT_DEG_PER_UNIT}")


if __name__ == "__main__":
    main()
