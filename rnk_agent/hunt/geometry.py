"""Feet row -> distance and column -> rotate angle, by interpolating the
rnk-rpi's overlay geometry (GET /rnk/camera/overlay with a dense ``lines``
list), so the hunt uses the same camera model as every overlay."""

from __future__ import annotations

import numpy as np

DENSE_LINES_CM = [5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 90, 110, 130, 160, 200, 250, 300, 400, 500]


class ViewGeometry:
    def __init__(self, overlay: dict):
        lines = sorted(overlay["floor_lines"], key=lambda l: l["y"])  # far (small y) .. near
        self._ys = np.array([l["y"] for l in lines])
        self._ds = np.array([l["distance_cm"] for l in lines])
        ticks = sorted(overlay["scale"], key=lambda t: t["x"])
        self._xs = np.array([t["x"] for t in ticks])
        # unwrap degrees so they increase left to right
        self._degs = np.unwrap(np.radians([t["deg"] for t in ticks]))
        self._degs = np.degrees(self._degs)
        self.caption = overlay.get("caption", "")

    @property
    def nearest_visible_cm(self) -> float:
        """Distance of the floor at the bottom edge (or the nearest line)."""
        return float(self._ds[-1]) if len(self._ds) else 0.0

    def distance_cm(self, y: float) -> float | None:
        """Distance of the floor at row ``y`` (0 top .. 1 bottom), or None
        above the farthest line (too far to tell)."""
        if len(self._ys) < 2 or y < self._ys[0]:
            return None
        if y >= self._ys[-1]:
            # below the nearest line: extrapolate to the bottom, floored at 0
            y0, y1, d0, d1 = self._ys[-2], self._ys[-1], self._ds[-2], self._ds[-1]
            return max(0.0, float(d1 + (y - y1) * (d1 - d0) / (y1 - y0)))
        return float(np.interp(y, self._ys, self._ds))

    def bearing_deg(self, x: float) -> float:
        """Rotate angle (clockwise +) that faces column ``x`` (0..1)."""
        if len(self._xs) < 2:
            return 0.0
        slope = (self._degs[-1] - self._degs[0]) / (self._xs[-1] - self._xs[0])
        if x < self._xs[0]:
            return float(self._degs[0] + (x - self._xs[0]) * slope)
        if x > self._xs[-1]:
            return float(self._degs[-1] + (x - self._xs[-1]) * slope)
        return float(np.interp(x, self._xs, self._degs))
