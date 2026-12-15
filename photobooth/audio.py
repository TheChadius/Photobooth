"""Simple pygame sound helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pygame


class Audio:
    def __init__(self, cfg: dict[str, Any], root: Path) -> None:
        acfg = cfg.get("audio", {})
        self.enabled = bool(acfg.get("enabled", True))
        self.volume = float(acfg.get("volume", 0.7))
        sound_rel = acfg.get("shutter_path", "assets/sounds/shutter.wav")
        self.shutter_path = root / sound_rel if not Path(sound_rel).is_absolute() else Path(sound_rel)
        self._shutter: pygame.mixer.Sound | None = None

    def init(self) -> None:
        if not self.enabled:
            return
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        if self.shutter_path.exists():
            self._shutter = pygame.mixer.Sound(str(self.shutter_path))
            self._shutter.set_volume(self.volume)

    def play_shutter(self) -> None:
        if self._shutter is not None:
            self._shutter.play()