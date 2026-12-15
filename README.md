# NYE Photo Booth

Touch-friendly photo booth for a Raspberry Pi 4 (develops fine on Windows while you wait for the camera and monitor).

## Flow

1. **Preview** — live camera with the selected filter + frame overlay  
2. **Setup** — flip through filter and frame carousels, then **Select**  
3. **Take Photo** — buttons grey out, 3-second countdown in the corner, flash + shutter click  
4. Photo is saved and pushed to a **background print queue** (Canon PIXMA / CUPS on the Pi)

Mouse clicks work for testing on non-touch screens. Keyboard: `Space` = take photo, `S` = setup, `Esc` / `Q` = back or quit.

## Quick start (Windows)

```powershell
cd "c:\Users\cesca\Code Projects\Photo booth"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts\generate_assets.py
python main.py --dry-run-print
```

Omit `--dry-run-print` when you want jobs to hit your MG5420. Set the Windows printer name in `config.yaml` under `printer.windows_name` (or leave blank to use the system default). Optional: `pip install pywin32` for a cleaner Windows spooler path.

## Raspberry Pi notes

```bash
sudo apt update
sudo apt install -y python3-venv python3-pygame python3-opencv cups printer-driver-gutenprint python3-cups
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# On Pi you may prefer system OpenCV/pygame; adjust as needed.
```

In `config.yaml`:

- `display.fullscreen: true`
- `printer.cups_name` — match the CUPS queue name (`Canon_MG5420`)
- `printer.dry_run: false`

Add the printer in CUPS (`http://localhost:631`), set 4×6 glossy borderless defaults, then test a still from `output/print_queue/`.

## Project layout

```
main.py                 entry point
config.yaml             display / camera / printer settings
photobooth/             app, camera, filters, frames, print queue, UI
assets/frames/          transparent PNG overlays
assets/sounds/          shutter click
output/                 saved photos + print_queue/
scripts/generate_assets.py
```

## Hardware checklist

| Item | Status |
|------|--------|
| Pi 4 | you have it |
| Acer A640 / webcam | ordered |
| 15.6" touch monitor | ordered |
| Canon MG5420 | test now |
| LUXCEO light wands | use at ~45°, USB powered |

Until the webcam arrives, the app falls back to an animated **mock camera** so you can exercise UI and printing.