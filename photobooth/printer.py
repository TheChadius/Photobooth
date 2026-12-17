"""Background print queue with CUPS (Linux/Pi) and Windows GDI settings."""

from __future__ import annotations

import queue
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PAPER_MODES = ("4x6", "letter")
QUALITIES = ("draft", "normal", "high")


@dataclass
class PrintJob:
    image_path: Path
    enqueued_at: float


class PrintQueue:
    def __init__(self, cfg: dict[str, Any], root: Path) -> None:
        pcfg = cfg.get("printer", {})
        self.enabled = bool(pcfg.get("enabled", True))
        self.dry_run = bool(pcfg.get("dry_run", False))
        self.cups_name = str(pcfg.get("cups_name", "Canon_MG5420"))
        self.windows_name = str(pcfg.get("windows_name", "") or "")
        self.media = dict(pcfg.get("media", {}))

        # Runtime-tunable print profile (also shown on Admin)
        self.paper_mode = str(pcfg.get("paper_mode", "4x6")).lower()
        if self.paper_mode not in PAPER_MODES:
            self.paper_mode = "4x6"
        self.quality = str(pcfg.get("quality", "high")).lower()
        if self.quality not in QUALITIES:
            self.quality = "high"
        self.color = bool(pcfg.get("color", True))
        self.landscape = bool(pcfg.get("landscape", True))
        # Exact Windows form name from the Canon driver (see EnumForms)
        self.windows_form_4x6 = str(pcfg.get("windows_form_4x6", '4"x6" 10x15cm'))
        self.windows_form_letter = str(pcfg.get("windows_form_letter", "Letter"))
        self.safe_margin_in = float(pcfg.get("safe_margin_in", 0.06))
        self.print_dpi = int(pcfg.get("print_dpi", 300))
        self.margin_pad_in = float(pcfg.get("margin_pad_in", 0.0))
        # Full-bleed overspray compensation for Gutenprint (inches, *viewed* landscape edges).
        # StpFullBleed prints past the paper; without inset, frame index marks vanish.
        fb = pcfg.get("fullbleed_inset_in", {}) or {}
        self.fb_left_in = float(fb.get("left", 0.22))
        self.fb_right_in = float(fb.get("right", 0.14))
        self.fb_top_in = float(fb.get("top", 0.14))
        self.fb_bottom_in = float(fb.get("bottom", 0.14))
        # IPP Everywhere borderless inset (0.0 = pure edge-to-edge; bump to ~0.06 if overspray clips text)
        self.ipp_bleed_inset_in = float(pcfg.get("ipp_bleed_inset_in", 0.0))

        queue_dir = pcfg.get("queue_dir", "output/print_queue")
        self.queue_dir = root / queue_dir if not Path(queue_dir).is_absolute() else Path(queue_dir)
        self.queue_dir.mkdir(parents=True, exist_ok=True)

        self._q: queue.Queue[PrintJob | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_error: str | None = None
        self.jobs_done = 0
        self.cfg_ref = pcfg

    def sync_to_config(self) -> None:
        """Keep cfg dict in sync so labels/status stay accurate."""
        self.cfg_ref["dry_run"] = self.dry_run
        self.cfg_ref["paper_mode"] = self.paper_mode
        self.cfg_ref["quality"] = self.quality
        self.cfg_ref["color"] = self.color
        self.cfg_ref["landscape"] = self.landscape

    def profile_summary(self) -> str:
        color = "Color" if self.color else "B&W"
        return f"{self.paper_mode.upper()} · {self.quality} · {color}"

    def cycle_paper_mode(self) -> str:
        idx = PAPER_MODES.index(self.paper_mode) if self.paper_mode in PAPER_MODES else 0
        self.paper_mode = PAPER_MODES[(idx + 1) % len(PAPER_MODES)]
        self.sync_to_config()
        return self.paper_mode

    def cycle_quality(self) -> str:
        idx = QUALITIES.index(self.quality) if self.quality in QUALITIES else 0
        self.quality = QUALITIES[(idx + 1) % len(QUALITIES)]
        self.sync_to_config()
        return self.quality

    def toggle_color(self) -> bool:
        self.color = not self.color
        self.sync_to_config()
        return self.color

    def start(self) -> None:
        if not self.enabled:
            return
        self._thread = threading.Thread(target=self._worker, name="print-queue", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(None)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def enqueue(self, image_path: Path) -> Path:
        """Copy into the queue folder and schedule a print."""
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        dest = self.queue_dir / image_path.name
        if image_path.resolve() != dest.resolve():
            shutil.copy2(image_path, dest)
        job = PrintJob(image_path=dest, enqueued_at=time.time())
        if self.enabled:
            self._q.put(job)
        return dest

    @property
    def pending(self) -> int:
        return self._q.qsize()

    def _worker(self) -> None:
        while not self._stop.is_set():
            job = self._q.get()
            if job is None:
                break
            try:
                self._send(job.image_path)
                self.jobs_done += 1
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - surface to UI status
                self.last_error = str(exc)
            finally:
                self._q.task_done()

    def _send(self, image_path: Path) -> None:
        if self.dry_run:
            return

        if sys.platform.startswith("linux"):
            self._send_cups(image_path)
            return

        if sys.platform == "win32":
            self._send_windows(image_path)
            return

        raise RuntimeError(f"Printing not implemented on {sys.platform}")

    def _send_cups(self, image_path: Path) -> None:
        try:
            import cups  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "pycups is not installed. On the Pi: sudo apt install python3-cups"
            ) from exc

        conn = cups.Connection()
        printers = conn.getPrinters()
        if self.cups_name not in printers:
            available = ", ".join(printers) or "(none)"
            raise RuntimeError(
                f"CUPS printer '{self.cups_name}' not found. Available: {available}"
            )
        # Detect IPP Everywhere vs Gutenprint so we only apply Gutenprint's
        # asymmetric overspray workaround on Gutenprint queues.
        ppd, ppd_path, _err = self._load_cups_ppd(conn, self.cups_name)
        try:
            is_ipp = self._is_ipp_everywhere_ppd(ppd)
        finally:
            if ppd_path:
                try:
                    Path(ppd_path).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

        print_path = self._prepare_cups_page(image_path, is_ipp=is_ipp)
        options = self._build_cups_options(conn, self.cups_name)
        try:
            conn.printFile(self.cups_name, str(print_path), "PhotoBooth", options)
        finally:
            if print_path != image_path:
                try:
                    print_path.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _edge_fill_color(photo) -> tuple[int, int, int]:  # noqa: ANN001
        """Sample outer pixels so full-bleed overspray matches the frame edge."""
        w, h = photo.size
        band = max(2, min(w, h) // 40)
        patches = [
            photo.crop((0, 0, w, band)),
            photo.crop((0, h - band, w, h)),
            photo.crop((0, 0, band, h)),
            photo.crop((w - band, 0, w, h)),
        ]
        pixels: list[tuple[int, int, int]] = []
        for patch in patches:
            pixels.extend(patch.getdata())  # type: ignore[arg-type]
        if not pixels:
            return (0, 0, 0)
        n = len(pixels)
        r = sum(p[0] for p in pixels) // n
        g = sum(p[1] for p in pixels) // n
        b = sum(p[2] for p in pixels) // n
        return (r, g, b)

    def _is_ipp_everywhere_ppd(self, ppd) -> bool:  # noqa: ANN001
        """True when the queue is IPP Everywhere / driverless / raw AirPrint (no Gutenprint/Canon PPD)."""
        if ppd is None:
            # PPD-less raw IPP queue (e.g. MG5420_IPP when `-m everywhere` couldn't
            # build a PPD for AirPrint URF/JPEG) must receive standard IPP + JPEG,
            # never Gutenprint flags or PNG.
            return True
        keywords = self._list_cups_option_keywords(ppd)
        if any(k.startswith("Stp") or k == "CNQuality" for k in keywords):
            return False
        try:
            nick = ppd.findAttr("NickName")
            if nick and any(
                tok in str(nick.value).lower()
                for tok in ("everywhere", "driverless", "airprint", "ipp")
            ):
                return True
        except Exception:  # noqa: BLE001
            pass
        return True

    def _prepare_cups_page(self, image_path: Path, *, is_ipp: bool = False) -> Path:
        """
        Build a lossless PNG page matched to the PPD PageSize orientation.

        MG5420 4x6 is portrait in the PPD. Landscape booth photos are rotated
        CCW (view-left → page-bottom). On Gutenprint, StpFullBleed oversprays
        asymmetrically so we apply fullbleed_inset_in. On IPP Everywhere, Canon's
        firmware handles screening cleanly so we use ipp_bleed_inset_in (default 0).
        """
        from PIL import Image

        dpi = max(72, self.print_dpi)
        pad = max(0.0, self.margin_pad_in)
        photo = Image.open(image_path).convert("RGB")

        if self.paper_mode == "4x6":
            page_w_in, page_h_in = 4.0, 6.0
            # Landscape → portrait: view L/R/T/B map to page bottom/top/left/right
            if photo.width >= photo.height:
                photo = photo.rotate(90, expand=True)
            if is_ipp:
                edge = max(0.0, self.ipp_bleed_inset_in)
                ml = mr = mt = mb = edge
            else:
                ml = self.fb_top_in + pad  # view top
                mr = self.fb_bottom_in + pad  # view bottom
                mt = self.fb_right_in + pad  # view right
                mb = self.fb_left_in + pad  # view left (needs the most)
            use_cups_landscape = False
        elif self.landscape:
            page_w_in, page_h_in = (11.0, 8.5) if self.paper_mode == "letter" else (6.0, 4.0)
            ml = mr = mt = mb = self.safe_margin_in + pad
            use_cups_landscape = True
        else:
            page_w_in, page_h_in = (8.5, 11.0) if self.paper_mode == "letter" else (4.0, 6.0)
            ml = mr = mt = mb = self.safe_margin_in + pad
            use_cups_landscape = False

        self._cups_page_landscape = use_cups_landscape

        page_w = max(1, int(round(page_w_in * dpi)))
        page_h = max(1, int(round(page_h_in * dpi)))
        left = int(round(ml * dpi))
        right = int(round(mr * dpi))
        top = int(round(mt * dpi))
        bottom = int(round(mb * dpi))
        box_w = max(1, page_w - left - right)
        box_h = max(1, page_h - top - bottom)

        scale = min(box_w / photo.width, box_h / photo.height)
        new_w = max(1, int(round(photo.width * scale)))
        new_h = max(1, int(round(photo.height * scale)))
        resized = photo.resize((new_w, new_h), Image.Resampling.LANCZOS)

        fill = self._edge_fill_color(resized)
        canvas = Image.new("RGB", (page_w, page_h), fill)
        x0 = left + (box_w - new_w) // 2
        y0 = top + (box_h - new_h) // 2
        canvas.paste(resized, (x0, y0))

        if is_ipp:
            # AirPrint / raw IPP printers (like MG5420) accept image/jpeg and often
            # reject image/png with "Print job was not accepted". subsampling=0 (4:4:4)
            # at Q98 keeps gold frame text and fine lines sharp with zero chroma blur.
            out = self.queue_dir / f"_cups_page_{image_path.stem}.jpg"
            canvas.save(out, format="JPEG", quality=98, subsampling=0, dpi=(dpi, dpi))
            return out

        out = self.queue_dir / f"_cups_page_{image_path.stem}.png"
        canvas.save(out, format="PNG", dpi=(dpi, dpi), optimize=True)
        return out

    def _load_cups_ppd(self, conn, printer_name: str):  # noqa: ANN001
        """
        Load the printer PPD once.

        Returns (ppd_object_or_None, temp_path_or_None, error_or_None).
        Caller must delete temp_path when done.
        """
        try:
            import cups  # type: ignore

            ppd_path = conn.getPPD(printer_name)
            return cups.PPD(ppd_path), ppd_path, None
        except Exception as exc:  # noqa: BLE001
            return None, None, str(exc)

    def _cups_option_choices(self, ppd, option: str) -> list[str]:  # noqa: ANN001
        """Return allowed values for a PPD option (empty if unknown)."""
        if ppd is None:
            return []
        try:
            opt = ppd.findOption(option)
            if opt is None:
                return []
            # pycups Option uses attribute access: opt.choices, not opt["choices"]
            return [c["choice"] for c in opt.choices]
        except Exception:  # noqa: BLE001
            return []

    def _cups_ppd_choices(self, conn, printer_name: str, option: str) -> list[str]:  # noqa: ANN001
        """Convenience wrapper used by cups_probe (loads PPD per call)."""
        ppd, ppd_path, _err = self._load_cups_ppd(conn, printer_name)
        try:
            return self._cups_option_choices(ppd, option)
        finally:
            if ppd_path:
                try:
                    Path(ppd_path).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

    def _list_cups_option_keywords(self, ppd) -> list[str]:  # noqa: ANN001
        if ppd is None:
            return []
        names: list[str] = []

        def walk(group) -> None:  # noqa: ANN001
            for opt in group.options:
                names.append(opt.keyword)
            for sub in getattr(group, "subgroups", []) or []:
                walk(sub)

        try:
            for group in ppd.optionGroups:
                walk(group)
        except Exception:  # noqa: BLE001
            return names
        return names

    @staticmethod
    def _parse_page_size_inches(name: str) -> tuple[float, float] | None:
        """
        Parse a PPD PageSize keyword into (short_edge, long_edge) inches.

        Gutenprint custom sizes look like w288h432 (points) or w101.6h152.4mm.
        Never treat digit characters inside those numbers as '4x6' tokens —
        w360h504 is 5x7 but contains both digits 4 and 6.
        """
        low = name.lower().strip()
        if (
            low in ("4x6", "4x6.bl", "w4h6")
            or low.startswith("4x6")
            or "na_index-4x6" in low
            or "4x6in" in low
        ):
            return (4.0, 6.0)
        if low in ("5x7", "5x7.bl") or low.startswith("5x7") or "5x7in" in low:
            return (5.0, 7.0)
        if (
            low in ("letter", "na_letter", "letter.bl")
            or low.startswith("letter")
            or "na_letter" in low
        ):
            return (8.5, 11.0)
        if "10x15" in low or "15x10" in low:
            return (4.0, 6.0)  # 10x15cm

        m = re.match(
            r"^w(\d+(?:\.\d+)?)h(\d+(?:\.\d+)?)(mm)?(?:\..*)?$",
            low,
        )
        if m:
            a, b = float(m.group(1)), float(m.group(2))
            if m.group(3) == "mm":
                a_in, b_in = a / 25.4, b / 25.4
            else:
                # PostScript points
                a_in, b_in = a / 72.0, b / 72.0
            short, long_ = sorted((a_in, b_in))
            return (short, long_)

        # Explicit inch tokens like 4inx6in
        m = re.search(r"(\d+(?:\.\d+)?)\s*in[x×](\d+(?:\.\d+)?)\s*in", low)
        if m:
            return tuple(sorted((float(m.group(1)), float(m.group(2)))))  # type: ignore[return-value]

        return None

    @staticmethod
    def _is_borderless_page_size(name: str) -> bool:
        low = name.lower()
        return low.endswith(".bl") or "borderless" in low or "fullbleed" in low

    def _pick_cups_page_size(
        self,
        choices: list[str],
        *,
        prefer_borderless: bool = False,
    ) -> str:
        """Map admin paper_mode onto a real PPD PageSize name by physical size."""
        if not choices:
            return "4x6.Borderless" if (self.paper_mode == "4x6" and prefer_borderless) else (
                "4X6" if self.paper_mode == "4x6" else "Letter"
            )

        if self.paper_mode == "letter":
            lower = {c: c.lower() for c in choices}
            for key in ("letter", "na_letter", "usletter"):
                for name, low in lower.items():
                    if key == low or (
                        key in low and not self._is_borderless_page_size(name)
                    ):
                        return name
            # Dimension fallback: ~8.5x11
            scored_letter: list[tuple[float, str]] = []
            for name in choices:
                if self._is_borderless_page_size(name):
                    continue
                dims = self._parse_page_size_inches(name)
                if not dims:
                    continue
                err = abs(dims[0] - 8.5) + abs(dims[1] - 11.0)
                if err < 0.35:
                    scored_letter.append((err, name))
            if scored_letter:
                scored_letter.sort()
                return scored_letter[0][1]
            return choices[0]

        # 4x6 / 10x15cm — score by real inches, not digit substrings
        target = (4.0, 6.0)
        scored: list[tuple[float, int, str]] = []
        for name in choices:
            low = name.lower()
            dims = self._parse_page_size_inches(name)
            bonus = 0
            if low in ("4x6", "4x6.borderless", "na_index-4x6_4x6in.borderless"):
                bonus += 20
            if self._is_borderless_page_size(name):
                bonus += 40 if prefer_borderless else -30
            if "letter" in low or "a4" in low:
                bonus -= 100
            if dims is None:
                # Named 4x6 variants without parseable custom size
                if "4x6" in low or "4inx6in" in low or '4"x6"' in low:
                    err = 0.0
                elif "10x15" in low or "15x10" in low:
                    err = 0.05
                else:
                    continue
            else:
                err = abs(dims[0] - target[0]) + abs(dims[1] - target[1])
                # Reject obvious non-4x6 (e.g. 5x7 = w360h504)
                if err > 0.35:
                    continue
            scored.append((err, -bonus, name))

        if scored:
            scored.sort()
            return scored[0][2]

        # Nothing within 0.35" of 4x6 — do NOT fall through to 5x7 (w360h504).
        by_lower = {c.lower(): c for c in choices}
        for key in (
            "4x6.borderless",
            "na_index-4x6_4x6in.borderless",
            "4x6",
            "w288h432",
            "w101.6h152.4mm",
            "w4h6",
        ):
            if key in by_lower:
                return by_lower[key]
        return "4X6"

    def _pick_cups_resolution(self, choices: list[str]) -> str | None:
        """
        Pick a Gutenprint/Canon Resolution keyword.

        These names look like DPI but the leading number is often a print MODE:
          605x600dpi = PHOTO HIGH   (what we want for party prints)
          600dpi     = HIGH
          601x600dpi = Automatic
          612x600dpi = T-SHIRT      (looks like draft garbage — never for photos)
        """
        if not choices:
            return None
        by_lower = {c.lower(): c for c in choices}

        if self.quality == "high":
            prefer = (
                "605x600dpi",  # PHOTO HIGH on MG5420 Gutenprint
                "604x600dpi",
                "603x600dpi",
                "602x600dpi",
                "600dpi",  # HIGH
                "601x600dpi",  # Automatic
            )
            for key in prefer:
                if key in by_lower:
                    return by_lower[key]
            # Any *05x600 / photo-ish token, but never T-shirt band (610–619)
            scored: list[tuple[int, str]] = []
            for name in choices:
                low = name.lower()
                if "612" in low or "tshirt" in low or "t-shirt" in low:
                    continue
                score = 0
                if "605" in low:
                    score += 100
                if re.fullmatch(r"600dpi", low):
                    score += 80
                if "600" in low and "612" not in low:
                    score += 20
                if score:
                    scored.append((score, name))
            if scored:
                scored.sort(key=lambda t: (-t[0], t[1]))
                return scored[0][1]
            return choices[0]

        if self.quality == "draft":
            for key in ("300dpi", "360dpi", "612x600dpi", "601x600dpi"):
                if key in by_lower:
                    return by_lower[key]
            return choices[0]

        # normal
        for key in ("600dpi", "601x600dpi", "605x600dpi"):
            if key in by_lower:
                return by_lower[key]
        return choices[len(choices) // 2]

    def _pick_cups_quality(self, choices: list[str], option_name: str) -> str | None:
        """Pick a quality choice that actually exists on the PPD (no fake fallbacks)."""
        if not choices:
            return None
        lower = {c: c.lower() for c in choices}

        # Canon IJ CNQuality: 1=High … 4=Fast
        if option_name == "CNQuality":
            want = {"high": "1", "normal": "2", "draft": "4"}[self.quality]
            for name in choices:
                if name == want:
                    return name
            return choices[0] if self.quality == "high" else choices[-1]

        # Gutenprint: StpQuality=None (Manual) lets Resolution=605 PHOTO HIGH win.
        # StpQuality=Standard overrides and keeps the grainy look.
        if option_name == "StpQuality" and self.quality == "high":
            for exact in ("None", "Manual", "Photo", "SuperPhoto", "UltraPhoto", "Best", "High"):
                for name, low in lower.items():
                    if low == exact.lower():
                        return name

        prefer = {
            "draft": ("economy", "draft", "fast", "low", "average"),
            "normal": ("standard", "normal", "good", "medium"),
            "high": (
                "none",  # Manual — required so PHOTO HIGH resolution applies
                "manual",
                "ultraphoto",
                "superphoto",
                "photo",
                "best",
                "high",
                "highest",
            ),
        }[self.quality]
        for token in prefer:
            for name, low in lower.items():
                if token == low:
                    return name
        for token in prefer:
            for name, low in lower.items():
                if token in low:
                    return name
        if self.quality == "draft":
            return choices[0]
        if self.quality == "high":
            return choices[-1]
        return choices[len(choices) // 2]

    def _pick_media_type(self, choices: list[str]) -> str | None:
        # Queue default is plain — coarse dither on glossy 4x6.
        if self.paper_mode == "letter":
            if not choices:
                return "stationery"
            for cand in choices:
                low = cand.lower()
                if "stationery" in low or "plain" in low:
                    return cand
            return choices[0]

        # IPP Everywhere glossy names first, then Gutenprint / Canon IJ names
        prefer = (
            "photographic-glossy",
            "PhotoPlusGloss2",
            "PhotoPlusGLoss2",
            "PhotopaperPlus",
            "glossygold",
            "PhotoProPlat",
            "proplatinum",
            "PhotoProSemiGloss",
            "semigloss",
            "photographic-semi-gloss",
            "GlossyPaper",
            "glossypaper",
            "photographic",
            "PhotopaperOther",
            "otherphoto",
            "PhotopaperMatte",
            "matte",
        )
        if not choices:
            return "photographic-glossy"
        lower_map = {c.lower(): c for c in choices}
        for token in prefer:
            if token.lower() in lower_map:
                return lower_map[token.lower()]
        for cand in choices:
            low = cand.lower()
            if "gloss" in low or "photo" in low:
                return cand
        return choices[0]

    def _pick_bool_choice(self, choices: list[str], want_true: bool) -> str | None:
        if not choices:
            return None
        trues = ("true", "yes", "on", "1", "borderless", "fullbleed", "full")
        falses = ("false", "no", "off", "0", "none")
        want = trues if want_true else falses
        for cand in choices:
            if cand.lower() in want:
                return cand
        for cand in choices:
            if any(t in cand.lower() for t in want):
                return cand
        return None

    def _build_ipp_everywhere_options(self, ppd, base: dict[str, str]) -> dict[str, str]:  # noqa: ANN001
        """Clean IPP Everywhere / AirPrint options (e.g. MG5420_IPP)."""
        options = dict(base)

        if ppd is None:
            # Raw / PPD-less AirPrint queue: only send standard PWG IPP attributes
            # that the MG5420 firmware accepts (avoid PPD PageSize or raw media-col).
            if self.paper_mode == "4x6":
                options["media"] = "na_index-4x6_4x6in"
                options["media-type"] = "photographic-glossy"
                options["print-scaling"] = "fill"
            else:
                options["media"] = "na_letter_8.5x11in"
                options["media-type"] = "stationery"
                options["print-scaling"] = "fit"
            options["print-quality"] = {"draft": "3", "normal": "4", "high": "5"}[self.quality]
            options["print-color-mode"] = "color" if self.color else "monochrome"
            options.pop("fit-to-page", None)
            if getattr(self, "_cups_page_landscape", self.landscape):
                options["orientation-requested"] = "4"
            else:
                options["orientation-requested"] = "3"
            return options

        page_choices = self._cups_option_choices(ppd, "PageSize")
        page_size = self._pick_cups_page_size(
            page_choices,
            prefer_borderless=(self.paper_mode == "4x6"),
        )

        if self.paper_mode == "4x6":
            if self._is_borderless_page_size(page_size):
                # Do NOT also set `media=` — CUPS can let `media` override `.Borderless` PageSize.
                options["PageSize"] = page_size
            else:
                options["PageSize"] = page_size
            options["media-type"] = "photographic-glossy"
            options["print-scaling"] = "fill"
        else:
            options["PageSize"] = page_size
            options["media-type"] = "stationery"
            options["print-scaling"] = "fit"

        media_type_choices = self._cups_option_choices(ppd, "MediaType")
        if media_type_choices:
            media_type = self._pick_media_type(media_type_choices)
            if media_type:
                options["MediaType"] = media_type

        options["print-quality"] = {"draft": "3", "normal": "4", "high": "5"}[self.quality]
        if self._cups_option_choices(ppd, "cupsPrintQuality"):
            options["cupsPrintQuality"] = {
                "draft": "Draft",
                "normal": "Normal",
                "high": "High",
            }[self.quality]

        color_choices = self._cups_option_choices(ppd, "ColorModel")
        if self.color:
            options["print-color-mode"] = "color"
            if color_choices:
                for cand in ("RGB", "Color", "CMYK"):
                    if cand in color_choices:
                        options["ColorModel"] = cand
                        break
        else:
            options["print-color-mode"] = "monochrome"
            if color_choices:
                for cand in ("Gray", "Grayscale", "Black"):
                    if cand in color_choices:
                        options["ColorModel"] = cand
                        break

        options.pop("fit-to-page", None)
        if getattr(self, "_cups_page_landscape", self.landscape):
            options["landscape"] = "true"
            options["orientation-requested"] = "4"
        else:
            options.pop("landscape", None)
            options["orientation-requested"] = "3"

        return options

    def _build_cups_options(self, conn, printer_name: str) -> dict[str, str]:  # noqa: ANN001
        """
        Build per-job CUPS options from Admin settings.

        Auto-detects IPP Everywhere queues (e.g. MG5420_IPP) vs Gutenprint/Canon IJ
        so we never send ignored Gutenprint flags to a driverless IPP queue.
        """
        options: dict[str, str] = {str(k): str(v) for k, v in self.media.items()}
        ppd, ppd_path, _err = self._load_cups_ppd(conn, printer_name)
        try:
            if self._is_ipp_everywhere_ppd(ppd):
                options = self._build_ipp_everywhere_options(ppd, options)
                try:
                    dbg = self.queue_dir / "last_cups_options.txt"
                    dbg.write_text(
                        "\n".join(f"{k}={v}" for k, v in sorted(options.items())) + "\n",
                        encoding="utf-8",
                    )
                except Exception:  # noqa: BLE001
                    pass
                return options

            page_choices = self._cups_option_choices(ppd, "PageSize")
            page_size = self._pick_cups_page_size(page_choices)
            options["PageSize"] = page_size
            options["media"] = page_size

            # Quality: ONLY set options the PPD actually exposes.
            # Pi queue is Gutenprint (w288h432) — fake CNQuality=1 was set and
            # skipped StpQuality, leaving Standard/grainy photo dither.
            q_set = False
            for candidate in ("StpQuality", "CNQuality", "Quality"):
                q_choices = self._cups_option_choices(ppd, candidate)
                if not q_choices:
                    continue
                picked_q = self._pick_cups_quality(q_choices, candidate)
                if picked_q:
                    options[candidate] = picked_q
                    q_set = True
                    break
            options["print-quality"] = {"draft": "3", "normal": "4", "high": "5"}[self.quality]
            options["cupsPrintQuality"] = {
                "draft": "Draft",
                "normal": "Normal",
                "high": "High",
            }[self.quality]

            # Match the working manual lp line on the Pi:
            #   MediaType=PhotoPlusGloss2 StpDither=EvenTone StpQuality=None
            #   Resolution=605x600dpi StpImageType=Photo StpShrinkOutput=Expand
            img_choices = self._cups_option_choices(ppd, "StpImageType")
            if img_choices:
                for token in ("photo", "continuous", "image"):
                    hit = next((c for c in img_choices if token in c.lower()), None)
                    if hit:
                        options["StpImageType"] = hit
                        break

            dither_choices = self._cups_option_choices(ppd, "StpDither")
            if dither_choices and self.quality == "high":
                for token in ("eventone", "even tone", "adaptive", "ordered"):
                    hit = next((c for c in dither_choices if token in c.lower().replace("_", "")), None)
                    if hit:
                        options["StpDither"] = hit
                        break
                else:
                    # Exact EvenTone common on Canon Gutenprint
                    hit = next((c for c in dither_choices if c.lower() == "eventone"), None)
                    if hit:
                        options["StpDither"] = hit

            for shrink_key in ("StpShrinkOutput", "StpiShrinkOutput"):
                shrink_choices = self._cups_option_choices(ppd, shrink_key)
                if not shrink_choices:
                    continue
                expand = next((c for c in shrink_choices if "expand" in c.lower()), None)
                if expand:
                    options[shrink_key] = expand
                    break

            res_choices = self._cups_option_choices(ppd, "Resolution")
            picked_res = self._pick_cups_resolution(res_choices)
            if picked_res:
                options["Resolution"] = picked_res

            color_choices = self._cups_option_choices(ppd, "ColorModel")
            if self.color:
                options["print-color-mode"] = "color"
                for cand in ("RGB", "Color", "CMYK", "RGB16"):
                    if not color_choices or cand in color_choices:
                        options["ColorModel"] = cand
                        break
                if self._cups_option_choices(ppd, "CNGrayscale"):
                    options["CNGrayscale"] = "False"
            else:
                options["print-color-mode"] = "monochrome"
                for cand in ("Gray", "Grayscale", "Black"):
                    if not color_choices or cand in color_choices:
                        options["ColorModel"] = cand
                        break
                gray_choices = self._cups_option_choices(ppd, "CNGrayscale")
                if gray_choices:
                    for cand in gray_choices:
                        if cand.lower() in ("true", "yes", "on"):
                            options["CNGrayscale"] = cand
                            break

            media_type = self._pick_media_type(self._cups_option_choices(ppd, "MediaType"))
            if media_type:
                options["MediaType"] = media_type
            if self.paper_mode == "4x6":
                options["media-type"] = "photographic-glossy"
            else:
                options["media-type"] = "stationery"

            # Borderless: PIXMA/Gutenprint uses StpFullBleed (StpBorderless is often absent)
            if self.paper_mode == "4x6":
                for key in ("StpFullBleed", "StpBorderless"):
                    choices = self._cups_option_choices(ppd, key)
                    picked = self._pick_bool_choice(choices, True)
                    if picked:
                        options[key] = picked
                        break
                ext_choices = self._cups_option_choices(ppd, "CNExtension")
                if ext_choices:
                    preferred = None
                    for token in ("3", "2", "1", "full", "max"):
                        preferred = next(
                            (
                                c
                                for c in ext_choices
                                if token == c.lower() or token in c.lower()
                            ),
                            None,
                        )
                        if preferred:
                            break
                    if preferred:
                        options["CNExtension"] = preferred

            # Exact page raster at ppi — don't fit again (that created the huge border).
            options.pop("fit-to-page", None)
            options["print-scaling"] = "none"
            options["ppi"] = str(self.print_dpi)
            if getattr(self, "_cups_page_landscape", self.landscape):
                options["landscape"] = "true"
                options["orientation-requested"] = "4"
            else:
                options.pop("landscape", None)
                options["orientation-requested"] = "3"

            # Debug breadcrumb on the Pi: what the job actually requested
            try:
                dbg = self.queue_dir / "last_cups_options.txt"
                dbg.write_text(
                    "\n".join(f"{k}={v}" for k, v in sorted(options.items())) + "\n",
                    encoding="utf-8",
                )
            except Exception:  # noqa: BLE001
                pass

            return options
        finally:
            if ppd_path:
                try:
                    Path(ppd_path).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

    def _send_windows(self, image_path: Path) -> None:
        """Spool via Windows GDI with explicit DEVMODE (paper / color / quality)."""
        try:
            import win32con  # type: ignore
            import win32gui  # type: ignore
            import win32print  # type: ignore
            import win32ui  # type: ignore
            from PIL import Image, ImageWin
        except ImportError as exc:
            raise RuntimeError(
                "Windows printing needs pywin32. Run: pip install pywin32"
            ) from exc

        printers = {
            p[2]
            for p in win32print.EnumPrinters(
                win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            )
        }
        printer = self.windows_name or win32print.GetDefaultPrinter()
        if printer not in printers:
            available = ", ".join(sorted(printers)) or "(none)"
            raise RuntimeError(f"Printer '{printer}' not found. Available: {available}")

        devmode = self._build_windows_devmode(printer, win32print, win32con)
        img = Image.open(image_path).convert("RGB")

        raw_dc = win32gui.CreateDC("WINSPOOL", printer, None, devmode)
        hdc = win32ui.CreateDCFromHandle(raw_dc)
        try:
            printable_w = hdc.GetDeviceCaps(8)  # HORZRES
            printable_h = hdc.GetDeviceCaps(10)  # VERTRES

            img_w, img_h = img.size
            scale = min(printable_w / img_w, printable_h / img_h)
            draw_w = max(1, int(img_w * scale))
            draw_h = max(1, int(img_h * scale))
            x0 = (printable_w - draw_w) // 2
            y0 = (printable_h - draw_h) // 2

            dib = ImageWin.Dib(img)
            hdc.StartDoc(image_path.name)
            hdc.StartPage()
            dib.draw(hdc.GetHandleOutput(), (x0, y0, x0 + draw_w, y0 + draw_h))
            hdc.EndPage()
            hdc.EndDoc()
        finally:
            hdc.DeleteDC()

    def _build_windows_devmode(self, printer: str, win32print, win32con):  # noqa: ANN001
        hprinter = win32print.OpenPrinter(printer)
        try:
            props = win32print.GetPrinter(hprinter, 2)
            devmode = props["pDevMode"]
            if devmode is None:
                raise RuntimeError(f"No DEVMODE for printer '{printer}'")

            form_name = (
                self.windows_form_4x6 if self.paper_mode == "4x6" else self.windows_form_letter
            )

            # Prefer named form when the driver exposes it (Canon has '4"x6" 10x15cm')
            form_ok = False
            try:
                forms = {f["Name"]: f for f in win32print.EnumForms(hprinter)}
                if form_name in forms:
                    # Form Size is in micrometers
                    size = forms[form_name]["Size"]
                    # DEVMODE paper size in tenths of a millimeter
                    width_01mm = max(1, int(round(size["cx"] / 100.0)))
                    length_01mm = max(1, int(round(size["cy"] / 100.0)))
                    devmode.FormName = form_name
                    devmode.PaperSize = win32con.DMPAPER_USER
                    devmode.PaperWidth = width_01mm
                    devmode.PaperLength = length_01mm
                    form_ok = True
            except Exception:  # noqa: BLE001
                form_ok = False

            if not form_ok:
                if self.paper_mode == "4x6":
                    # 4" x 6" in 0.1 mm
                    devmode.PaperSize = win32con.DMPAPER_USER
                    devmode.PaperWidth = 1016
                    devmode.PaperLength = 1524
                else:
                    devmode.PaperSize = win32con.DMPAPER_LETTER

            quality_map = {
                "draft": win32con.DMRES_DRAFT,
                "normal": win32con.DMRES_MEDIUM,
                "high": win32con.DMRES_HIGH,
            }
            devmode.PrintQuality = quality_map.get(self.quality, win32con.DMRES_HIGH)
            devmode.Color = win32con.DMCOLOR_COLOR if self.color else win32con.DMCOLOR_MONOCHROME
            devmode.Orientation = (
                win32con.DMORIENT_LANDSCAPE if self.landscape else win32con.DMORIENT_PORTRAIT
            )

            fields = (
                win32con.DM_PAPERSIZE
                | win32con.DM_PAPERWIDTH
                | win32con.DM_PAPERLENGTH
                | win32con.DM_PRINTQUALITY
                | win32con.DM_COLOR
                | win32con.DM_ORIENTATION
            )
            if form_ok:
                fields |= win32con.DM_FORMNAME
            devmode.Fields |= fields

            # Ask the driver to reconcile our requested DEVMODE
            try:
                win32print.DocumentProperties(
                    0,
                    hprinter,
                    printer,
                    devmode,
                    devmode,
                    win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER,
                )
            except Exception:  # noqa: BLE001
                # Some drivers reject DocumentProperties merge; CreateDC may still honor Fields
                pass

            return devmode
        finally:
            win32print.ClosePrinter(hprinter)
