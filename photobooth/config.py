"""Load and expose booth configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"


def load_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or DEFAULT_CONFIG
    with cfg_path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    data["_root"] = ROOT
    return data


def resolve_path(cfg: dict[str, Any], relative: str | Path) -> Path:
    path = Path(relative)
    if path.is_absolute():
        return path
    return Path(cfg["_root"]) / path