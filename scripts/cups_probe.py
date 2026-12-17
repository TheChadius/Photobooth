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

    info = printers[pq.cups_name]
    print("make-and-model:", info.get("printer-make-and-model", "?"))
    print("device-uri:", info.get("device-uri", "?"))

    ppd, ppd_path, err = pq._load_cups_ppd(conn, pq.cups_name)
    if err:
        print("PPD load error:", err)
    elif ppd is None:
        print("PPD load error: (unknown)")
    else:
        try:
            nick = ppd.findAttr("NickName")
            print("PPD NickName:", nick.value if nick else "(none)")
        except Exception as exc:  # noqa: BLE001
            print("PPD NickName error:", exc)

        keywords = pq._list_cups_option_keywords(ppd)
        print(f"PPD options found: {len(keywords)}")
        if keywords:
            print("  " + ", ".join(keywords[:40]) + (" ..." if len(keywords) > 40 else ""))

        for opt in (
            "PageSize",
            "MediaType",
            "CNQuality",
            "StpQuality",
            "Quality",
            "ColorModel",
            "InputSlot",
            "StpBorderless",
            "CNGrayscale",
        ):
            choices = pq._cups_option_choices(ppd, opt)
            print(f"\n{opt} ({len(choices)}):")
            for c in choices[:30]:
                print(f"  - {c}")
            if len(choices) > 30:
                print(f"  ... +{len(choices) - 30} more")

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

    page = built.get("PageSize", "?")
    dims = pq._parse_page_size_inches(page)
    dim_txt = f"{dims[0]:.2f}x{dims[1]:.2f}in" if dims else "unparsed"
    print("\nQuality/media check (grainy / soft prints usually mean these are wrong):")
    print(f"  PageSize={page} -> {dim_txt}  (want ~4.00x6.00in, NOT 5x7/w360h504)")
    print(f"  StpQuality={built.get('StpQuality', '(missing)')}  (want None/Manual so PHOTO HIGH applies)")
    print(f"  StpImageType={built.get('StpImageType', '(missing)')}  (want Photo)")
    print(f"  StpDither={built.get('StpDither', '(missing)')}  (want EvenTone)")
    shrink = built.get("StpShrinkOutput") or built.get("StpiShrinkOutput") or "(missing)"
    print(f"  StpShrinkOutput={shrink}  (want Expand)")
    bleed = built.get("StpFullBleed") or built.get("StpBorderless") or "(missing)"
    print(f"  StpFullBleed/Borderless={bleed}  (want True for edge-to-edge)")
    print(f"  MediaType={built.get('MediaType', '(missing)')}  (want PhotoPlusGloss2)")
    print(
        f"  Resolution={built.get('Resolution', '(missing)')}  "
        "(want 605x600dpi PHOTO HIGH; 612x600dpi is T-SHIRT)"
    )

    print(
        "\nNote: On the MG5420, PageSize=4X6 feeds the upper cassette; "
        "Letter/A4 feeds the lower cassette. Prefer bordered 4X6 (not 4X6.bl) "
        "so frame artwork is not clipped by borderless overspray."
    )


if __name__ == "__main__":
    main()
