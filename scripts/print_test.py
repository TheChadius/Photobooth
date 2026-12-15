#!/usr/bin/env python3
"""Spool one image from output/ (or a path you pass) to the configured printer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from photobooth.config import load_config
from photobooth.printer import PrintQueue


def main() -> None:
    parser = argparse.ArgumentParser(description="Test photo booth Windows/CUPS printing")
    parser.add_argument(
        "image",
        nargs="?",
        type=Path,
        default=None,
        help="Image to print (defaults to newest booth_*.jpg in output/)",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    cfg = load_config()
    if args.dry_run:
        cfg["printer"]["dry_run"] = True

    image = args.image
    if image is None:
        candidates = sorted((ROOT / "output").glob("booth_*.jpg"), key=lambda p: p.stat().st_mtime)
        candidates = [p for p in candidates if not p.name.endswith("_raw.jpg")]
        if not candidates:
            raise SystemExit("No booth_*.jpg found in output/. Take a photo first.")
        image = candidates[-1]

    image = image.resolve()
    if not image.exists():
        raise SystemExit(f"File not found: {image}")

    print(f"Printing: {image}")
    print(f"Windows printer: {cfg['printer'].get('windows_name') or '(default)'}")
    print(f"dry_run: {cfg['printer'].get('dry_run')}")

    pq = PrintQueue(cfg, ROOT)
    pq.start()
    queued = pq.enqueue(image)
    pq._q.join()
    pq.stop()

    if pq.last_error:
        raise SystemExit(f"Print failed: {pq.last_error}")
    print(f"OK — jobs_done={pq.jobs_done} queued_copy={queued}")


if __name__ == "__main__":
    main()