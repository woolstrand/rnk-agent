"""What the model sees: panoramas for ``scan`` and overlay-aware prompts.

The distance overlay itself (floor-distance lines, "rotate by" scale,
straight-ahead line, caption) is computed and drawn by the rnk-rpi from
its camera model (rnk-rpi ``app/camera/overlay.py``; ``GET
/rnk/camera/snapshot?overlay=true``), so the agent, the web control panel
and test runs all see the same marks. This module only

  * stitches several frames into one labelled panorama for ``scan``, and
  * keeps the prompt consistent with whether frames carry the overlay:
    ``[[overlay]]...[[/overlay]]`` text is kept only with the overlay on,
    ``[[no-overlay]]...[[/no-overlay]]`` only with it off.
"""

from __future__ import annotations

import io
import re

from PIL import Image, ImageDraw, ImageFont

#: Agent pan units to degrees (agent convention: positive = right).
PAN_DEG_PER_UNIT = 180.0

_BLOCK_RE = {
    True: (re.compile(r"\[\[no-overlay\]\].*?\[\[/no-overlay\]\]", re.S),
           re.compile(r"\[\[/?overlay\]\]")),
    False: (re.compile(r"\[\[overlay\]\].*?\[\[/overlay\]\]", re.S),
            re.compile(r"\[\[/?no-overlay\]\]")),
}


def select_overlay_text(text: str, overlay: bool) -> str:
    """Keep the prompt text that matches whether frames show the overlay."""
    drop, unwrap = _BLOCK_RE[bool(overlay)]
    text = unwrap.sub("", drop.sub("", text))
    # blocks on their own lines leave empty lines behind
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "Arial.ttf", "Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _label(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, font, fill=(255, 255, 255)) -> None:
    x, y = xy
    box = draw.textbbox((x, y), text, font=font)
    draw.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), fill=(0, 0, 0))
    draw.text((x, y), text, font=font, fill=fill)


def direction_name(pan: float) -> tuple[str, float]:
    """("AHEAD"/"LEFT"/"RIGHT"/"BEHIND", yaw degrees) for an agent pan."""
    yaw = round((pan * PAN_DEG_PER_UNIT + 180) % 360 - 180) + 0  # + 0: no "-0"
    if abs(yaw) < 20:
        return "AHEAD", yaw
    if abs(yaw) > 150:
        return "BEHIND", yaw
    return ("RIGHT" if yaw > 0 else "LEFT"), yaw


def panorama(tiles: list[tuple[bytes, float]], tile_width: int = 320) -> bytes:
    """Stitch (jpeg, agent pan) frames, left to right, into one strip, each
    labelled with its direction. Frames keep whatever overlay they carry."""
    images = []
    for jpeg, pan in tiles:
        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
        img = img.resize((tile_width, round(img.height * tile_width / img.width)))
        name, yaw = direction_name(pan)
        _label(ImageDraw.Draw(img), (6, 46), f"{name} ({yaw:+.0f} deg)", _font(14), fill=(255, 220, 0))
        images.append(img)
    height = max(i.height for i in images)
    strip = Image.new("RGB", (tile_width * len(images) + 4 * (len(images) - 1), height), (40, 40, 40))
    for n, img in enumerate(images):
        strip.paste(img, (n * (tile_width + 4), 0))
    out = io.BytesIO()
    strip.save(out, format="JPEG", quality=85)
    return out.getvalue()
