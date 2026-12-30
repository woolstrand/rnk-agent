"""Camera geometry and frame annotation for the LLM.

Small local models judge distances and angles in a raw frame poorly, but
read a ruler drawn into the image well. This module turns the camera's
pan/tilt and a calibrated lens model into:

  * floor-distance lines (25 / 50 / 100 / 200 cm from the robot's front),
  * a "rotate by N degrees" scale along the top edge (relative to the
    robot's body, so the number is exactly what to pass to ``rotate``),
  * a straight-ahead marker and a caption with the camera position,

and stitches several frames into one labeled panorama for ``scan``.

Lens model (equidistant, fitted to the 2026-12-29 field measurements, see
field_notes/2026-12-29-exploration and prompts/README.md): a ray at angle
``a`` from the optical axis lands ``f_px * a`` pixels from the image center,
horizontally and vertically. The camera sits ``height_cm`` above the floor,
``edge_offset_cm`` behind the robot's front edge. ``tilt`` maps linearly to
pitch (``tilt_level`` = level), ``pan`` to yaw. Calibration is for
640x480 frames and is scaled to other sizes.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

CAL_WIDTH, CAL_HEIGHT = 640, 480


@dataclass
class CameraModel:
    f_px: float = 418.0  # px per radian at 640x480
    height_cm: float = 18.8
    edge_offset_cm: float = 7.5
    tilt_level: float = -0.507
    tilt_deg_per_unit: float = 56.0
    pan_deg_per_unit: float = 180.0
    # Image column (at 640 px width, pan 0) of the robot's straight-ahead
    # direction. The camera mount is turned ~9.6 deg right (the arrow on
    # the platform edge showed at x ~ 250 at the camera's own pan 0); the
    # rnk-rpi corrects that (PAN_ZERO), so pan 0 is body-forward: x = 320.
    # Set 250 only against an rnk-rpi without the correction.
    axis_x: float = 320.0
    distance_lines_cm: list[int] = field(default_factory=lambda: [25, 50, 100, 200])

    # -- geometry (640x480 coordinates) ------------------------------------

    def pitch_deg(self, tilt: float) -> float:
        """Camera pitch, degrees above level (negative = looking down)."""
        return (tilt - self.tilt_level) * self.tilt_deg_per_unit

    def yaw_offset_deg(self) -> float:
        """Optical axis direction at pan 0, degrees right of the body axis."""
        return math.degrees((CAL_WIDTH / 2 - self.axis_x) / self.f_px)

    def camera_yaw_deg(self, pan: float) -> float:
        """Optical axis direction, degrees clockwise from the body axis."""
        return pan * self.pan_deg_per_unit + self.yaw_offset_deg()

    def bearing_deg(self, x: float, pan: float) -> float:
        """Body-relative direction (degrees clockwise) of image column x."""
        return self.camera_yaw_deg(pan) + math.degrees((x - CAL_WIDTH / 2) / self.f_px)

    def x_for_bearing(self, bearing: float, pan: float) -> float:
        return CAL_WIDTH / 2 + math.radians(bearing - self.camera_yaw_deg(pan)) * self.f_px

    def floor_row(self, distance_from_edge_cm: float, tilt: float) -> float | None:
        """Image row of the floor at this distance in front of the robot's
        edge (along the optical axis), or None if it's not in the picture."""
        dist = distance_from_edge_cm + self.edge_offset_cm
        if dist <= 0:
            return None
        below_level = math.atan2(self.height_cm, dist)
        offset = below_level + math.radians(self.pitch_deg(tilt))
        row = CAL_HEIGHT / 2 + offset * self.f_px
        return row if 0 <= row < CAL_HEIGHT else None

    def horizon_row(self, tilt: float) -> float:
        return CAL_HEIGHT / 2 + math.radians(self.pitch_deg(tilt)) * self.f_px

    def describe_view(self, pan: float, tilt: float) -> str:
        yaw = pan * self.pan_deg_per_unit
        pitch = self.pitch_deg(tilt)
        side = "ahead" if abs(yaw) < 5 else f"{abs(yaw):.0f} deg {'right' if yaw > 0 else 'left'}"
        if abs(pitch) < 4:
            vert = "level"
        else:
            vert = f"{abs(pitch):.0f} deg {'up' if pitch > 0 else 'down'}"
        return f"looking {side}, {vert}"


# -- drawing -------------------------------------------------------------

_LINE = (255, 220, 0)
_AHEAD = (0, 230, 255)
_TEXT_BG = (0, 0, 0)
_SCALE_Y = 24  # rotation scale band, below the camera's own timestamp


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
    draw.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), fill=_TEXT_BG)
    draw.text((x, y), text, font=font, fill=fill)


