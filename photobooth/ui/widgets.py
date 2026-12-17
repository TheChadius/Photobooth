"""Reusable touch-friendly UI widgets."""

from __future__ import annotations

from dataclasses import dataclass

import pygame

from photobooth.ui.theme import Theme


@dataclass
class Button:
    rect: pygame.Rect
    label: str
    kind: str = "primary"  # primary | secondary | danger
    enabled: bool = True
    visible: bool = True
    # lg keeps guest CTAs big; md/sm/auto for denser admin controls
    font: str = "lg"  # lg | md | sm | auto

    def hit(self, pos: tuple[int, int]) -> bool:
        return self.visible and self.enabled and self.rect.collidepoint(pos)

    def draw(self, surface: pygame.Surface, theme: Theme, pressed: bool = False) -> None:
        if not self.visible:
            return

        if not self.enabled:
            fill = tuple(max(0, c - 40) for c in theme.panel)
            border = theme.text_muted
            text_color = theme.text_muted
        elif self.kind == "danger":
            fill = theme.danger if not pressed else tuple(max(0, c - 30) for c in theme.danger)
            border = theme.text
            text_color = theme.text
        elif self.kind == "secondary":
            fill = theme.panel if not pressed else tuple(min(255, c + 20) for c in theme.panel)
            border = theme.accent_dim
            text_color = theme.text
        else:
            fill = theme.accent if not pressed else theme.accent_dim
            border = theme.text
            text_color = theme.background

        pygame.draw.rect(surface, fill, self.rect, border_radius=18)
        pygame.draw.rect(surface, border, self.rect, width=3, border_radius=18)

        pad = 16
        max_w = max(8, self.rect.width - pad * 2)
        text = _fit_button_text(self.label, theme, self.font, max_w, text_color)
        surface.blit(text, text.get_rect(center=self.rect.center))


def _fit_button_text(
    label: str,
    theme: Theme,
    mode: str,
    max_width: int,
    color: tuple[int, int, int],
) -> pygame.Surface:
    fixed = {
        "lg": theme.font_lg,
        "md": theme.font_md,
        "sm": theme.font_sm,
    }
    if mode in fixed:
        fonts = [fixed[mode], theme.font_sm]
    else:  # auto
        fonts = [theme.font_lg, theme.font_md, theme.font_sm]

    for font in fonts:
        if font.size(label)[0] <= max_width:
            return font.render(label, True, color)

    # Still too wide — ellipsize with the smallest font
    font = theme.font_sm
    text = label
    while text and font.size(text + "…")[0] > max_width:
        text = text[:-1]
    return font.render((text + "…") if text else "…", True, color)


def draw_panel(surface: pygame.Surface, rect: pygame.Rect, theme: Theme) -> None:
    pygame.draw.rect(surface, theme.panel, rect, border_radius=16)
    pygame.draw.rect(surface, theme.accent_dim, rect, width=2, border_radius=16)


_ALPHA_PANEL_CACHE: dict[tuple, pygame.Surface] = {}


def draw_panel_alpha(
    surface: pygame.Surface,
    rect: pygame.Rect,
    theme: Theme,
    *,
    alpha: int = 160,
    radius: int = 16,
) -> None:
    """Semi-opaque panel (cached surface so we don't allocate SRCALPHA every frame)."""
    key = (rect.width, rect.height, theme.panel, theme.accent_dim, alpha, radius)
    panel = _ALPHA_PANEL_CACHE.get(key)
    if panel is None:
        panel = pygame.Surface(rect.size, pygame.SRCALPHA)
        fill = (*theme.panel, alpha)
        border = (*theme.accent_dim, min(255, alpha + 40))
        pygame.draw.rect(panel, fill, panel.get_rect(), border_radius=radius)
        pygame.draw.rect(panel, border, panel.get_rect(), width=2, border_radius=radius)
        if pygame.display.get_surface() is not None:
            panel = panel.convert_alpha()
        if len(_ALPHA_PANEL_CACHE) >= 32:
            _ALPHA_PANEL_CACHE.clear()
        _ALPHA_PANEL_CACHE[key] = panel
    surface.blit(panel, rect.topleft)


def ellipsize(text: str, font: pygame.font.Font, max_width: int) -> str:
    if font.size(text)[0] <= max_width:
        return text
    while text and font.size(text + "…")[0] > max_width:
        text = text[:-1]
    return (text + "…") if text else "…"


def draw_label(
    surface: pygame.Surface,
    text: str,
    pos: tuple[int, int],
    theme: Theme,
    *,
    font: pygame.font.Font | None = None,
    color: tuple[int, int, int] | None = None,
    center: bool = False,
    midtop: bool = False,
    max_width: int | None = None,
) -> pygame.Rect:
    f = font or theme.font_md
    raw = ellipsize(text, f, max_width) if max_width is not None else text
    img = f.render(raw, True, color or theme.text)
    rect = img.get_rect()
    if midtop:
        rect.midtop = pos
    elif center:
        rect.center = pos
    else:
        rect.topleft = pos
    surface.blit(img, rect)
    return rect
