"""XDG directories of HydraDL."""

from __future__ import annotations

import os
from pathlib import Path

from . import APP_ID


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    base = Path(value) if value and os.path.isabs(value) else Path.home() / fallback
    return base / APP_ID


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state")


def default_download_dir() -> Path:
    """~/Downloads (or the localized XDG download folder) + /HydraDL."""
    return user_download_dir() / "HydraDL"


def user_download_dir() -> Path:
    """The user's download folder per XDG (~/.config/user-dirs.dirs), otherwise ~/Downloads."""
    downloads = Path.home() / "Downloads"
    user_dirs = Path.home() / ".config" / "user-dirs.dirs"
    try:
        for line in user_dirs.read_text(encoding="utf-8").splitlines():
            if line.startswith("XDG_DOWNLOAD_DIR="):
                value = line.split("=", 1)[1].strip().strip('"')
                downloads = Path(value.replace("$HOME", str(Path.home())))
                break
    except OSError:
        pass
    return downloads
