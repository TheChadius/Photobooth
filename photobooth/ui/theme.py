"""Colors, fonts, and layout constants."""

from __future__ import annotations

from dataclasses import dataclass

import pygame


def _hex(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


@dataclass
class Theme:
    background: tuple[int, int, int]
    panel: tuple[int, int, int]
    accent: tuple[int, int, int]
    accent_dim: tuple[int, int, int]
    text: tuple[int, int, int]
    text_muted: tuple[int, int, int]
    danger: tuple[int, int, int]
    button_min: tuple[int, int]
    countdown_box: tuple[int, int]
    font_lg: pygame.font.Font
    font_md: pygame.font.Font
    font_md_bold: pygame.font.Font
    font_sm: pygame.font.Font
    font_xs: pygame.font.Font
    font_xl: pygame.font.Font


def build_theme(ui_cfg: dict) -> Theme:
    return Theme(
        background=_hex(ui_cfg.get("background", "#0B1020")),
        panel=_hex(ui_cfg.get("panel", "#141C2E")),
        accent=_hex(ui_cfg.get("accent", "#D4AF37")),
        accent_dim=_hex(ui_cfg.get("accent_dim", "#8A7330")),
        text=_hex(ui_cfg.get("text", "#F5F0E6")),
        text_muted=_hex(ui_cfg.get("text_muted", "#A8A294")),
        danger=_hex(ui_cfg.get("danger", "#C45C5C")),
        button_min=tuple(ui_cfg.get("button_min_size", [220, 88])),  # type: ignore[arg-type]
        countdown_box=tuple(ui_cfg.get("countdown_box", [160, 160])),  # type: ignore[arg-type]
        font_xs=pygame.font.SysFont("segoeui", 16),
        font_sm=pygame.font.SysFont("segoeui", 22),
        font_md=pygame.font.SysFont("segoeui", 32),
        font_md_bold=pygame.font.SysFont("segoeui", 32, bold=True),
        font_lg=pygame.font.SysFont("segoeui", 44, bold=True),
        font_xl=pygame.font.SysFont("segoeui", 96, bold=True),
    )