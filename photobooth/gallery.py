"""Saved photo listing and thumbnail helpers."""

from __future__ import annotations

from pathlib import Path

import cv2
import pygame


def list_saved_photos(output_dir: Path, *, limit: int = 60) -> list[Path]:
    """Newest-first finals only (skips *_raw.jpg and non-booth files)."""
    photos = [
        p
        for p in output_dir.glob("*.jpg")
        if not p.name.endswith("_raw.jpg") and p.name.startswith("booth_")
    ]
    photos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return photos[:limit]


def load_thumbnail(path: Path, size: tuple[int, int]) -> pygame.Surface | None:
    """Load a JPEG as a cover-cropped RGB pygame surface."""
    bgr = cv2.imread(str(path))
    if bgr is None:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    tw, th = size
    scale = max(tw / w, th / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)
    x0 = max(0, (nw - tw) // 2)
    y0 = max(0, (nh - th) // 2)
    crop = resized[y0 : y0 + th, x0 : x0 + tw]
    if crop.shape[0] != th or crop.shape[1] != tw:
        crop = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA)
    return pygame.image.frombuffer(crop.tobytes(), (tw, th), "RGB").convert()


class ThumbnailCache:
    def __init__(self, thumb_size: tuple[int, int] = (280, 160)) -> None:
        self.thumb_size = thumb_size
        self._cache: dict[str, pygame.Surface] = {}

    def get(self, path: Path) -> pygame.Surface | None:
        key = str(path.resolve())
        if key in self._cache:
            return self._cache[key]
        surf = load_thumbnail(path, self.thumb_size)
        if surf is not None:
            self._cache[key] = surf
        return surf

    def drop(self, path: Path) -> None:
        self._cache.pop(str(path.resolve()), None)

    def invalidate(self) -> None:
        self._cache.clear()