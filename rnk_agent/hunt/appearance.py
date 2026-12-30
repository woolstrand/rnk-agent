"""Clothing colours of a detected person: a signature to tell players apart
and a short Russian description.

The camera sits low, so a person's box is mostly legs: the signature is a
histogram of named colours over the box (centre strip, to skip background
at the edges), and matching compares histograms.
"""

from __future__ import annotations

import numpy as np

from .detect import Box

#: Named colours, in signature order.
COLOURS = ["black", "white", "gray", "red", "orange", "yellow", "green", "cyan",
           "blue", "purple", "pink", "brown"]
#: Russian: feminine adjective (agrees with "одежда") and compound prefix.
RU_FEM = {"black": "чёрная", "white": "белая", "gray": "серая", "red": "красная",
          "orange": "оранжевая", "yellow": "жёлтая", "green": "зелёная", "cyan": "бирюзовая",
          "blue": "синяя", "purple": "фиолетовая", "pink": "розовая", "brown": "коричневая"}
RU_PREFIX = {"black": "чёрно", "white": "бело", "gray": "серо", "red": "красно",
             "orange": "оранжево", "yellow": "жёлто", "green": "зелёно", "cyan": "бирюзово",
             "blue": "сине", "purple": "фиолетово", "pink": "розово", "brown": "коричнево"}


def _hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x = rgb.astype(np.float32) / 255.0
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    mx, mn = x.max(axis=-1), x.min(axis=-1)
    d = mx - mn
    h = np.zeros_like(mx)
    nz = d > 1e-6
    rm = nz & (mx == r)
    gm = nz & (mx == g) & ~rm
    bm = nz & ~rm & ~gm
    h[rm] = ((g - b)[rm] / d[rm]) % 6
    h[gm] = (b - r)[gm] / d[gm] + 2
    h[bm] = (r - g)[bm] / d[bm] + 4
    h = h * 60.0
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0)
    return h, s, mx


def colour_names(rgb: np.ndarray) -> np.ndarray:
    """Index into COLOURS for every pixel."""
    h, s, v = _hsv(rgb)
    out = np.full(h.shape, COLOURS.index("gray"), np.int8)
    chromatic = (s >= 0.25) & (v >= 0.2)
    out[(v < 0.2)] = COLOURS.index("black")
    out[(~chromatic) & (v >= 0.2) & (s < 0.25) & (v > 0.75)] = COLOURS.index("white")
    def band(lo, hi, name):
        out[chromatic & (h >= lo) & (h < hi)] = COLOURS.index(name)
    band(0, 15, "red"); band(345, 361, "red")
    band(15, 40, "orange"); band(40, 65, "yellow"); band(65, 160, "green")
    band(160, 195, "cyan"); band(195, 255, "blue"); band(255, 290, "purple"); band(290, 345, "pink")
    # dark, desaturated oranges/reds read as brown
    out[chromatic & (h >= 10) & (h < 45) & (v < 0.5)] = COLOURS.index("brown")
    return out


def signature(rgb: np.ndarray, box: Box) -> np.ndarray | None:
    """Normalised colour histogram of the person's box (centre strip)."""
    h, w, _ = rgb.shape
    x0 = int((box.left + box.width * 0.25) * w)
    x1 = int((box.right - box.width * 0.25) * w)
    y0, y1 = int(max(0.0, box.top) * h), int(min(1.0, box.bottom) * h)
    crop = rgb[y0:y1, x0:x1]
    if crop.size < 300:
        return None
    hist = np.bincount(colour_names(crop).ravel(), minlength=len(COLOURS)).astype(np.float32)
    return hist / hist.sum()


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Histogram intersection, 0..1."""
    return float(np.minimum(a, b).sum())


def dominant(sig: np.ndarray, n: int = 2, min_share: float = 0.15) -> list[str]:
    order = np.argsort(sig)[::-1]
    return [COLOURS[i] for i in order[:n] if sig[i] >= min_share]


def describe(sig: np.ndarray) -> str:
    """Short Russian description, e.g. "красно-чёрная одежда"."""
    names = dominant(sig)
    if not names:
        return "пёстрая одежда"
    if len(names) == 1:
        return f"{RU_FEM[names[0]]} одежда"
    return f"{RU_PREFIX[names[0]]}-{RU_FEM[names[1]]} одежда"
