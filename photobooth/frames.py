"""PNG overlay frames and compositing helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


@dataclass
class FrameOverlay:
    key: str
    label: str
    path: Path
    rgba: np.ndarray  # HxWx4 uint8, RGB order from Pillow

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.rgba.shape[:2]
        return w, h


def _label_from_stem(stem: str) -> str:
    return stem.replace("_", " ").replace("-", " ").title()


def load_frames(frames_dir: Path) -> list[FrameOverlay]:
    frames: list[FrameOverlay] = []
    if not frames_dir.exists():
        return frames

    for path in sorted(frames_dir.glob("*.png")):
        img = Image.open(path).convert("RGBA")
        rgba = np.array(img)
        frames.append(
            FrameOverlay(
                key=path.stem,
                label=_label_from_stem(path.stem),
                path=path,
                rgba=rgba,
            )
        )
    return frames


def none_frame() -> FrameOverlay:
    """Transparent no-op frame so carousels always have a baseline."""
    rgba = np.zeros((100, 100, 4), dtype=np.uint8)
    return FrameOverlay(key="none", label="No Frame", path=Path(""), rgba=rgba)


def composite_bgr(
    bgr: np.ndarray,
    overlay: FrameOverlay | None,
    out_size: tuple[int, int] | None = None,
) -> np.ndarray:
    """Apply an RGBA overlay onto a BGR image. Optionally resize to out_size (w, h)."""
    if out_size is not None:
        w, h = out_size
        bgr = cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA)

    if overlay is None or overlay.key == "none":
        return bgr

    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    overlay_img = Image.fromarray(overlay.rgba)
    if overlay_img.size != base.size:
        overlay_img = overlay_img.resize(base.size, Image.Resampling.LANCZOS)

    composed = Image.alpha_composite(base, overlay_img).convert("RGB")
    return cv2.cvtColor(np.array(composed), cv2.COLOR_RGB2BGR)


def bgr_to_rgb_surface_array(bgr: np.ndarray) -> np.ndarray:
    """Convert BGR frame to contiguous RGB array for pygame.surfarray."""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    # pygame.surfarray expects (width, height, 3)
    return np.transpose(rgb, (1, 0, 2)).copy()