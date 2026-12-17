"""PNG overlay frames and compositing helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image


@dataclass
class FrameOverlay:
    key: str
    label: str
    path: Path
    rgba: np.ndarray  # HxWx4 uint8, RGB order from Pillow
    # Cached resized PIL Images and pygame Surfaces keyed by (w, h)
    _pil_cache: dict[tuple[int, int], Image.Image] = field(default_factory=dict, repr=False)
    _surf_cache: dict[tuple[int, int], Any] = field(default_factory=dict, repr=False)

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.rgba.shape[:2]
        return w, h

    def pil_for_size(self, size: tuple[int, int]) -> Image.Image:
        cached = self._pil_cache.get(size)
        if cached is not None:
            return cached
        img = Image.fromarray(self.rgba)
        if img.size != size:
            img = img.resize(size, Image.Resampling.LANCZOS)
        # Bound cache size so switching window sizes never leaks RAM
        if len(self._pil_cache) >= 4:
            self._pil_cache.clear()
        self._pil_cache[size] = img
        return img

    def surface_for_size(self, size: tuple[int, int]):  # noqa: ANN201
        """Pre-scaled pygame.Surface (convert_alpha) for sub-millisecond live preview blits."""
        import pygame

        cached = self._surf_cache.get(size)
        if cached is not None:
            return cached
        img = self.pil_for_size(size)
        surf = pygame.image.frombuffer(img.tobytes(), size, "RGBA")
        if pygame.display.get_surface() is not None:
            surf = surf.convert_alpha()
        if len(self._surf_cache) >= 6:
            self._surf_cache.clear()
        self._surf_cache[size] = surf
        return surf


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


def overlay_surface(overlay: FrameOverlay | None, size: tuple[int, int]):  # noqa: ANN201
    """Return cached pygame.Surface for live overlay blitting, or None."""
    if overlay is None or overlay.key == "none":
        return None
    w, h = size
    if w <= 0 or h <= 0:
        return None
    return overlay.surface_for_size((w, h))


def _resize_bgr(bgr: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Resize BGR image; AREA when shrinking, LANCZOS4 when enlarging."""
    w, h = size
    src_h, src_w = bgr.shape[:2]
    if (src_w, src_h) == (w, h):
        return bgr
    shrinking = src_w >= w and src_h >= h
    interp = cv2.INTER_AREA if shrinking else cv2.INTER_LANCZOS4
    return cv2.resize(bgr, (w, h), interpolation=interp)


def composite_bgr(
    bgr: np.ndarray,
    overlay: FrameOverlay | None,
    out_size: tuple[int, int] | None = None,
) -> np.ndarray:
    """Apply an RGBA overlay onto a BGR image (used for full-res still captures)."""
    if out_size is not None:
        bgr = _resize_bgr(bgr, out_size)

    if overlay is None or overlay.key == "none":
        return bgr

    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    overlay_img = overlay.pil_for_size(base.size)
    composed = Image.alpha_composite(base, overlay_img).convert("RGB")
    return cv2.cvtColor(np.array(composed), cv2.COLOR_RGB2BGR)


def bgr_to_rgb_surface_array(bgr: np.ndarray) -> np.ndarray:
    """Convert BGR frame to contiguous RGB array for pygame.surfarray."""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    # pygame.surfarray expects (width, height, 3)
    return np.transpose(rgb, (1, 0, 2)).copy()
