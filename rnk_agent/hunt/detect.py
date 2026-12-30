"""People detection with Apple's Vision framework (macOS, no model download).

``detect_people(rgb)`` takes an HxWx3 uint8 RGB frame and returns boxes as
fractions of the frame with y measured from the TOP (image convention),
so ``box.bottom`` is where the person's feet are.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import Quartz
import Vision


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float
    confidence: float

    @property
    def cx(self) -> float:
        return (self.left + self.right) / 2

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top


def _cgimage(rgb: np.ndarray):
    h, w, _ = rgb.shape
    rgba = np.dstack([rgb, np.full((h, w), 255, np.uint8)]).tobytes()
    provider = Quartz.CGDataProviderCreateWithData(None, rgba, len(rgba), None)
    return Quartz.CGImageCreate(
        w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
        Quartz.kCGImageAlphaNoneSkipLast, provider, None, False,
        Quartz.kCGRenderingIntentDefault,
    )


def detect_people(rgb: np.ndarray, min_confidence: float = 0.3) -> list[Box]:
    request = Vision.VNDetectHumanRectanglesRequest.alloc().init()
    try:
        request.setUpperBodyOnly_(False)  # whole body: we need the feet
    except AttributeError:
        pass
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(_cgimage(rgb), None)
    ok, _err = handler.performRequests_error_([request], None)
    if not ok:
        return []
    boxes = []
    for obs in request.results() or []:
        conf = float(obs.confidence())
        if conf < min_confidence:
            continue
        r = obs.boundingBox()  # normalized, origin bottom-left
        x, y, w, h = r.origin.x, r.origin.y, r.size.width, r.size.height
        boxes.append(Box(left=x, top=1 - (y + h), right=x + w, bottom=1 - y, confidence=conf))
    return boxes
