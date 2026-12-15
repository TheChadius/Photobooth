#!/usr/bin/env python3
"""Entry point for the NYE photo booth."""

from __future__ import annotations

import argparse
from pathlib import Path

from photobooth.app import PhotoBoothApp
from photobooth.config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="NYE Photo Booth")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.yaml (defaults to ./config.yaml)",
    )
    parser.add_argument(
        "--fullscreen",
        action="store_true",
        help="Force fullscreen regardless of config",
    )
    parser.add_argument(
        "--dry-run-print",
        action="store_true",
        help="Enqueue print jobs without sending to a printer",
    )
    parser.add_argument(
        "--camera",
        type=int,
        default=None,
        help="Camera device index override",
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.fullscreen:
        cfg.setdefault("display", {})["fullscreen"] = True
    if args.dry_run_print:
        cfg.setdefault("printer", {})["dry_run"] = True
    if args.camera is not None:
        cfg.setdefault("camera", {})["index"] = args.camera

    PhotoBoothApp(cfg).run()


if __name__ == "__main__":
    main()