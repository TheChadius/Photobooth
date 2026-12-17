#!/usr/bin/env python3
"""List CUPS printers and key PPD choices (run on the Pi).

Usage:
  python scripts/cups_probe.py                # inspects configured cups_name
  python scripts/cups_probe.py MG5420_IPP     # inspects a specific queue
"""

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
    if len(sys.argv) > 1:
        pq.cups_name = sys.argv[1]

    conn = cups.Connection()
    printers = conn.getPrinters()
    print("Printers:", ", ".join(printers) or "(none)")
    print("Target cups_name:", pq.cups_name)
    print("Admin profile:", pq.profile_summary())
    if pq.cups_name not in printers:
        raise SystemExit(f"Printer '{pq.cups_name}' not found.")

    info = printers[pq.cups_name]
    print("make-and-model:", info.get("printer-make-and-model", "?"))
    print("device-uri:", info.get("device-uri", "?"))

    ppd, ppd_path, err = pq._load_cups_ppd(conn, pq.cups_name)
    is_ipp = pq._is_ipp_everywhere_ppd(ppd)
    if err:
        print("PPD load error:", err)
        print("Detected driver mode: Raw IPP / AirPrint (no PPD — will send Q98 JPEG + PWG IPP options)")
    elif ppd is None:
        print("PPD load error: (unknown)")
        print("Detected driver mode: Raw IPP / AirPrint (no PPD — will send Q98 JPEG + PWG IPP options)")
    else:
        print("Detected driver mode:", "IPP Everywhere / Driverless PPD" if is_ipp else "Gutenprint / PPD")
        try:
            nick = ppd.findAttr("NickName")
            print("PPD NickName:", nick.value if nick else "(none)")
        except Exception as exc:  # noqa: BLE001
            print("PPD NickName error:", exc)

        keywords = pq._list_cups_option_keywords(ppd)
        print(f"PPD options found: {len(keywords)}")
        if keywords:
            print("  " + ", ".join(keywords[:40]) + (" ..." if len(keywords) > 40 else ""))

        page_choices = pq._cups_option_choices(ppd, "PageSize")
        four_by_six = [
            c
            for c in page_choices
            if any(tok in c.lower() for tok in ("4x6", "10x15", "288", "borderless", "fullbleed"))
        ]
        print(f"\n4x6 / Borderless PageSize matches ({len(four_by_six)} of {len(page_choices)}):")
        for c in four_by_six:
            print(f"  - {c}")

        for opt in (
            "MediaType",
            "cupsPrintQuality",
            "StpQuality",
            "ColorModel",
            "InputSlot",
            "StpFullBleed",
        ):
            choices = pq._cups_option_choices(ppd, opt)
            if not choices:
                continue
            print(f"\n{opt} ({len(choices)}):")
            for c in choices[:30]:
                print(f"  - {c}")

    if ppd_path:
        try:
            Path(ppd_path).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    # Mirror the real print path so orientation/margins match production jobs
    pq._cups_page_landscape = False if pq.paper_mode == "4x6" else pq.landscape
    built = pq._build_cups_options(conn, pq.cups_name)
    print("\nOptions that PhotoBooth will send:")
    for k, v in sorted(built.items()):
        print(f"  {k}={v}")

    if is_ipp:
        print("\nIPP Everywhere borderless check:")
        if "PageSize" in built and pq._is_borderless_page_size(built["PageSize"]):
            print(f"  Using borderless PPD size: PageSize={built['PageSize']}")
        elif "media-col" in built:
            print("  No .Borderless PageSize in PPD -> falling back to zero-margin media-col")
        else:
            print(f"  PageSize={built.get('PageSize', '(missing)')}")


if __name__ == "__main__":
    main()
