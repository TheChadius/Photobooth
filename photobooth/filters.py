"""Live and still-image color filters (LUT-accelerated for Raspberry Pi)."""

from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

FilterFn = Callable[[np.ndarray], np.ndarray]

# Precomputed 256-entry BGR lookup tables avoid 11 MB float32 copies per frame
_RAMP = np.arange(256, dtype=np.float32)

_COOL_LUT = np.stack(
    [
        np.clip(_RAMP * 1.15, 0, 255),  # B
        _RAMP,  # G
        np.clip(_RAMP * 0.90, 0, 255),  # R
    ],
    axis=-1,
).astype(np.uint8).reshape(256, 1, 3)

_WARM_LUT = np.stack(
    [
        np.clip(np.clip(_RAMP * 0.90, 0, 255) * 1.05, 0, 255),  # B
        np.clip(_RAMP * 1.05, 0, 255),  # G
        np.clip(np.clip(_RAMP * 1.15, 0, 255) * 1.05, 0, 255),  # R
    ],
    axis=-1,
).astype(np.uint8).reshape(256, 1, 3)

_SEPIA_KERNEL = np.array(
    [[0.272, 0.534, 0.131], [0.349, 0.686, 0.168], [0.393, 0.769, 0.189]],
    dtype=np.float32,
)

_CLAHE = cv2.createCLAHE(clipLimit=1.4, tileGridSize=(8, 8))


def _none(frame: np.ndarray) -> np.ndarray:
    return frame


def _bw(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def _sepia(frame: np.ndarray) -> np.ndarray:
    # cv2.transform on uint8 clips in C++ without allocating float32 intermediates
    return cv2.transform(frame, _SEPIA_KERNEL)


def _cool(frame: np.ndarray) -> np.ndarray:
    return cv2.LUT(frame, _COOL_LUT)


def _warm(frame: np.ndarray) -> np.ndarray:
    return cv2.LUT(frame, _WARM_LUT)


def _high_contrast(frame: np.ndarray) -> np.ndarray:
    # Mild CLAHE — stronger settings amplify sensor noise that inkjet dithering
    # makes worse on photo paper than on screen.
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l2 = _CLAHE.apply(l)
    out = cv2.cvtColor(cv2.merge([l2, a, b]), cv2.COLOR_LAB2BGR)
    return cv2.GaussianBlur(out, (3, 3), 0)


FILTERS: dict[str, FilterFn] = {
    "none": _none,
    "bw": _bw,
    "sepia": _sepia,
    "cool": _cool,
    "warm": _warm,
    "high_contrast": _high_contrast,
}

FILTER_LABELS: dict[str, str] = {
    "none": "No Filter",
    "bw": "B&W",
    "sepia": "Sepia",
    "cool": "Cool",
    "warm": "Warm",
    "high_contrast": "Contrast",
}


def apply_filter(frame: np.ndarray, name: str) -> np.ndarray:
    fn = FILTERS.get(name, _none)
    return fn(frame)


def available_filters(names: list[str] | None = None) -> list[str]:
    if not names:
        return list(FILTERS.keys())
    return [n for n in names if n in FILTERS]
