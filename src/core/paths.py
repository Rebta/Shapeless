"""Canonical workspace, config, runtime, and asset path resolution."""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any


def _detect_project_root() -> Path:
    env_root = os.environ.get("SMART_WIDGETS_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    # src/core/paths.py -> project root is two levels above src/
    return Path(__file__).resolve().parents[2]


class AppPaths:
    """Single source of truth for all project and XDG paths."""

    PROJECT_ROOT: Path = _detect_project_root()
    SRC_DIR: Path = PROJECT_ROOT / "src"
    CONFIG_TOKENS_PATH: Path = PROJECT_ROOT / "config" / "widget_design_tokens.json"
    ASSETS_DIR: Path = PROJECT_ROOT / "assets"
    ICONS_DIR: Path = ASSETS_DIR / "icons"
    AVATARS_DIR: Path = ASSETS_DIR / "avatar"
    BRANDING_DIR: Path = ASSETS_DIR / "branding"
    SHADERS_DIR: Path = SRC_DIR / "core" / "shaders"
    UI_DIR: Path = SRC_DIR / "core" / "ui"
    KWIN_TRACKER_DIR: Path = SRC_DIR / "core" / "kwin_tracker"

    @staticmethod
    def user_config_dir() -> Path:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        return base / "smart-widgets"

    @staticmethod
    def user_config_file() -> Path:
        return AppPaths.user_config_dir() / "config.json"

    @staticmethod
    def user_data_dir() -> Path:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        return base / "smart-widgets"

    @staticmethod
    def user_packages_dir() -> Path:
        return AppPaths.user_data_dir() / "packages"

    @staticmethod
    def user_widgets_dir() -> Path:
        return AppPaths.user_packages_dir() / "widgets"

    @staticmethod
    def user_themes_dir() -> Path:
        return AppPaths.user_data_dir() / "themes"

    @staticmethod
    def user_pylibs_dir() -> Path:
        return AppPaths.user_packages_dir() / "pylibs"

    @staticmethod
    def extensions_dir() -> Path:
        return AppPaths.PROJECT_ROOT / "extensions" / "youtube-media-bridge"

    @staticmethod
    def runtime_socket_path() -> Path:
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/smart-widgets-{os.getuid()}"))
        return runtime / "smart_widgets.sock"

    @classmethod
    def ensure_user_dirs(cls) -> None:
        cls.user_config_dir().mkdir(parents=True, exist_ok=True)
        cls.user_data_dir().mkdir(parents=True, exist_ok=True)
        cls.user_widgets_dir().mkdir(parents=True, exist_ok=True)
        cls.user_themes_dir().mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def load_design_tokens(path: Path | None = None) -> dict[str, Any]:
    """Load the V6 single-source-of-truth visual & geometry tokens."""
    target = path or AppPaths.CONFIG_TOKENS_PATH
    with target.open("r", encoding="utf-8") as fh:
        return json.load(fh)

