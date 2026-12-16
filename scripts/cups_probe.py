#!/usr/bin/env python3
"""List CUPS printers and key PPD choices (run on the Pi)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from photobooth.config import load_config
from photobooth.printer import PrintQueue


def main() -> None:
    try:
        import cups  # type: ignore
    except ImportError:
        raise SystemExit("Install python3-cups on the Pi first.") from None

    cfg = load_config()
    pq = PrintQueue(cfg, ROOT)
    conn = cups.Connection()
    printers = conn.getPrinters()
    print("Printers:", ", ".join(printers) or "(none)")
    print("Configured cups_name:", pq.cups_name)
    print("Admin profile:", pq.profile_summary())
    if pq.cups_name not in printers:
        raise SystemExit(f"Printer '{pq.cups_name}' not found.")

    for opt in ("PageSize", "StpQuality", "Quality", "MediaType", "ColorModel", "StpBorderless"):
        choices = pq._cups_ppd_choices(conn, pq.cups_name, opt)
        print(f"\n{opt} ({len(choices)}):")
        for c in choices:
            print(f"  - {c}")

    built = pq._build_cups_options(conn, pq.cups_name)
    print("\nOptions that PhotoBooth will send:")
    for k, v in sorted(built.items()):
        print(f"  {k}={v}")


if __name__ == "__main__":
    main()