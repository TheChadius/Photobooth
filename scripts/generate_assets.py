#!/usr/bin/env python3
"""Generate placeholder NYE frames and a simple shutter click WAV."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FRAMES = ROOT / "assets" / "frames"
SOUNDS = ROOT / "assets" / "sounds"


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for name in ("segoeui.ttf", "SegoeUI.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_frame(name: str, title: str, accent: tuple[int, int, int], style: str) -> None:
    w, h = 1800, 1200
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    border = 70

    if style == "classic":
        draw.rectangle([0, 0, w, h], outline=accent + (255,), width=border)
        draw.rectangle([border // 2, border // 2, w - border // 2, h - border // 2], outline=(255, 255, 255, 180), width=4)
        band = Image.new("RGBA", (w, 140), (11, 16, 32, 210))
        img.alpha_composite(band, (0, h - 140))
        draw = ImageDraw.Draw(img)
        draw.text((w // 2, h - 70), title, fill=accent + (255,), font=_font(64), anchor="mm")
    elif style == "corners":
        length = 220
        thick = 28
        for x0, y0, x1, y1 in (
            (40, 40, 40 + length, 40 + thick),
            (40, 40, 40 + thick, 40 + length),
            (w - 40 - length, 40, w - 40, 40 + thick),
            (w - 40 - thick, 40, w - 40, 40 + length),
            (40, h - 40 - thick, 40 + length, h - 40),
            (40, h - 40 - length, 40 + thick, h - 40),
            (w - 40 - length, h - 40 - thick, w - 40, h - 40),
            (w - 40 - thick, h - 40 - length, w - 40, h - 40),
        ):
            draw.rectangle([x0, y0, x1, y1], fill=accent + (240,))
        draw.text((w // 2, 70), title, fill=accent + (255,), font=_font(56), anchor="mm")
    else:  # confetti bar
        draw.rectangle([0, 0, w, 90], fill=(11, 16, 32, 220))
        draw.rectangle([0, h - 110, w, h], fill=(11, 16, 32, 220))
        draw.text((w // 2, 45), title, fill=accent + (255,), font=_font(48), anchor="mm")
        draw.text((w // 2, h - 55), "2027", fill=(245, 240, 230, 255), font=_font(44), anchor="mm")
        for i in range(40):
            x = 60 + (i * 43) % (w - 120)
            y = 100 + (i * 37) % 80
            r = 6 + (i % 5)
            color = [(212, 175, 55), (245, 240, 230), (120, 160, 220), (200, 90, 90)][i % 4]
            draw.ellipse([x, y, x + r, y + r], fill=color + (200,))

    FRAMES.mkdir(parents=True, exist_ok=True)
    img.save(FRAMES / f"{name}.png")


def _write_tone(path: Path, *, duration: float, frequency: float, amplitude: float, decay: float) -> None:
    rate = 44100
    n = int(rate * duration)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            t = i / rate
            env = math.exp(-t * decay)
            sample = env * (
                amplitude * math.sin(2 * math.pi * frequency * t)
                + 0.18 * amplitude * math.sin(2 * math.pi * frequency * 2.0 * t)
            )
            frames += struct.pack("<h", int(max(-1, min(1, sample)) * 32767))
        wf.writeframes(frames)


def make_shutter_wav() -> None:
    SOUNDS.mkdir(parents=True, exist_ok=True)
    _write_tone(SOUNDS / "shutter.wav", duration=0.12, frequency=1200.0, amplitude=0.45, decay=35)


def make_tick_wav() -> None:
    SOUNDS.mkdir(parents=True, exist_ok=True)
    # Soft mid beep for countdown seconds
    _write_tone(SOUNDS / "tick.wav", duration=0.09, frequency=880.0, amplitude=0.35, decay=28)


def main() -> None:
    # Only regenerate procedural placeholder frames if none of the designed ones exist
    designed = list(FRAMES.glob("*.png")) if FRAMES.exists() else []
    if not designed:
        FRAMES.mkdir(parents=True, exist_ok=True)
        make_frame("gold_border", "New Year's Eve", (212, 175, 55), "classic")
        make_frame("corners_2027", "2027", (212, 175, 55), "corners")
        make_frame("banner", "Happy New Year", (212, 175, 55), "banner")

    make_shutter_wav()
    make_tick_wav()
    print(f"Frames dir: {FRAMES}")
    print(f"Wrote shutter to {SOUNDS / 'shutter.wav'}")
    print(f"Wrote tick to {SOUNDS / 'tick.wav'}")


if __name__ == "__main__":
    main()