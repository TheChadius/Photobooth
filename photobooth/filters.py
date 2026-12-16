"""Live and still-image color filters."""

from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

FilterFn = Callable[[np.ndarray], np.ndarray]


def _none(frame: np.ndarray) -> np.ndarray:
    return frame


def _bw(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def _sepia(frame: np.ndarray) -> np.ndarray:
    kernel = np.array(
        [[0.272, 0.534, 0.131], [0.349, 0.686, 0.168], [0.393, 0.769, 0.189]],
        dtype=np.float32,
    )
    out = cv2.transform(frame, kernel)
    return np.clip(out, 0, 255).astype(np.uint8)


def _cool(frame: np.ndarray) -> np.ndarray:
    out = frame.astype(np.float32)
    out[:, :, 0] = np.clip(out[:, :, 0] * 1.15, 0, 255)  # B
    out[:, :, 2] = np.clip(out[:, :, 2] * 0.9, 0, 255)  # R
    return out.astype(np.uint8)


def _warm(frame: np.ndarray) -> np.ndarray:
    out = frame.astype(np.float32)
    out[:, :, 2] = np.clip(out[:, :, 2] * 1.15, 0, 255)  # R
    out[:, :, 0] = np.clip(out[:, :, 0] * 0.9, 0, 255)  # B
    # Mild brightness lift for inkjet prints
    out = np.clip(out * 1.05, 0, 255)
    return out.astype(np.uint8)


def _high_contrast(frame: np.ndarray) -> np.ndarray:
    # Mild CLAHE — stronger settings amplify sensor noise that inkjet dithering
    # makes worse on photo paper than on screen.
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.4, tileGridSize=(8, 8))
    l2 = clahe.apply(l)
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