"""Arcade / front-panel shutter switch via gpiozero (Raspberry Pi)."""

from __future__ import annotations

import logging
import threading
from typing import Any

log = logging.getLogger(__name__)


class ShutterSwitch:
    """
    BCM GPIO shutter input (default 27 = physical pins 13–14 with GND).

    Safe on Windows / non-Pi: becomes a no-op if gpiozero or the pin is unavailable.
    Presses are latched and consumed on the main thread (pygame is not thread-safe).
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        gcfg = cfg.get("gpio", {})
        self.enabled = bool(gcfg.get("enabled", True))
        self.pin = int(gcfg.get("shutter_pin", 27))
        self.bounce_time = float(gcfg.get("bounce_time", 0.05))
        self._lock = threading.Lock()
        self._pressed = False
        self._button = None
        self.active = False

        if not self.enabled:
            return

        try:
            from gpiozero import Button as GpioButton  # type: ignore
        except ImportError:
            log.info("gpiozero not installed — shutter switch disabled")
            return

        try:
            self._button = GpioButton(
                self.pin,
                pull_up=True,
                bounce_time=self.bounce_time,
            )
            self._button.when_pressed = self._on_hardware_press
            self.active = True
            log.info("Shutter switch on BCM %s (pull-up, bounce=%.0fms)", self.pin, self.bounce_time * 1000)
        except Exception as exc:  # noqa: BLE001 - missing /dev/gpiomem, wrong host, etc.
            log.warning("Could not open shutter GPIO %s: %s", self.pin, exc)
            self._button = None
            self.active = False

    def _on_hardware_press(self) -> None:
        with self._lock:
            self._pressed = True

    def consume(self) -> bool:
        """Return True once per physical press (call from the main loop)."""
        with self._lock:
            if not self._pressed:
                return False
            self._pressed = False
            return True

    def close(self) -> None:
        if self._button is not None:
            try:
                self._button.close()
            except Exception:  # noqa: BLE001
                pass
            self._button = None
        self.active = False
