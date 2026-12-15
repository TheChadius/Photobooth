"""Webcam capture with MJPEG preference and a mock fallback."""

from __future__ import annotations

import sys
import time
from typing import Any

import cv2
import numpy as np


class CameraError(RuntimeError):
    pass


class Camera:
    def __init__(self, cfg: dict[str, Any]) -> None:
        cam = cfg["camera"]
        self.index = int(cam.get("index", 0))
        self.preview_width = int(cam.get("preview_width", 1280))
        self.preview_height = int(cam.get("preview_height", 720))
        self.fourcc = str(cam.get("fourcc", "MJPG"))
        self.autofocus = bool(cam.get("autofocus", False))
        self.focus = cam.get("focus")
        self.allow_mock = bool(cam.get("allow_mock", True))
        self._cap: cv2.VideoCapture | None = None
        self._mock = False
        self._t0 = time.time()

    @property
    def is_mock(self) -> bool:
        return self._mock

    def open(self) -> None:
        # CAP_DSHOW avoids slow MSMF open on many Windows webcams
        if sys.platform == "win32":
            cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(self.index)
        else:
            cap = cv2.VideoCapture(self.index)

        if cap.isOpened():
            fourcc = cv2.VideoWriter_fourcc(*self.fourcc)
            cap.set(cv2.CAP_PROP_FOURCC, fourcc)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.preview_width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.preview_height)
            cap.set(cv2.CAP_PROP_FPS, 30)
            if hasattr(cv2, "CAP_PROP_AUTOFOCUS"):
                cap.set(cv2.CAP_PROP_AUTOFOCUS, 1.0 if self.autofocus else 0.0)
            if self.focus is not None and hasattr(cv2, "CAP_PROP_FOCUS"):
                cap.set(cv2.CAP_PROP_FOCUS, float(self.focus))

            ok, _ = cap.read()
            if ok:
                self._cap = cap
                self._mock = False
                return
            cap.release()

        if not self.allow_mock:
            raise CameraError(f"Could not open camera index {self.index}")

        self._cap = None
        self._mock = True

    def read(self) -> np.ndarray:
        if self._mock:
            return self._mock_frame()
        assert self._cap is not None
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return self._mock_frame()
        return frame

    def capture_still(self) -> np.ndarray:
        """Grab a fresh frame for saving (same resolution as preview for now)."""
        # Drain a couple of buffered frames so the still is current
        frame = self.read()
        for _ in range(2):
            frame = self.read()
        return frame.copy()

    def release(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def _mock_frame(self) -> np.ndarray:
        """Animated placeholder so UI work can proceed without a webcam."""
        w, h = self.preview_width, self.preview_height
        t = time.time() - self._t0
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        # Soft gradient background
        xs = np.linspace(0, 1, w, dtype=np.float32)
        ys = np.linspace(0, 1, h, dtype=np.float32)
        grid_x, grid_y = np.meshgrid(xs, ys)
        frame[:, :, 0] = (40 + 30 * np.sin(t + grid_x * 3)).astype(np.uint8)
        frame[:, :, 1] = (50 + 40 * np.cos(t * 0.7 + grid_y * 2)).astype(np.uint8)
        frame[:, :, 2] = (70 + 50 * np.sin(t * 0.5 + grid_x + grid_y)).astype(np.uint8)

        # Fake "subject" oval that drifts
        cx = int(w * (0.5 + 0.08 * np.sin(t * 0.9)))
        cy = int(h * (0.48 + 0.05 * np.cos(t * 0.7)))
        axes = (int(w * 0.16), int(h * 0.28))
        cv2.ellipse(frame, (cx, cy), axes, 0, 0, 360, (220, 200, 180), -1)
        cv2.putText(
            frame,
            "MOCK CAMERA",
            (40, 60),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.2,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            "Connect webcam or wait for Acer A640",
            (40, 100),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (220, 220, 220),
            1,
            cv2.LINE_AA,
        )
        return frame