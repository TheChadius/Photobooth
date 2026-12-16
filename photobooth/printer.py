"""Background print queue with CUPS (Linux/Pi) and Windows GDI settings."""

from __future__ import annotations

import queue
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
        options = self._build_cups_options(conn, self.cups_name)
        conn.printFile(self.cups_name, str(image_path), "PhotoBooth", options)

    def _cups_ppd_choices(self, conn, printer_name: str, option: str) -> list[str]:  # noqa: ANN001
        """Return allowed values for a PPD option (empty if unknown)."""
        ppd_path = None
        try:
            import cups  # type: ignore

            ppd_path = conn.getPPD(printer_name)
            ppd = cups.PPD(ppd_path)
            opt = ppd.findOption(option)
            if opt is None:
                return []
            return [c["choice"] for c in opt["choices"]]
        except Exception:  # noqa: BLE001
            return []
        finally:
            if ppd_path:
                try:
                    Path(ppd_path).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

    def _pick_cups_page_size(self, choices: list[str]) -> str:
        """Map admin paper_mode onto a real PPD PageSize name."""
        if not choices:
            return "w101.6h152.4mm" if self.paper_mode == "4x6" else "Letter"

        lower = {c: c.lower() for c in choices}

        if self.paper_mode == "letter":
            for key in ("letter", "na_letter", "usletter", "a4"):  # letter first
                for name, low in lower.items():
                    if key in low and "small" not in low:
                        return name
            return choices[0]

        # Prefer true 4x6 / 10x15cm photo sizes (Gutenprint naming varies a lot)
        scored: list[tuple[int, str]] = []
        for name, low in lower.items():
            score = 0
            if any(tok in low for tok in ("4x6", "4x6", "w4h6", "4inx6in", "4\"x6\"")):
                score += 50
            if "101.6" in low and "152.4" in low:
                score += 45
            if "102" in low and "152" in low:
                score += 35
            if "10x15" in low or "15x10" in low:
                score += 30
            if "photo" in low and ("4" in low or "6" in low or "l" == low[-1:]):
                score += 15
            if "borderless" in low or "fullbleed" in low:
                score += 8
            if "letter" in low or "a4" in low:
                score -= 40
            if score > 0:
                scored.append((score, name))
        if scored:
            scored.sort(key=lambda t: (-t[0], t[1]))
            return scored[0][1]

        # Last resort: any custom size mentioning 4 and 6
        for name, low in lower.items():
            if "4" in low and "6" in low and "letter" not in low:
                return name
        return choices[0]

    def _pick_cups_quality(self, choices: list[str]) -> str | None:
        if not choices:
            return None
        lower = {c: c.lower() for c in choices}
        prefer = {
            "draft": ("economy", "draft", "fast", "low", "3"),
            "normal": ("standard", "normal", "medium", "default", "4"),
            "high": ("photo", "best", "high", "super", "highest", "5", "6"),
        }[self.quality]
        for token in prefer:
            for name, low in lower.items():
                if token == low or token in low:
                    return name
        # Fallback: extremes of the list for draft/high
        if self.quality == "draft":
            return choices[0]
        if self.quality == "high":
            return choices[-1]
        return choices[len(choices) // 2]

    def _build_cups_options(self, conn, printer_name: str) -> dict[str, str]:  # noqa: ANN001
        """
        Build per-job CUPS options from Admin settings.

        Important: PPD choice names must match exactly or CUPS silently falls back
        to the queue defaults (often Letter + Draft on a fresh Gutenprint install).
        """
        options: dict[str, str] = {str(k): str(v) for k, v in self.media.items()}

        page_choices = self._cups_ppd_choices(conn, printer_name, "PageSize")
        page_size = self._pick_cups_page_size(page_choices)
        options["PageSize"] = page_size
        options["media"] = page_size  # IPP alias some filters honor

        # Quality: try Gutenprint StpQuality, then generic Quality, plus IPP print-quality
        q_choices = self._cups_ppd_choices(conn, printer_name, "StpQuality")
        q_name = "StpQuality"
        if not q_choices:
            q_choices = self._cups_ppd_choices(conn, printer_name, "Quality")
            q_name = "Quality"
        picked_q = self._pick_cups_quality(q_choices)
        if picked_q:
            options[q_name] = picked_q
        options["print-quality"] = {"draft": "3", "normal": "4", "high": "5"}[self.quality]

        # Color
        color_choices = self._cups_ppd_choices(conn, printer_name, "ColorModel")
        if self.color:
            options["print-color-mode"] = "color"
            for cand in ("RGB", "Color", "CMYK", "RGB16"):
                if not color_choices or cand in color_choices:
                    options["ColorModel"] = cand
                    break
        else:
            options["print-color-mode"] = "monochrome"
            for cand in ("Gray", "Grayscale", "Black"):
                if not color_choices or cand in color_choices:
                    options["ColorModel"] = cand
                    break

        # Photo media when printing 4x6 (if the PPD exposes it)
        media_type_choices = self._cups_ppd_choices(conn, printer_name, "MediaType")
        if self.paper_mode == "4x6" and media_type_choices:
            for cand in media_type_choices:
                low = cand.lower()
                if "gloss" in low or "photo" in low:
                    options["MediaType"] = cand
                    break
        elif self.paper_mode == "letter" and media_type_choices:
            for cand in media_type_choices:
                if "plain" in cand.lower():
                    options["MediaType"] = cand
                    break

        # Borderless when available (party cards look better)
        border_choices = self._cups_ppd_choices(conn, printer_name, "StpBorderless")
        if border_choices and self.paper_mode == "4x6":
            for cand in border_choices:
                if cand.lower() in ("true", "yes", "on", "borderless"):
                    options["StpBorderless"] = cand
                    break

        options["fit-to-page"] = "true"
        if self.landscape:
            options["landscape"] = "true"
            options["orientation-requested"] = "4"  # landscape
        else:
            options.pop("landscape", None)
            options["orientation-requested"] = "3"  # portrait

        return options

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
