"""Main photo booth application loop and screen state machine."""

from __future__ import annotations

import enum
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pygame
from PIL import Image

from photobooth.audio import Audio
from photobooth.camera import Camera
from photobooth.config import resolve_path
from photobooth.filters import FILTER_LABELS, apply_filter, available_filters
from photobooth.frames import (
    FrameOverlay,
    composite_bgr,
    load_frames,
    none_frame,
    overlay_surface,
)
from photobooth.gallery import ThumbnailCache, list_saved_photos
from photobooth.printer import PrintQueue
from photobooth.shutter import ShutterSwitch
from photobooth.ui.theme import Theme, build_theme
from photobooth.ui.widgets import Button, draw_label, draw_panel, draw_panel_alpha


class Screen(enum.Enum):
    PREVIEW = "preview"
    SETUP = "setup"
    COUNTDOWN = "countdown"
    FLASH = "flash"
    REVIEW = "review"
    ADMIN = "admin"


GEAR_LONG_PRESS_S = 0.9
FLYOUT_WIDTH = 340
THUMB_W, THUMB_H = 280, 158


class PhotoBoothApp:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.root: Path = cfg["_root"]
        self.screen_mode = Screen.PREVIEW
        self.running = True

        self.camera = Camera(cfg)
        self.audio = Audio(cfg, self.root)
        self.printer = PrintQueue(cfg, self.root)
        self.shutter = ShutterSwitch(cfg)

        filter_names = available_filters(cfg.get("assets", {}).get("filters"))
        self.filters = filter_names
        self.filter_index = 0

        frames_dir = resolve_path(cfg, cfg.get("assets", {}).get("frames_dir", "assets/frames"))
        loaded = load_frames(frames_dir)
        self.frames: list[FrameOverlay] = [none_frame(), *loaded]
        self.frame_index = 0

        self._draft_filter = 0
        self._draft_frame = 0

        self.countdown_end = 0.0
        self.flash_until = 0.0
        self._countdown_last_beep: int | None = None
        self.status_msg = ""
        self.status_until = 0.0

        # Post-capture review (print only after confirm)
        self._review_path: Path | None = None
        self._review_bgr = None
        self._review_surf_cache: tuple[int, tuple[int, int], pygame.Surface, tuple[int, int]] | None = None
        self._dim_surface: pygame.Surface | None = None
        self._flash_surface: pygame.Surface | None = None
        self._admin_saved_count = 0
        self._admin_saved_at = 0.0
        cap = cfg.get("capture", {})
        self._print_copies = int(cap.get("default_copies", 1))
        self._max_copies = int(cap.get("max_copies", 5))
        self._idle_reset_seconds = float(cap.get("idle_reset_seconds", 25))
        self._last_activity = time.time()
        self._mirror_preview = bool(cfg.get("camera", {}).get("mirror_preview", True))

        self.surface: pygame.Surface | None = None
        self.theme: Theme | None = None
        self.clock = pygame.time.Clock()
        self._pressed: str | None = None
        self._buttons: dict[str, Button] = {}

        # Hamburger flyout / gallery
        self._menu_open = False
        self._menu_scroll = 0
        self._gallery_paths: list[Path] = []
        self._thumb_cache = ThumbnailCache((THUMB_W, THUMB_H))
        self._thumb_rects: list[tuple[Path, pygame.Rect]] = []
        self._hamburger_rect = pygame.Rect(0, 0, 56, 56)
        self._flyout_rect = pygame.Rect(0, 0, FLYOUT_WIDTH, 100)
        self._gear_rect = pygame.Rect(0, 0, 64, 64)
        self._gear_press_at: float | None = None
        self._context_path: Path | None = None
        self._context_rect = pygame.Rect(0, 0, 0, 0)
        self._reprint_rect = pygame.Rect(0, 0, 0, 0)

        out = resolve_path(cfg, cfg.get("capture", {}).get("output_dir", "output"))
        out.mkdir(parents=True, exist_ok=True)
        self.output_dir = out
        abandoned = resolve_path(
            cfg, cfg.get("capture", {}).get("abandoned_dir", "output/abandoned")
        )
        abandoned.mkdir(parents=True, exist_ok=True)
        self.abandoned_dir = abandoned

    @property
    def selected_filter(self) -> str:
        return self.filters[self.filter_index]

    @property
    def selected_frame(self) -> FrameOverlay:
        return self.frames[self.frame_index]

    def run(self) -> None:
        pygame.init()
        pygame.display.set_caption("NYE Photo Booth")
        self.audio.init()

        disp = self.cfg.get("display", {})
        w = int(disp.get("width", 1280))
        h = int(disp.get("height", 720))
        flags = pygame.FULLSCREEN if disp.get("fullscreen") else 0
        self.surface = pygame.display.set_mode((w, h), flags)
        self.theme = build_theme(self.cfg.get("ui", {}))
        self._layout_buttons(w, h)
        self._layout_chrome(w, h)

        self.camera.open()
        self.printer.start()
        if self.camera.is_mock:
            self._toast("Mock camera — UI works with mouse until webcam arrives")
        if self.shutter.active:
            self._toast(f"Shutter on GPIO {self.shutter.pin}")

        fps = int(disp.get("fps", 30))
        try:
            while self.running:
                self._handle_events()
                self._poll_shutter()
                self._update()
                self._draw()
                self.clock.tick(fps)
        finally:
            self.shutter.close()
            self.printer.stop()
            self.camera.release()
            pygame.quit()

    def _layout_buttons(self, w: int, h: int) -> None:
        assert self.theme is not None
        bw, bh = self.theme.button_min
        primary_w = max(bw, 280)
        margin = 28
        y = h - bh - margin

        self._buttons = {
            "setup": Button(pygame.Rect(margin, y, bw, bh), "Setup", kind="secondary"),
            "capture": Button(
                pygame.Rect(w - primary_w - margin, y, primary_w, bh),
                "Take Photo",
                kind="primary",
            ),
            "setup_back": Button(
                pygame.Rect(margin, y, bw, bh), "Back", kind="secondary", visible=False
            ),
            "setup_select": Button(
                pygame.Rect(w - primary_w - margin, y, primary_w, bh),
                "Select",
                kind="primary",
                visible=False,
            ),
            "filter_prev": Button(
                pygame.Rect(margin, h // 2 - 40, 100, 80), "<", kind="secondary", visible=False
            ),
            "filter_next": Button(
                pygame.Rect(w // 2 - 120, h // 2 - 40, 100, 80), ">", kind="secondary", visible=False
            ),
            "frame_prev": Button(
                pygame.Rect(w // 2 + 20, h // 2 - 40, 100, 80), "<", kind="secondary", visible=False
            ),
            "frame_next": Button(
                pygame.Rect(w - margin - 100, h // 2 - 40, 100, 80), ">", kind="secondary", visible=False
            ),
            "admin_back": Button(
                pygame.Rect(margin, y, bw, bh), "Back", kind="secondary", visible=False
            ),
            # Rects are assigned in _layout_admin each draw/mode enter
            "admin_reconnect": Button(
                pygame.Rect(0, 0, 1, 1), "Reconnect", kind="secondary", visible=False, font="md"
            ),
            "admin_cam_prev": Button(
                pygame.Rect(0, 0, 1, 1), "<", kind="secondary", visible=False, font="md"
            ),
            "admin_cam_next": Button(
                pygame.Rect(0, 0, 1, 1), ">", kind="secondary", visible=False, font="md"
            ),
            "admin_toggle_dry": Button(
                pygame.Rect(0, 0, 1, 1), "Dry: OFF", kind="secondary", visible=False, font="md"
            ),
            "admin_paper": Button(
                pygame.Rect(0, 0, 1, 1), "4x6", kind="secondary", visible=False, font="md"
            ),
            "admin_quality": Button(
                pygame.Rect(0, 0, 1, 1), "High", kind="secondary", visible=False, font="md"
            ),
            "admin_color": Button(
                pygame.Rect(0, 0, 1, 1), "Color", kind="secondary", visible=False, font="md"
            ),
            "admin_test_print": Button(
                pygame.Rect(0, 0, 1, 1), "Test Print", kind="primary", visible=False, font="md"
            ),
            # Review screen
            "review_retake": Button(
                pygame.Rect(margin, y, bw, bh), "Retake", kind="secondary", visible=False
            ),
            "review_print": Button(
                pygame.Rect(w - primary_w - margin, y, primary_w, bh),
                "Print",
                kind="primary",
                visible=False,
            ),
            "copies_minus": Button(
                pygame.Rect(0, 0, 1, 1), "−", kind="secondary", visible=False, font="lg"
            ),
            "copies_plus": Button(
                pygame.Rect(0, 0, 1, 1), "+", kind="secondary", visible=False, font="lg"
            ),
        }
        self._layout_review(w, h)

    def _layout_review(self, w: int, h: int) -> None:
        assert self.theme is not None
        bw, bh = self.theme.button_min
        primary_w = max(bw, 280)
        margin = 28
        y = h - bh - margin
        self._buttons["review_retake"].rect = pygame.Rect(margin, y, bw, bh)
        self._buttons["review_print"].rect = pygame.Rect(w - primary_w - margin, y, primary_w, bh)
        # Copies stepper centered between Retake and Print
        step = 72
        gap = 16
        total = step * 2 + gap * 2 + 100
        cx = w // 2
        left = cx - total // 2
        self._buttons["copies_minus"].rect = pygame.Rect(left, y + (bh - step) // 2, step, step)
        self._copies_label_rect = pygame.Rect(left + step + gap, y, 100, bh)
        self._buttons["copies_plus"].rect = pygame.Rect(
            left + step + gap + 100 + gap, y + (bh - step) // 2, step, step
        )

    def _layout_chrome(self, w: int, h: int) -> None:
        self._hamburger_rect = pygame.Rect(w - 72, 16, 56, 56)
        self._flyout_rect = pygame.Rect(w - FLYOUT_WIDTH, 0, FLYOUT_WIDTH, h)
        self._gear_rect = pygame.Rect(
            self._flyout_rect.centerx - 32,
            h - 88,
            64,
            64,
        )

    def _set_mode(self, mode: Screen) -> None:
        self.screen_mode = mode
        if mode != Screen.PREVIEW:
            self._close_menu()

        previewish = mode in (Screen.PREVIEW, Screen.COUNTDOWN, Screen.FLASH)
        busy = mode in (Screen.COUNTDOWN, Screen.FLASH)

        self._buttons["setup"].visible = previewish
        self._buttons["capture"].visible = previewish
        self._buttons["setup"].enabled = not busy
        self._buttons["capture"].enabled = not busy

        setup = mode == Screen.SETUP
        for key in ("setup_back", "setup_select", "filter_prev", "filter_next", "frame_prev", "frame_next"):
            self._buttons[key].visible = setup

        review = mode == Screen.REVIEW
        for key in ("review_retake", "review_print", "copies_minus", "copies_plus"):
            self._buttons[key].visible = review
        if review:
            assert self.surface is not None
            self._layout_review(*self.surface.get_size())
            self._refresh_review_print_label()

        admin = mode == Screen.ADMIN
        for key in (
            "admin_back",
            "admin_reconnect",
            "admin_cam_prev",
            "admin_cam_next",
            "admin_test_print",
            "admin_toggle_dry",
            "admin_paper",
            "admin_quality",
            "admin_color",
        ):
            self._buttons[key].visible = admin
        if admin:
            assert self.surface is not None
            self._layout_admin(*self.surface.get_size())
            self._refresh_admin_labels()

    def _refresh_review_print_label(self) -> None:
        n = self._print_copies
        self._buttons["review_print"].label = "Print" if n == 1 else f"Print ×{n}"

    def _close_menu(self) -> None:
        self._menu_open = False
        self._context_path = None
        self._gear_press_at = None

    def _open_menu(self) -> None:
        self._refresh_gallery()
        self._menu_open = True
        self._context_path = None
        self._menu_scroll = 0

    def _refresh_gallery(self) -> None:
        self._gallery_paths = list_saved_photos(self.output_dir)

    def _note_activity(self) -> None:
        self._last_activity = time.time()

    def _capture_locked(self) -> bool:
        """Ignore shutter triggers from countdown through review."""
        return self.screen_mode in (Screen.COUNTDOWN, Screen.FLASH, Screen.REVIEW)

    def _handle_events(self) -> None:
        assert self.surface is not None
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
            elif event.type == pygame.KEYDOWN:
                self._note_activity()
                self._on_key(event.key)
            elif event.type == pygame.MOUSEWHEEL and self._menu_open:
                self._note_activity()
                self._menu_scroll = max(0, self._menu_scroll - event.y * 48)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                self._note_activity()
                self._on_press(event.pos)
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self._note_activity()
                self._on_release(event.pos)

    def _on_key(self, key: int) -> None:
        if key in (pygame.K_ESCAPE, pygame.K_q):
            if self._context_path is not None:
                self._context_path = None
            elif self._menu_open:
                self._close_menu()
            elif self.screen_mode == Screen.REVIEW:
                self._review_retake()
            elif self.screen_mode in (Screen.SETUP, Screen.ADMIN):
                self._set_mode(Screen.PREVIEW)
            else:
                self.running = False
        elif key == pygame.K_SPACE:
            if self._capture_locked() or self._menu_open:
                return
            if self.screen_mode == Screen.PREVIEW:
                self._start_countdown()
        elif key == pygame.K_RETURN and self.screen_mode == Screen.REVIEW:
            self._review_print()
        elif key == pygame.K_r and self.screen_mode == Screen.REVIEW:
            self._review_retake()
        elif key in (pygame.K_MINUS, pygame.K_KP_MINUS) and self.screen_mode == Screen.REVIEW:
            self._change_copies(-1)
        elif key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS) and self.screen_mode == Screen.REVIEW:
            self._change_copies(1)
        elif key == pygame.K_s and self.screen_mode == Screen.PREVIEW and not self._menu_open:
            self._open_setup()
        elif key == pygame.K_m and self.screen_mode == Screen.PREVIEW:
            if self._menu_open:
                self._close_menu()
            else:
                self._open_menu()

    def _on_press(self, pos: tuple[int, int]) -> None:
        # Menu / chrome first
        if self.screen_mode == Screen.PREVIEW and not self._menu_open:
            if self._hamburger_rect.collidepoint(pos):
                self._pressed = "hamburger"
                return

        if self._menu_open:
            if self._context_path and self._reprint_rect.collidepoint(pos):
                self._pressed = "reprint"
                return
            if self._gear_rect.collidepoint(pos):
                self._pressed = "gear"
                self._gear_press_at = time.time()
                return
            for path, rect in self._thumb_rects:
                if rect.collidepoint(pos):
                    self._pressed = f"thumb:{path}"
                    return
            if not self._flyout_rect.collidepoint(pos):
                self._pressed = "menu_dismiss"
                return
            self._pressed = None
            return

        for name, btn in self._buttons.items():
            if btn.hit(pos):
                self._pressed = name
                return
        self._pressed = None

    def _on_release(self, pos: tuple[int, int]) -> None:
        name = self._pressed
        self._pressed = None

        if name == "gear":
            held = (
                time.time() - self._gear_press_at
                if self._gear_press_at is not None
                else 0.0
            )
            self._gear_press_at = None
            if self._gear_rect.collidepoint(pos) and held >= GEAR_LONG_PRESS_S:
                self._close_menu()
                self._set_mode(Screen.ADMIN)
            elif self._gear_rect.collidepoint(pos):
                self._toast("Hold gear for admin")
            return

        if not name:
            return

        if name == "hamburger" and self._hamburger_rect.collidepoint(pos):
            self._open_menu()
            return
        if name == "menu_dismiss":
            self._close_menu()
            return
        if name == "reprint" and self._reprint_rect.collidepoint(pos) and self._context_path:
            self._reprint(self._context_path)
            self._context_path = None
            return
        if name.startswith("thumb:"):
            path = Path(name.removeprefix("thumb:"))
            for p, rect in self._thumb_rects:
                if p == path and rect.collidepoint(pos):
                    self._context_path = path
                    # Place context menu under the thumb, clamped into flyout
                    menu_w, menu_h = 200, 56
                    x = min(rect.left, self._flyout_rect.right - menu_w - 12)
                    y = min(rect.bottom + 6, self._flyout_rect.bottom - 160)
                    self._context_rect = pygame.Rect(x, y, menu_w, menu_h)
                    self._reprint_rect = self._context_rect.inflate(-8, -8)
                    return
            return

        btn = self._buttons.get(name)
        if btn and btn.hit(pos):
            self._activate(name)

    def _activate(self, name: str) -> None:
        if name == "setup":
            self._open_setup()
        elif name == "capture":
            if self.screen_mode == Screen.PREVIEW and not self._menu_open and not self._capture_locked():
                self._start_countdown()
        elif name == "setup_back":
            self._set_mode(Screen.PREVIEW)
        elif name == "setup_select":
            self.filter_index = self._draft_filter
            self.frame_index = self._draft_frame
            self.status_until = 0.0  # don't flash a duplicate toast over the top chip
            self._set_mode(Screen.PREVIEW)
        elif name == "filter_prev":
            self._draft_filter = (self._draft_filter - 1) % len(self.filters)
        elif name == "filter_next":
            self._draft_filter = (self._draft_filter + 1) % len(self.filters)
        elif name == "frame_prev":
            self._draft_frame = (self._draft_frame - 1) % len(self.frames)
        elif name == "frame_next":
            self._draft_frame = (self._draft_frame + 1) % len(self.frames)
        elif name == "admin_back":
            self._set_mode(Screen.PREVIEW)
        elif name == "admin_reconnect":
            self._reconnect_camera()
        elif name == "admin_cam_prev":
            self._shift_camera(-1)
        elif name == "admin_cam_next":
            self._shift_camera(1)
        elif name == "admin_test_print":
            self._admin_test_print()
        elif name == "admin_toggle_dry":
            self.printer.dry_run = not self.printer.dry_run
            self.printer.sync_to_config()
            self._refresh_admin_labels()
            self._toast("Dry run ON — no paper used" if self.printer.dry_run else "Dry run OFF — will print")
        elif name == "admin_paper":
            mode = self.printer.cycle_paper_mode()
            self._refresh_admin_labels()
            tip = "cheap plain paper" if mode == "letter" else "photo cassette"
            self._toast(f"Paper: {mode.upper()} ({tip})")
        elif name == "admin_quality":
            q = self.printer.cycle_quality()
            self._refresh_admin_labels()
            self._toast(f"Quality: {q}")
        elif name == "admin_color":
            color = self.printer.toggle_color()
            self._refresh_admin_labels()
            self._toast("Color printing" if color else "B&W printing")
        elif name == "review_retake":
            self._review_retake()
        elif name == "review_print":
            self._review_print()
        elif name == "copies_minus":
            self._change_copies(-1)
        elif name == "copies_plus":
            self._change_copies(1)

    def _change_copies(self, delta: int) -> None:
        self._print_copies = max(1, min(self._max_copies, self._print_copies + delta))
        self._refresh_review_print_label()

    def _review_retake(self) -> None:
        self._abandon_review_photo()
        self._review_path = None
        self._review_bgr = None
        self._review_surf_cache = None
        self._start_countdown()

    def _abandon_review_photo(self) -> None:
        """Move rejected review stills into abandoned/ so they leave Recent Photos."""
        if self._review_path is None:
            return
        path = self._review_path
        self.abandoned_dir.mkdir(parents=True, exist_ok=True)
        targets = [path]
        raw = path.with_name(path.stem + "_raw.jpg")
        if raw.exists():
            targets.append(raw)
        for src in targets:
            if not src.exists():
                continue
            dest = self.abandoned_dir / src.name
            # Avoid clobbering if somehow re-abandoned with same name
            if dest.exists():
                dest = self.abandoned_dir / f"{src.stem}_{int(time.time())}{src.suffix}"
            try:
                src.replace(dest)
            except OSError:
                pass
        self._thumb_cache.drop(path)
        self._admin_saved_at = 0.0

    def _review_print(self) -> None:
        if self._review_path is None or not self._review_path.exists():
            self._toast("Photo missing")
            self._set_mode(Screen.PREVIEW)
            return
        copies = self._print_copies
        for _ in range(copies):
            self.printer.enqueue(self._review_path)
        if self.printer.dry_run:
            self._toast(f"Dry-run · {copies}× {self._review_path.name}")
        else:
            self._toast(f"Queued {copies}× print · {self._review_path.name}")
        self._admin_saved_at = 0.0
        self._review_path = None
        self._review_bgr = None
        self._review_surf_cache = None
        self._print_copies = int(self.cfg.get("capture", {}).get("default_copies", 1))
        self._set_mode(Screen.PREVIEW)

    def _open_setup(self) -> None:
        self._draft_filter = self.filter_index
        self._draft_frame = self.frame_index
        self._set_mode(Screen.SETUP)

    def _poll_shutter(self) -> None:
        """Hardware arcade switch → same path as Take Photo (preview only)."""
        if not self.shutter.consume():
            return
        # Always consume presses during lockout so they don't stack
        if self._capture_locked() or self._menu_open or self.screen_mode != Screen.PREVIEW:
            return
        self._note_activity()
        self._start_countdown()

    def _start_countdown(self) -> None:
        # Block re-entry while already counting/flashing; Retake from REVIEW is allowed
        if self.screen_mode in (Screen.COUNTDOWN, Screen.FLASH):
            return
        self._close_menu()
        self._note_activity()
        seconds = int(self.cfg.get("capture", {}).get("countdown_seconds", 3))
        self.countdown_end = time.time() + seconds
        self._countdown_last_beep = None
        self._set_mode(Screen.COUNTDOWN)
        # Immediate tick for the starting number
        self.audio.play_countdown_tick(seconds)
        self._countdown_last_beep = seconds

    def _reprint(self, path: Path) -> None:
        if not path.exists():
            self._toast("Photo missing")
            self._refresh_gallery()
            return
        queued = self.printer.enqueue(path)
        msg = f"Reprint queued · {queued.name}"
        if self.printer.dry_run:
            msg = f"Reprint dry-run · {queued.name}"
        self._toast(msg)

    def _reconnect_camera(self) -> None:
        self.camera.release()
        self.camera.open()
        state = "mock" if self.camera.is_mock else f"index {self.camera.index}"
        self._toast(f"Camera reconnected ({state})")

    def _shift_camera(self, delta: int) -> None:
        self.camera.release()
        self.camera.index = max(0, self.camera.index + delta)
        self.cfg.setdefault("camera", {})["index"] = self.camera.index
        self.camera.open()
        state = "mock" if self.camera.is_mock else "live"
        self._toast(f"Camera {self.camera.index} ({state})")

    def _layout_admin(self, w: int, h: int) -> None:
        """Place admin controls inside Camera / Print cards."""
        margin = 24
        gap = 16
        preview_w = 300
        card_top = 72
        card_h = 300
        preview = pygame.Rect(w - margin - preview_w, card_top, preview_w, 170)

        usable_right = preview.left - gap
        cam_w = 280
        cam = pygame.Rect(margin, card_top, cam_w, card_h)
        print_panel = pygame.Rect(cam.right + gap, card_top, usable_right - cam.right - gap, card_h)

        # Camera: header (~70px) → Reconnect → gap → arrows. No extra labels in the button stack.
        btn_h = 56
        cam_btn_top = cam.top + 78
        self._buttons["admin_reconnect"].rect = pygame.Rect(
            cam.left + 16, cam_btn_top, cam.width - 32, btn_h
        )
        arrow_w = (cam.width - 40) // 2
        arrow_y = cam_btn_top + btn_h + 14
        self._buttons["admin_cam_prev"].rect = pygame.Rect(cam.left + 16, arrow_y, arrow_w, btn_h)
        self._buttons["admin_cam_next"].rect = pygame.Rect(
            cam.right - 16 - arrow_w, arrow_y, arrow_w, btn_h
        )

        # Print controls — 2x2 grid + full-width test, under header band
        inner = print_panel.inflate(-32, -32)
        bw = (inner.width - 12) // 2
        x0, y0 = inner.left, print_panel.top + 100
        self._buttons["admin_toggle_dry"].rect = pygame.Rect(x0, y0, bw, btn_h)
        self._buttons["admin_paper"].rect = pygame.Rect(x0 + bw + 12, y0, bw, btn_h)
        self._buttons["admin_quality"].rect = pygame.Rect(x0, y0 + btn_h + 12, bw, btn_h)
        self._buttons["admin_color"].rect = pygame.Rect(x0 + bw + 12, y0 + btn_h + 12, bw, btn_h)
        self._buttons["admin_test_print"].rect = pygame.Rect(
            x0, y0 + 2 * (btn_h + 12), inner.width, btn_h
        )

        self._admin_cam_panel = cam
        self._admin_print_panel = print_panel
        self._admin_preview_panel = preview

    def _refresh_admin_labels(self) -> None:
        self._buttons["admin_toggle_dry"].label = "Dry: ON" if self.printer.dry_run else "Dry: OFF"
        self._buttons["admin_paper"].label = self.printer.paper_mode.upper()
        self._buttons["admin_quality"].label = self.printer.quality.title()
        self._buttons["admin_color"].label = "Color" if self.printer.color else "B&W"
        self._buttons["admin_test_print"].label = (
            "Test (Dry Run)" if self.printer.dry_run else "Test Print"
        )

    def _admin_test_print(self) -> None:
        photos = list_saved_photos(self.output_dir, limit=1)
        if not photos:
            self._toast("No saved photos to test-print")
            return
        self._reprint(photos[0])
        if not self.printer.dry_run:
            self._toast(f"Test sent · {self.printer.profile_summary()}")

    def _update(self) -> None:
        now = time.time()
        if self.screen_mode == Screen.COUNTDOWN:
            remaining = max(0, int(self.countdown_end - now + 0.999))
            if remaining >= 1 and remaining != self._countdown_last_beep:
                self.audio.play_countdown_tick(remaining)
                self._countdown_last_beep = remaining
            if now >= self.countdown_end:
                self._take_photo()
                self.flash_until = now + 0.18
                self._set_mode(Screen.FLASH)
        elif self.screen_mode == Screen.FLASH and now >= self.flash_until:
            self._set_mode(Screen.REVIEW)

        self._maybe_idle_reset(now)

        # Cancel gear long-press if finger slides off
        if self._gear_press_at is not None and self._pressed == "gear":
            if not self._gear_rect.collidepoint(pygame.mouse.get_pos()):
                self._gear_press_at = None
                self._pressed = None

    def _maybe_idle_reset(self, now: float) -> None:
        """Kick abandoned Setup / flyout / Review back to clean preview."""
        if self.screen_mode in (Screen.COUNTDOWN, Screen.FLASH, Screen.ADMIN):
            return
        if now - self._last_activity < self._idle_reset_seconds:
            return

        reset = False
        if self._menu_open:
            self._close_menu()
            reset = True
        if self.screen_mode == Screen.SETUP:
            self._set_mode(Screen.PREVIEW)
            reset = True
        elif self.screen_mode == Screen.REVIEW:
            self._abandon_review_photo()
            self._review_path = None
            self._review_bgr = None
            self._review_surf_cache = None
            self._print_copies = int(self.cfg.get("capture", {}).get("default_copies", 1))
            self._set_mode(Screen.PREVIEW)
            reset = True

        if reset:
            self._last_activity = now
            self._toast("Session reset")

    def _take_photo(self) -> None:
        self.audio.play_shutter()
        # Capture unmirrored so text/frames print correctly
        raw = self.camera.capture_still()
        filtered = apply_filter(raw, self.selected_filter)

        cap = self.cfg.get("capture", {})
        pw = int(cap.get("print_width", 1800))
        ph = int(cap.get("print_height", 1200))
        prepared = self._crop_to_aspect(filtered, pw / ph)
        final = composite_bgr(prepared, self.selected_frame, out_size=(pw, ph))

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        final_path = self.output_dir / f"booth_{stamp}.jpg"
        # Tag 300 DPI so CUPS treats 1800x1200 as exactly 6x4" (not 72 DPI screen size).
        # Skip optimize=True (2-pass Huffman) to keep shutter-to-Review snappy on Pi.
        Image.fromarray(cv2.cvtColor(final, cv2.COLOR_BGR2RGB)).save(
            final_path,
            format="JPEG",
            quality=95,
            dpi=(300, 300),
        )

        if cap.get("save_raw", True):
            raw_path = self.output_dir / f"booth_{stamp}_raw.jpg"
            Image.fromarray(cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)).save(
                raw_path,
                format="JPEG",
                quality=95,
                dpi=(300, 300),
            )

        # Hold for review — do not print until guest confirms
        self._review_path = final_path
        self._review_bgr = final
        self._review_surf_cache = None
        self._admin_saved_at = 0.0
        self._print_copies = int(cap.get("default_copies", 1))

    @staticmethod
    def _crop_to_aspect(bgr, aspect: float):
        h, w = bgr.shape[:2]
        current = w / h
        if abs(current - aspect) < 0.01:
            return bgr
        if current > aspect:
            new_w = int(h * aspect)
            x0 = (w - new_w) // 2
            return bgr[:, x0 : x0 + new_w]
        new_h = int(w / aspect)
        y0 = (h - new_h) // 2
        return bgr[y0 : y0 + new_h, :]

    def _toast(self, message: str, seconds: float = 3.5) -> None:
        self.status_msg = message
        self.status_until = time.time() + seconds

    def _preview_frame(
        self,
        filter_name: str | None = None,
        *,
        mirror: bool | None = None,
    ):
        """Return filtered camera BGR frame; frame overlay is blitted via cached SDL surface."""
        frame = self.camera.read()
        if mirror if mirror is not None else self._mirror_preview:
            frame = cv2.flip(frame, 1)
        fname = filter_name if filter_name is not None else self.selected_filter
        return apply_filter(frame, fname)

    def _blit_camera(
        self,
        bgr,
        dest: pygame.Rect,
        *,
        fit: str = "cover",
        overlay: FrameOverlay | None = None,
    ) -> None:
        """Blit BGR frame into dest and optional cached frame overlay on top."""
        assert self.surface is not None
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        if fit == "contain":
            scale = min(dest.width / w, dest.height / h)
            nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
            interp = cv2.INTER_AREA if (nw < w and nh < h) else cv2.INTER_LINEAR
            resized = np.ascontiguousarray(cv2.resize(rgb, (nw, nh), interpolation=interp))
            surf = pygame.image.frombuffer(resized, (nw, nh), "RGB")
            x = dest.left + (dest.width - nw) // 2
            y = dest.top + (dest.height - nh) // 2
            self.surface.blit(surf, (x, y))
            ov = overlay_surface(overlay, (nw, nh))
            if ov is not None:
                self.surface.blit(ov, (x, y))
            return

        scale = max(dest.width / w, dest.height / h)
        nw, nh = int(w * scale), int(h * scale)
        resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
        x0 = max(0, (nw - dest.width) // 2)
        y0 = max(0, (nh - dest.height) // 2)
        cropped = resized[y0 : y0 + dest.height, x0 : x0 + dest.width]
        if cropped.shape[0] != dest.height or cropped.shape[1] != dest.width:
            cropped = cv2.resize(cropped, (dest.width, dest.height), interpolation=cv2.INTER_LINEAR)
        cropped = np.ascontiguousarray(cropped)
        surf = pygame.image.frombuffer(cropped, (dest.width, dest.height), "RGB")
        self.surface.blit(surf, dest.topleft)
        ov = overlay_surface(overlay, (dest.width, dest.height))
        if ov is not None:
            self.surface.blit(ov, dest.topleft)

    def _draw(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        self.surface.fill(theme.background)

        if self.screen_mode == Screen.SETUP:
            self._draw_setup()
        elif self.screen_mode == Screen.REVIEW:
            self._draw_review()
        elif self.screen_mode == Screen.ADMIN:
            self._draw_admin()
        else:
            self._draw_preview()

        if self.screen_mode == Screen.FLASH:
            size = self.surface.get_size()
            if self._flash_surface is None or self._flash_surface.get_size() != size:
                flash = pygame.Surface(size)
                flash.fill((255, 255, 255))
                flash.set_alpha(210)
                self._flash_surface = flash.convert()
            self.surface.blit(self._flash_surface, (0, 0))

        if self._menu_open:
            self._draw_flyout()

        if time.time() < self.status_until and self.status_msg:
            self._draw_status(self.status_msg)

        if self.printer.last_error and self.screen_mode != Screen.ADMIN:
            draw_label(
                self.surface,
                f"Print error: {self.printer.last_error}",
                (24, 16),
                theme,
                font=theme.font_sm,
                color=theme.danger,
            )

        pygame.display.flip()

    def _draw_hamburger(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        r = self._hamburger_rect
        pygame.draw.rect(self.surface, theme.panel, r, border_radius=12)
        pygame.draw.rect(self.surface, theme.accent_dim, r, width=2, border_radius=12)
        cx, cy = r.center
        for dy in (-12, 0, 12):
            pygame.draw.line(
                self.surface,
                theme.text,
                (cx - 14, cy + dy),
                (cx + 14, cy + dy),
                4,
            )

    def _draw_flyout(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, h = self.surface.get_size()

        if self._dim_surface is None or self._dim_surface.get_size() != (w, h):
            dim = pygame.Surface((w, h), pygame.SRCALPHA)
            dim.fill((0, 0, 0, 120))
            self._dim_surface = dim.convert_alpha()
        self.surface.blit(self._dim_surface, (0, 0))

        panel = self._flyout_rect
        pygame.draw.rect(self.surface, theme.panel, panel)
        pygame.draw.line(self.surface, theme.accent_dim, panel.topleft, panel.bottomleft, 2)

        draw_label(
            self.surface,
            "Recent Photos",
            (panel.centerx, 28),
            theme,
            font=theme.font_md,
            color=theme.accent,
            center=True,
        )

        list_top = 64
        list_bottom = h - 110
        pad = 30
        gap = 14
        y = list_top - self._menu_scroll
        self._thumb_rects = []

        clip = pygame.Rect(panel.left, list_top, panel.width, list_bottom - list_top)
        prev_clip = self.surface.get_clip()
        self.surface.set_clip(clip)

        if not self._gallery_paths:
            draw_label(
                self.surface,
                "No photos yet",
                (panel.centerx, list_top + 40),
                theme,
                font=theme.font_sm,
                color=theme.text_muted,
                center=True,
            )

        content_h = 0
        for path in self._gallery_paths:
            rect = pygame.Rect(panel.left + pad, y, THUMB_W, THUMB_H)
            if rect.bottom >= list_top and rect.top <= list_bottom:
                # Decode thumbnails lazily only when visible on screen
                thumb = self._thumb_cache.get(path)
                if thumb is not None:
                    self.surface.blit(thumb, rect.topleft)
                else:
                    pygame.draw.rect(self.surface, theme.background, rect, border_radius=8)
                border = theme.accent if self._context_path == path else theme.accent_dim
                pygame.draw.rect(self.surface, border, rect, width=2, border_radius=8)
                draw_label(
                    self.surface,
                    path.stem.replace("booth_", ""),
                    (rect.left, rect.bottom + 4),
                    theme,
                    font=theme.font_sm,
                    color=theme.text_muted,
                )
            self._thumb_rects.append((path, rect))
            step = THUMB_H + gap + 22
            y += step
            content_h += step

        self.surface.set_clip(prev_clip)
        max_scroll = max(0, content_h - (list_bottom - list_top))
        self._menu_scroll = min(self._menu_scroll, max_scroll)

        # Gear footer
        footer = pygame.Rect(panel.left, h - 100, panel.width, 100)
        pygame.draw.rect(self.surface, theme.background, footer)
        pygame.draw.line(
            self.surface,
            theme.accent_dim,
            (panel.left + 16, h - 100),
            (panel.right - 16, h - 100),
            1,
        )
        self._draw_gear()

        # Context menu
        if self._context_path is not None:
            pygame.draw.rect(self.surface, theme.background, self._context_rect, border_radius=12)
            pygame.draw.rect(self.surface, theme.accent, self._context_rect, width=2, border_radius=12)
            pressed = self._pressed == "reprint"
            fill = theme.accent if not pressed else theme.accent_dim
            pygame.draw.rect(self.surface, fill, self._reprint_rect, border_radius=10)
            draw_label(
                self.surface,
                "Reprint",
                self._reprint_rect.center,
                theme,
                font=theme.font_md,
                color=theme.background,
                center=True,
            )

    def _draw_gear(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        r = self._gear_rect
        progress = 0.0
        if self._gear_press_at is not None:
            progress = min(1.0, (time.time() - self._gear_press_at) / GEAR_LONG_PRESS_S)

        pygame.draw.rect(self.surface, theme.panel, r, border_radius=14)
        pygame.draw.rect(self.surface, theme.accent_dim, r, width=2, border_radius=14)
        if progress > 0:
            # Long-press ring
            inset = r.inflate(-6, -6)
            pygame.draw.arc(
                self.surface,
                theme.accent,
                inset,
                -1.57,
                -1.57 + progress * 6.283,
                4,
            )

        cx, cy = r.center
        pygame.draw.circle(self.surface, theme.text_muted, (cx, cy), 10, 3)
        pygame.draw.circle(self.surface, theme.text, (cx, cy), 4)
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            x1 = cx + int(math.cos(rad) * 14)
            y1 = cy + int(math.sin(rad) * 14)
            x2 = cx + int(math.cos(rad) * 18)
            y2 = cy + int(math.sin(rad) * 18)
            pygame.draw.line(self.surface, theme.text_muted, (x1, y1), (x2, y2), 3)

        draw_label(
            self.surface,
            "hold",
            (r.centerx, r.bottom + 14),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            center=True,
        )

    def _draw_review(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, h = self.surface.get_size()
        self.surface.fill(theme.background)

        draw_label(
            self.surface,
            "Look good?",
            (w // 2, 16),
            theme,
            font=theme.font_lg,
            color=theme.accent,
            midtop=True,
        )

        # Photo in the open middle band above the action row (cached scaled surface)
        btn_top = self._buttons["review_retake"].rect.top
        photo_area = pygame.Rect(40, 70, w - 80, max(160, btn_top - 90))
        draw_panel_alpha(self.surface, photo_area, theme, alpha=90)
        if self._review_bgr is not None:
            inner = photo_area.inflate(-16, -16)
            cache = self._review_surf_cache
            if cache is None or cache[0] != id(self._review_bgr) or cache[1] != inner.size:
                rgb = cv2.cvtColor(self._review_bgr, cv2.COLOR_BGR2RGB)
                rh, rw = rgb.shape[:2]
                scale = min(inner.width / rw, inner.height / rh)
                nw, nh = max(1, int(rw * scale)), max(1, int(rh * scale))
                resized = np.ascontiguousarray(cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA))
                surf = pygame.image.frombuffer(resized, (nw, nh), "RGB").convert()
                pos = (inner.left + (inner.width - nw) // 2, inner.top + (inner.height - nh) // 2)
                self._review_surf_cache = (id(self._review_bgr), inner.size, surf, pos)
            _, _, surf, pos = self._review_surf_cache
            self.surface.blit(surf, pos)

        # Copies label between − / +
        copies_box = getattr(self, "_copies_label_rect", pygame.Rect(w // 2 - 50, btn_top, 100, 88))
        draw_label(
            self.surface,
            "Copies",
            (copies_box.centerx, copies_box.top - 4),
            theme,
            font=theme.font_xs,
            color=theme.text_muted,
            midtop=True,
        )
        draw_label(
            self.surface,
            str(self._print_copies),
            copies_box.center,
            theme,
            font=theme.font_lg,
            color=theme.accent,
            center=True,
        )

        for name in ("review_retake", "copies_minus", "copies_plus", "review_print"):
            self._buttons[name].draw(self.surface, theme, pressed=self._pressed == name)

    def _draw_preview(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, h = self.surface.get_size()
        preview = self._preview_frame()
        self._blit_camera(preview, pygame.Rect(0, 0, w, h), overlay=self.selected_frame)

        meta = f"{FILTER_LABELS.get(self.selected_filter, self.selected_filter)}  ·  {self.selected_frame.label}"
        meta_img = theme.font_xs.render(meta, True, (255, 255, 255))
        pad_x, pad_y = 8, 4
        meta_box = pygame.Rect(
            0,
            0,
            meta_img.get_width() + pad_x * 2,
            meta_img.get_height() + pad_y * 2,
        )
        meta_box.midtop = (w // 2, 10)
        # Keep clear of the hamburger on the right
        if meta_box.right > self._hamburger_rect.left - 8:
            meta_box.right = self._hamburger_rect.left - 8
            if meta_box.left < 12:
                meta_box.left = 12
        pygame.draw.rect(self.surface, (0, 0, 0), meta_box, border_radius=6)
        self.surface.blit(meta_img, meta_img.get_rect(center=meta_box.center))

        if self.screen_mode == Screen.COUNTDOWN:
            remaining = max(1, int(self.countdown_end - time.time() + 0.999))
            box_w, box_h = theme.countdown_box
            # Keep countdown clear of hamburger
            box = pygame.Rect(w - box_w - 100, 28, box_w, box_h)
            draw_panel(self.surface, box, theme)
            draw_label(
                self.surface,
                str(remaining),
                box.center,
                theme,
                font=theme.font_xl,
                color=theme.accent,
                center=True,
            )
        elif self.screen_mode == Screen.PREVIEW and not self._menu_open:
            self._draw_hamburger()

        for name in ("setup", "capture"):
            self._buttons[name].draw(self.surface, theme, pressed=self._pressed == name)

    def _draw_setup(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, h = self.surface.get_size()

        # Background stays solid so chrome doesn't fight the framed preview
        self.surface.fill(theme.background)

        title_rect = draw_label(
            self.surface,
            "Photo Setup",
            (w // 2, 12),
            theme,
            font=theme.font_lg,
            color=theme.accent,
            midtop=True,
        )

        panel_top = title_rect.bottom + 8
        panel_h = 148
        gutter = 24
        left = pygame.Rect(gutter, panel_top, w // 2 - gutter - 10, panel_h)
        right = pygame.Rect(w // 2 + 10, panel_top, w // 2 - gutter - 10, panel_h)

        self._draw_setup_card(
            left,
            section="Filter",
            value=FILTER_LABELS.get(self.filters[self._draft_filter], self.filters[self._draft_filter]),
            count=f"{self._draft_filter + 1} / {len(self.filters)}",
            prev_key="filter_prev",
            next_key="filter_next",
        )
        self._draw_setup_card(
            right,
            section="Frame",
            value=self.frames[self._draft_frame].label,
            count=f"{self._draft_frame + 1} / {len(self.frames)}",
            prev_key="frame_prev",
            next_key="frame_next",
        )

        # Framed preview sits in the open middle band (below cards, above Back/Select)
        btn_top = self._buttons["setup_back"].rect.top
        preview_top = left.bottom + 16
        preview_bottom = btn_top - 16
        preview_area = pygame.Rect(
            gutter,
            preview_top,
            w - gutter * 2,
            max(120, preview_bottom - preview_top),
        )
        draw_panel_alpha(self.surface, preview_area, theme, alpha=90)

        preview = self._preview_frame(
            filter_name=self.filters[self._draft_filter],
        )
        # Contain (not cover) so frame borders stay fully visible
        self._blit_camera(
            preview,
            preview_area.inflate(-16, -16),
            fit="contain",
            overlay=self.frames[self._draft_frame],
        )

        for name in (
            "filter_prev",
            "filter_next",
            "frame_prev",
            "frame_next",
            "setup_back",
            "setup_select",
        ):
            self._buttons[name].draw(self.surface, theme, pressed=self._pressed == name)

    def _draw_setup_card(
        self,
        rect: pygame.Rect,
        *,
        section: str,
        value: str,
        count: str,
        prev_key: str,
        next_key: str,
    ) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        draw_panel_alpha(self.surface, rect, theme, alpha=150)

        pad_x = 14
        label_rect = draw_label(
            self.surface,
            section,
            (rect.centerx, rect.top + 8),
            theme,
            font=theme.font_md_bold,
            color=theme.text,
            midtop=True,
        )
        bar_y = label_rect.bottom + 3
        pygame.draw.line(
            self.surface,
            theme.accent,
            (rect.left + pad_x, bar_y),
            (rect.right - pad_x, bar_y),
            2,
        )

        # Arrows first so we know the text column width
        btn_w, btn_h = 72, 64
        btn_y = bar_y + 10
        self._buttons[prev_key].rect = pygame.Rect(rect.left + 10, btn_y, btn_w, btn_h)
        self._buttons[next_key].rect = pygame.Rect(rect.right - btn_w - 10, btn_y, btn_w, btn_h)

        text_cx = rect.centerx
        value_rect = draw_label(
            self.surface,
            value,
            (text_cx, bar_y + 4),
            theme,
            font=theme.font_lg,
            color=theme.accent,
            midtop=True,
        )
        draw_label(
            self.surface,
            count,
            (text_cx, value_rect.bottom),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            midtop=True,
        )

    def _draw_admin(self) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, h = self.surface.get_size()
        self._layout_admin(w, h)

        cam = self._admin_cam_panel
        print_panel = self._admin_print_panel
        preview_panel = self._admin_preview_panel

        draw_label(
            self.surface,
            "Admin",
            (w // 2, 12),
            theme,
            font=theme.font_lg,
            color=theme.accent,
            midtop=True,
        )

        draw_panel(self.surface, cam, theme)
        draw_panel(self.surface, print_panel, theme)
        draw_panel(self.surface, preview_panel, theme)

        cam_state = "mock" if self.camera.is_mock else "live"
        printer_name = (
            self.printer.windows_name
            if sys.platform == "win32"
            else self.printer.cups_name
        ) or "(default)"

        # Camera card header
        draw_label(
            self.surface,
            "Camera",
            (cam.left + 16, cam.top + 14),
            theme,
            font=theme.font_md_bold,
            color=theme.text,
        )
        draw_label(
            self.surface,
            f"Index {self.camera.index} · {cam_state}",
            (cam.left + 16, cam.top + 48),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            max_width=cam.width - 32,
        )

        # Print card header (kept inside the top band above the button grid)
        draw_label(
            self.surface,
            "Print",
            (print_panel.left + 16, print_panel.top + 14),
            theme,
            font=theme.font_md_bold,
            color=theme.text,
        )
        draw_label(
            self.surface,
            printer_name,
            (print_panel.left + 16, print_panel.top + 46),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            max_width=print_panel.width - 32,
        )
        profile = self.printer.profile_summary() + (" · DRY" if self.printer.dry_run else "")
        draw_label(
            self.surface,
            profile,
            (print_panel.left + 16, print_panel.top + 68),
            theme,
            font=theme.font_sm,
            color=theme.accent if not self.printer.dry_run else theme.text_muted,
            max_width=print_panel.width - 32,
        )

        # Preview card
        draw_label(
            self.surface,
            "Live",
            (preview_panel.left + 12, preview_panel.top + 8),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
        )
        preview = self.camera.read()
        if self._mirror_preview:
            preview = cv2.flip(preview, 1)
        self._blit_camera(
            preview,
            pygame.Rect(
                preview_panel.left + 10,
                preview_panel.top + 32,
                preview_panel.width - 20,
                preview_panel.height - 42,
            ),
        )

        # Footer tip + status, clipped to width
        tip_y = max(cam.bottom, print_panel.bottom) + 18
        tip = "Letter + Dry OFF = cheap test paper · 4x6 + High + Color = party prints"
        draw_label(
            self.surface,
            tip,
            (24, tip_y),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            max_width=w - 48,
        )
        now = time.time()
        if now - self._admin_saved_at >= 2.0:
            self._admin_saved_count = len(list_saved_photos(self.output_dir))
            self._admin_saved_at = now
        status = f"Saved {self._admin_saved_count} · jobs done {self.printer.jobs_done}"
        draw_label(
            self.surface,
            status,
            (24, tip_y + 28),
            theme,
            font=theme.font_sm,
            color=theme.text_muted,
            max_width=w - 48,
        )
        if self.printer.last_error:
            draw_label(
                self.surface,
                f"Print error: {self.printer.last_error}",
                (24, tip_y + 56),
                theme,
                font=theme.font_sm,
                color=theme.danger,
                max_width=w - 48,
            )

        for name in (
            "admin_back",
            "admin_reconnect",
            "admin_cam_prev",
            "admin_cam_next",
            "admin_test_print",
            "admin_toggle_dry",
            "admin_paper",
            "admin_quality",
            "admin_color",
        ):
            self._buttons[name].draw(self.surface, theme, pressed=self._pressed == name)

    def _draw_status(self, message: str) -> None:
        assert self.surface is not None and self.theme is not None
        theme = self.theme
        w, _ = self.surface.get_size()
        text = theme.font_sm.render(message, True, theme.text)
        pad_x, pad_y = 18, 12
        rect = pygame.Rect(0, 0, text.get_width() + pad_x * 2, text.get_height() + pad_y * 2)
        rect.centerx = w // 2
        rect.top = 20
        pygame.draw.rect(self.surface, theme.panel, rect, border_radius=12)
        pygame.draw.rect(self.surface, theme.accent_dim, rect, width=2, border_radius=12)
        self.surface.blit(text, text.get_rect(center=rect.center))
