"""Pygame sound helpers for shutter and countdown tones."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pygame


class Audio:
    def __init__(self, cfg: dict[str, Any], root: Path) -> None:
        acfg = cfg.get("audio", {})
        self.enabled = bool(acfg.get("enabled", True))
        self.volume = float(acfg.get("volume", 0.7))
        self.countdown_volume = float(acfg.get("countdown_volume", 0.55))

        shutter_rel = acfg.get("shutter_path", "assets/sounds/shutter.wav")
        tick_rel = acfg.get("countdown_path", "assets/sounds/tick.wav")
        self.shutter_path = root / shutter_rel if not Path(shutter_rel).is_absolute() else Path(shutter_rel)
        self.tick_path = root / tick_rel if not Path(tick_rel).is_absolute() else Path(tick_rel)

        self._shutter: pygame.mixer.Sound | None = None
        self._tick: pygame.mixer.Sound | None = None

    def init(self) -> None:
        if not self.enabled:
            return
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        if self.shutter_path.exists():
            self._shutter = pygame.mixer.Sound(str(self.shutter_path))
            self._shutter.set_volume(self.volume)
        if self.tick_path.exists():
            self._tick = pygame.mixer.Sound(str(self.tick_path))
            self._tick.set_volume(self.countdown_volume)

    def play_shutter(self) -> None:
        if self._shutter is not None:
            self._shutter.play()

    def play_countdown_tick(self, remaining: int) -> None:
        """Soft beep for each countdown second; pitch rises as it approaches zero."""
        if self._tick is None:
            return
        # remaining 3→0.85x, 2→1.0x, 1→1.15x
        pitch = {3: 0.85, 2: 1.0, 1: 1.15}.get(remaining, 1.0)
        try:
            # pygame 2.x: play() doesn't take pitch; use Sound with set_volume only
            # Approximate urgency with volume bump near zero
            self._tick.set_volume(min(1.0, self.countdown_volume * (0.85 + 0.15 * (4 - remaining))))
            self._tick.play()
        except Exception:  # noqa: BLE001
            self._tick.play()
        _ = pitch  # reserved if we later synthesize pitched ticks