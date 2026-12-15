#!/usr/bin/env python3
"""Headless smoke test: filter/frame composite + print queue dry-run."""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from photobooth.config import load_config
from photobooth.filters import apply_filter, available_filters
from photobooth.frames import composite_bgr, load_frames, none_frame
from photobooth.printer import PrintQueue


def main() -> None:
    cfg = load_config()
    cfg["printer"]["dry_run"] = True
    out = ROOT / "output"
    out.mkdir(exist_ok=True)

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[:] = (60, 80, 120)
    cv2.circle(frame, (640, 360), 160, (200, 190, 180), -1)

    filters = available_filters(cfg["assets"]["filters"])
    frames = [none_frame(), *load_frames(ROOT / "assets" / "frames")]
    assert frames, "No frames loaded — run scripts/generate_assets.py"

    filtered = apply_filter(frame, filters[1] if len(filters) > 1 else "none")
    final = composite_bgr(filtered, frames[1] if len(frames) > 1 else frames[0], out_size=(1800, 1200))
    path = out / "smoke_test.jpg"
    cv2.imwrite(str(path), final)
    print(f"Wrote {path} ({final.shape[1]}x{final.shape[0]})")

    pq = PrintQueue(cfg, ROOT)
    pq.start()
    queued = pq.enqueue(path)
    pq._q.join()
    pq.stop()
    print(f"Print queue dry-run ok → {queued}")
    print(f"Filters: {filters}")
    print(f"Frames: {[f.key for f in frames]}")
    print("SMOKE OK")


if __name__ == "__main__":
    main()