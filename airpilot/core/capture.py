"""Adaptive frame encoding and perceptual diff detector to skip unchanged frames."""

from __future__ import annotations

import io
import time

import numpy as np
from PIL import Image

from airpilot.core.models import FramePacket, Rect


class FrameDiffDetector:
    """Computes normalized pixel change score between consecutive frames on a fast thumbnail."""

    def __init__(self, thumb_size: tuple[int, int] = (96, 54)) -> None:
        self.thumb_size = thumb_size
        self._prev: np.ndarray | None = None

    def score(self, image: Image.Image) -> float:
        gray = image.convert("L").resize(self.thumb_size, Image.Resampling.BILINEAR)
        arr = np.asarray(gray, dtype=np.float32) / 255.0
        if self._prev is None or self._prev.shape != arr.shape:
            self._prev = arr
            return 1.0
        diff = float(np.mean(np.abs(arr - self._prev)))
        self._prev = arr
        return diff

    def reset(self) -> None:
        self._prev = None


def encode_frame(
    image: Image.Image,
    source_rect: Rect,
    max_width: int = 1440,
    jpeg_quality: int = 72,
    active_app: str = "",
    active_title: str = "",
    diff_score: float = 1.0,
) -> FramePacket:
    """Fast-resize and JPEG-encode a PIL Image into a FramePacket with accurate coordinate mapping."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if max_width > 0 and rgb.width > max_width:
        ratio = max_width / float(rgb.width)
        new_h = max(1, int(round(rgb.height * ratio)))
        # BILINEAR is ~3x faster than LANCZOS with virtually identical accuracy for vision models
        rgb = rgb.resize((max_width, new_h), Image.Resampling.BILINEAR)

    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=max(30, min(95, jpeg_quality)), optimize=False)
    return FramePacket(
        image_bytes=buf.getvalue(),
        mime_type="image/jpeg",
        frame_width=rgb.width,
        frame_height=rgb.height,
        source_rect=source_rect,
        active_app=active_app,
        active_title=active_title,
        diff_score=diff_score,
        captured_at=time.time(),
    )