def annotate(jpeg: bytes, pan: float | None, tilt: float | None, model: CameraModel) -> bytes:
    """Draw the distance grid, rotation scale and caption onto a frame.

    Returns the original bytes unchanged if pan/tilt are unknown (a wrong
    ruler is worse than none) or the image can't be decoded.
    """
    if pan is None or tilt is None:
        return jpeg
    try:
        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    except Exception:
        return jpeg
    _draw_overlay(img, pan, tilt, model)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    return out.getvalue()


def _draw_overlay(img: Image.Image, pan: float, tilt: float, model: CameraModel) -> None:
    w, h = img.size
    sx, sy = w / CAL_WIDTH, h / CAL_HEIGHT
    s = min(sx, sy)
    draw = ImageDraw.Draw(img, "RGBA")
    small, big = _font(max(10, round(13 * s))), _font(max(12, round(16 * s)))

    # Floor distance lines (only meaningful for the floor in front of the
    # robot, i.e. while the camera looks roughly forward).
    if abs(model.camera_yaw_deg(pan)) <= 60:
        for d in model.distance_lines_cm:
            row = model.floor_row(d, tilt)
            if row is None:
                continue
            y = row * sy
            draw.line((0, y, w, y), fill=_LINE + (150,), width=max(1, round(s)))
            _label(draw, (w - 70 * s, y - 16 * s), f"{d} cm", small, fill=_LINE)

    # Straight-ahead marker (body axis), if in view.
    x0 = model.x_for_bearing(0.0, pan)
    if 0 <= x0 < CAL_WIDTH:
        draw.line((x0 * sx, _SCALE_Y * s, x0 * sx, h), fill=_AHEAD + (110,), width=max(1, round(2 * s)))

    # Rotation scale along the top: the number at a column is what to pass
    # to rotate to face it.
    first = math.ceil(model.bearing_deg(0, pan) / 10) * 10
    last = math.floor(model.bearing_deg(CAL_WIDTH - 1, pan) / 10) * 10
    for b in range(first, last + 1, 10):
        x = model.x_for_bearing(b, pan) * sx
        major = b % 30 == 0
        top = _SCALE_Y * s
        draw.line((x, top, x, top + (14 if major else 7) * s), fill=(255, 255, 255, 220), width=max(1, round(2 * s)))
        if major:
            b_wrapped = (b + 180) % 360 - 180
            text = "0" if b_wrapped == 0 else f"{b_wrapped:+d}"
            _label(draw, (x + 3 * s, top + 1 * s), text, small, fill=_AHEAD if b_wrapped == 0 else (255, 255, 255))

    caption = f"pan {pan:+.2f} tilt {tilt:+.2f}: {model.describe_view(pan, tilt)}"
    _label(draw, (6 * s, h - 22 * s), caption, big)


def panorama(tiles: list[tuple[bytes, float, float]], model: CameraModel, tile_width: int = 320) -> bytes:
    """Stitch (jpeg, pan, tilt) frames, left to right, into one strip, each
    tile annotated with its rotation scale and a direction label."""
    images = []
    for jpeg, pan, tilt in tiles:
        img = Image.open(io.BytesIO(jpeg)).convert("RGB")
        img = img.resize((tile_width, round(img.height * tile_width / img.width)))
        _draw_overlay(img, pan, tilt, model)
        draw = ImageDraw.Draw(img)
        yaw = (pan * model.pan_deg_per_unit + 180) % 360 - 180
        name = "AHEAD" if abs(yaw) < 20 else ("BEHIND" if abs(yaw) > 150 else ("RIGHT" if yaw > 0 else "LEFT"))
        _label(draw, (6, 46), f"{name} ({yaw:+.0f} deg)", _font(14), fill=(255, 220, 0))
        images.append(img)
    height = max(i.height for i in images)
    strip = Image.new("RGB", (tile_width * len(images) + 4 * (len(images) - 1), height), (40, 40, 40))
    for n, img in enumerate(images):
        strip.paste(img, (n * (tile_width + 4), 0))
    out = io.BytesIO()
    strip.save(out, format="JPEG", quality=85)
    return out.getvalue()


def model_from_config(vision_config) -> CameraModel:
    """CameraModel from a VisionConfig (rnk_agent.config)."""
    return CameraModel(
        f_px=vision_config.f_px,
        height_cm=vision_config.height_cm,
        edge_offset_cm=vision_config.edge_offset_cm,
        tilt_level=vision_config.tilt_level,
        tilt_deg_per_unit=vision_config.tilt_deg_per_unit,
        pan_deg_per_unit=vision_config.pan_deg_per_unit,
        axis_x=vision_config.axis_x,
    )
