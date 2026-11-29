"""Modular `.shapeless-widget` package manager, validator, loader, and scaffolder.

Allows optional widgets (such as osu! Profile, Anime Planning, Steam Library, Market Portfolio,
AI Companion, or community pure-QML/Python widgets) to be packaged, distributed, installed,
validated, and hot-loaded independently of the core Shapeless install.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import re
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.daemon.plugin_api import AnchorZone, BaseWidgetService, WidgetPlugin
from core.paths import AppPaths

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

WIDGET_API_VERSION: int = 1
_PKG_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_WIDGET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,60}$")

VALID_ANCHOR_ZONES: frozenset[str] = frozenset(
    {
        "top_left",
        "top_center",
        "top_right",
        "left_center",
        "center",
        "right_center",
        "bottom_left",
        "bottom_center",
        "bottom_right",
    }
)

CORE_WIDGET_IDS: frozenset[str] = frozenset(
    {
        "01_clock_pomodoro",
        "06_music_player",
        "08_mailbox_notifications",
        "09_settings_hub",
    }
)

# Metadata for first-party optional widgets that can be split into standalone `.shapeless-widget` bundles
OPTIONAL_OFFICIAL_WIDGETS: dict[str, dict[str, Any]] = {
    "02_anime_planning": {
        "package_id": "shapeless-widget-anime",
        "name": "Anime Planning",
        "description": "Seasonal airing calendar, watchlist progress, and episode tracker.",
        "src_rel": "widgets/w02_anime_planning",
        "qml_file": "AnimeWidget.qml",
        "default_anchor": "top_left",
        "slot_group": "top_left",
        "default_keybind": "Meta+Alt+A",
        "expanded_size": [540, 280],
        "compact_size": [466, 150],
        "surface_size": [896, 280],
        "icon_name": "star",
        "api_setup_schema": [
            {
                "key": "mal_client_id",
                "label": "MyAnimeList Client ID",
                "type": "text",
                "secret": True,
                "required": False,
                "placeholder": "Optional MAL OAuth Client ID",
                "help_url": "https://myanimelist.net/apiconfig",
            }
        ],
    },
    "03_osu_profile": {
        "package_id": "shapeless-widget-osu",
        "name": "osu! Profile",
        "description": "Live rank, PP, 90-day graph, osu!skills radar, top/recent plays, and beatmap preview.",
        "src_rel": "widgets/w03_osu_profile",
        "qml_file": "OsuWidget.qml",
        "default_anchor": "top_left",
        "slot_group": "top_left",
        "default_keybind": "Meta+Alt+O",
        "expanded_size": [620, 360],
        "compact_size": [418, 116],
        "surface_size": [996, 360],
        "icon_name": "sparkle",
        "api_setup_schema": [
            {
                "key": "username",
                "label": "osu! Username",
                "type": "text",
                "secret": False,
                "required": True,
                "placeholder": "e.g. Rebta",
                "help_url": "https://osu.ppy.sh/home/account/edit#oauth",
            },
            {
                "key": "client_id",
                "label": "osu! OAuth Client ID",
                "type": "text",
                "secret": True,
                "required": False,
                "placeholder": "From osu! account OAuth section",
            },
            {
                "key": "client_secret",
                "label": "osu! OAuth Client Secret",
                "type": "password",
                "secret": True,
                "required": False,
                "placeholder": "Client secret",
            },
        ],
    },
    "04_steam_releases": {
        "package_id": "shapeless-widget-steam",
        "name": "Steam Library",
        "description": "Quick game launcher, playtime stats, featured releases, and trailer preview.",
        "src_rel": "widgets/w04_steam_library",
        "qml_file": "SteamWidget.qml",
        "default_anchor": "top_left",
        "slot_group": "top_left",
        "default_keybind": "Meta+Alt+S",
        "expanded_size": [560, 290],
        "compact_size": [502, 108],
        "surface_size": [560, 566],
        "icon_name": "shop_bag",
        "api_setup_schema": [
            {
                "key": "steam_id",
                "label": "SteamID64",
                "type": "text",
                "secret": False,
                "required": False,
                "placeholder": "Auto-detected from ~/.steam or paste 17-digit ID",
                "help_url": "https://steamcommunity.com/dev/apikey",
            },
            {
                "key": "api_key",
                "label": "Steam Web API Key",
                "type": "password",
                "secret": True,
                "required": False,
                "placeholder": "Optional for full cloud playtime sync",
            },
        ],
    },
    "05_market_portfolio": {
        "package_id": "shapeless-widget-market",
        "name": "Market Portfolio",
        "description": "Live TradingView quotes, confluence setup radar, charts, and paper trade journal.",
        "src_rel": "widgets/w05_market_pepperstone",
        "qml_file": "MarketWidget.qml",
        "default_anchor": "top_right",
        "slot_group": None,
        "default_keybind": "Meta+Alt+M",
        "expanded_size": [480, 310],
        "compact_size": [454, 96],
        "surface_size": [1356, 930],
        "icon_name": "chart_tv",
        "api_setup_schema": [
            {
                "key": "ctrader_client_id",
                "label": "cTrader Client ID (Optional)",
                "type": "text",
                "secret": True,
                "required": False,
                "placeholder": "Leave blank to use free TradingView mode",
            }
        ],
    },
    "07_ai_assistant": {
        "package_id": "shapeless-widget-ai",
        "name": "AI Companion",
        "description": "Local bilingual voice & chat companion with animated avatar, memory graph, and cloud offload.",
        "src_rel": "ai_companion",
        "qml_file": "ui/AiCompanionWidget.qml",
        "default_anchor": "left_center",
        "slot_group": None,
        "default_keybind": "Meta+Alt+Space",
        "expanded_size": [405, 720],
        "compact_size": [368, 112],
        "surface_size": [901, 846],
        "icon_name": "cpu_telemetry",
        "python_deps": ["numpy", "onnxruntime"],
        "api_setup_schema": [],
    },
}


class WidgetPackageError(ValueError):
    """Raised when a `.shapeless-widget` package fails validation or installation."""


class PureQmlWidgetService(BaseWidgetService):
    """Zero-boilerplate service wrapper for pure-QML external widgets."""

    def __init__(self, widget_id: str, daemon: "CoreDaemon", manifest: "WidgetPackageManifest") -> None:
        super().__init__(widget_id, daemon)
        self.manifest = manifest

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


@dataclass(frozen=True)
class WidgetPackageManifest:
    """Validated schema of a `.shapeless-widget` package's `widget.json`."""

    api_version: int
    widget_id: str
    package_id: str
    name: str
    version: str
    author: str
    description: str
    qml_entry: str
    default_anchor: AnchorZone = "top_right"
    slot_group: str | None = None
    default_keybind: str = ""
    expanded_size: tuple[int, int] = (460, 320)
    compact_size: tuple[int, int] = (360, 112)
    surface_size: tuple[int, int] | None = None
    service_entry: str = ""
    icon: str = ""
    python_deps: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    api_setup_schema: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "WidgetPackageManifest":
        if not isinstance(raw, dict):
            raise WidgetPackageError("widget.json must contain a JSON object")
        api_ver = int(raw.get("api_version", 0) or 0)
        if api_ver != WIDGET_API_VERSION:
            raise WidgetPackageError(
                f"Unsupported widget api_version={api_ver}; expected {WIDGET_API_VERSION}"
            )
        pkg_id = str(raw.get("package_id") or "").strip().lower()
        if not _PKG_ID_RE.match(pkg_id):
            raise WidgetPackageError(
                f"Invalid package_id '{pkg_id}': use lowercase letters, digits, '-' or '_'"
            )
        wid = str(raw.get("widget_id") or pkg_id).strip().lower()
        if not _WIDGET_ID_RE.match(wid) or wid == "09_settings_hub":
            raise WidgetPackageError(f"Invalid widget_id '{wid}'")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise WidgetPackageError("widget.json requires a non-empty 'name'")
        qml_entry = str(raw.get("qml_entry") or "").strip()
        if not qml_entry or qml_entry.startswith("/") or ".." in Path(qml_entry).parts:
            raise WidgetPackageError(f"Invalid relative qml_entry '{qml_entry}'")

        anchor_raw = str(raw.get("default_anchor") or "top_right").strip().lower()
        anchor: AnchorZone = anchor_raw if anchor_raw in VALID_ANCHOR_ZONES else "top_right"  # type: ignore[assignment]

        def _parse_size(val: Any, fallback: tuple[int, int]) -> tuple[int, int]:
            if isinstance(val, (list, tuple)) and len(val) >= 2:
                try:
                    return (max(120, int(val[0])), max(60, int(val[1])))
                except (TypeError, ValueError):
                    pass
            return fallback

        exp_size = _parse_size(raw.get("expanded_size"), (460, 320))
        cmp_size = _parse_size(raw.get("compact_size"), (360, 112))
        raw_surf = raw.get("surface_size")
        surf_size = _parse_size(raw_surf, exp_size) if raw_surf is not None else None

        slot_grp_raw = raw.get("slot_group")
        slot_grp = str(slot_grp_raw).strip() if slot_grp_raw else None

        deps = tuple(
            str(d).strip()
            for d in (raw.get("python_deps") or [])
            if isinstance(d, str) and d.strip()
        )
        perms = tuple(
            str(p).strip().lower()
            for p in (raw.get("permissions") or [])
            if isinstance(p, str) and p.strip()
        )
        api_schema = tuple(
            dict(item)
            for item in (raw.get("api_setup_schema") or [])
            if isinstance(item, dict) and str(item.get("key") or "").strip()
        )

        return cls(
            api_version=api_ver,
            widget_id=wid,
            package_id=pkg_id,
            name=name,
            version=str(raw.get("version") or "1.0.0").strip(),
            author=str(raw.get("author") or "Community").strip(),
            description=str(raw.get("description") or "").strip(),
            qml_entry=qml_entry,
            default_anchor=anchor,
            slot_group=slot_grp,
            default_keybind=str(raw.get("default_keybind") or "").strip(),
            expanded_size=exp_size,
            compact_size=cmp_size,
            surface_size=surf_size,
            service_entry=str(raw.get("service_entry") or "").strip(),
            icon=str(raw.get("icon") or "").strip(),
            python_deps=deps,
            permissions=perms,
            api_setup_schema=api_schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "widget_id": self.widget_id,
            "package_id": self.package_id,
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "qml_entry": self.qml_entry,
            "default_anchor": self.default_anchor,
            "slot_group": self.slot_group,
            "default_keybind": self.default_keybind,
            "expanded_size": list(self.expanded_size),
            "compact_size": list(self.compact_size),
            "surface_size": list(self.surface_size) if self.surface_size else None,
            "service_entry": self.service_entry,
            "icon": self.icon,
            "python_deps": list(self.python_deps),
            "permissions": list(self.permissions),
            "api_setup_schema": [dict(x) for x in self.api_setup_schema],
        }


@dataclass(frozen=True)
class InstalledWidgetPackage:
    """Resolved installed external widget package on disk."""

    manifest: WidgetPackageManifest
    install_dir: Path

    @property
    def qml_path(self) -> Path:
        return (self.install_dir / self.manifest.qml_entry).resolve()

    def to_ui_dict(self) -> dict[str, Any]:
        d = self.manifest.to_dict()
        d["install_dir"] = str(self.install_dir)
        d["is_external"] = True
        d["is_pure_qml"] = not bool(self.manifest.service_entry)
        return d


def _check_pure_ascii_qml(root_dir: Path) -> None:
    for qml_file in sorted(root_dir.rglob("*.qml")):
        text = qml_file.read_text(encoding="utf-8")
        for idx, ch in enumerate(text):
            if ord(ch) > 127:
                raise WidgetPackageError(
                    f"Non-ASCII character U+{ord(ch):04X} at offset {idx} in {qml_file.name}"
                )


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        for member in zf.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise WidgetPackageError(f"Unsafe path in package archive: {member.filename}")
            target = (dest_resolved / member_path).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise WidgetPackageError(f"Zip-slip attempt blocked: {member.filename}")
        zf.extractall(dest_resolved)


class WidgetPackageManager:
    """Discovers, validates, installs, uninstalls, packs, and scaffolds `.shapeless-widget` bundles."""

    def __init__(self, packages_root: Path | None = None) -> None:
        self.packages_root: Path = (packages_root or AppPaths.user_widgets_dir()).expanduser()

    def list_installed(self) -> list[InstalledWidgetPackage]:
        if not self.packages_root.exists():
            return []
        found: list[InstalledWidgetPackage] = []
        for child in sorted(self.packages_root.iterdir()):
            manifest_path = child / "widget.json"
            if not child.is_dir() or not manifest_path.is_file():
                continue
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest = WidgetPackageManifest.from_dict(raw)
                qml_path = (child / manifest.qml_entry).resolve()
                if not qml_path.is_file():
                    logger.warning("Skipping widget package '%s': missing %s", child.name, manifest.qml_entry)
                    continue
                found.append(InstalledWidgetPackage(manifest=manifest, install_dir=child.resolve()))
            except Exception as exc:
                logger.warning("Skipping invalid widget package '%s': %s", child.name, exc)
        return found

    def validate_directory(self, pkg_dir: Path, *, validate_qml_compile: bool = False) -> WidgetPackageManifest:
        manifest_path = pkg_dir / "widget.json"
        if not manifest_path.is_file():
            raise WidgetPackageError(f"Missing widget.json in {pkg_dir}")
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WidgetPackageError(f"Malformed widget.json: {exc}") from exc
        manifest = WidgetPackageManifest.from_dict(raw)
        qml_path = (pkg_dir / manifest.qml_entry).resolve()
        if not qml_path.is_file():
            raise WidgetPackageError(f"Missing qml_entry '{manifest.qml_entry}' inside package")
        _check_pure_ascii_qml(pkg_dir)

        if validate_qml_compile:
            try:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QGuiApplication
                from PySide6.QtQml import QQmlComponent, QQmlEngine

                if QGuiApplication.instance() is not None:
                    engine = QQmlEngine()
                    engine.addImportPath(str(AppPaths.UI_DIR))
                    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
                    errs = [e.toString() for e in comp.errors()]
                    if errs:
                        raise WidgetPackageError(f"QML compile errors in {qml_path.name}: {errs}")
            except WidgetPackageError:
                raise
            except Exception as exc:
                logger.debug("Skipping QML dry-run compile check: %s", exc)
        return manifest

    def install_from_archive(
        self,
        archive_path: Path | str,
        *,
        validate_qml_compile: bool = False,
    ) -> InstalledWidgetPackage:
        src = Path(archive_path).expanduser().resolve()
        if not src.is_file():
            raise WidgetPackageError(f"Package archive not found: {src}")
        with tempfile.TemporaryDirectory(prefix="shapeless_wpkg_") as td:
            extract_dir = Path(td) / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            _safe_extract_zip(src, extract_dir)

            # Support both flat root widget.json and single top-level folder
            pkg_root = extract_dir
            if not (pkg_root / "widget.json").is_file():
                subdirs = [d for d in extract_dir.iterdir() if d.is_dir() and (d / "widget.json").is_file()]
                if len(subdirs) == 1:
                    pkg_root = subdirs[0]

            manifest = self.validate_directory(pkg_root, validate_qml_compile=validate_qml_compile)
            self.packages_root.mkdir(parents=True, exist_ok=True)
            target_dir = (self.packages_root / manifest.package_id).resolve()
            if target_dir.exists():
                shutil.rmtree(target_dir)
            shutil.copytree(pkg_root, target_dir)
            return InstalledWidgetPackage(manifest=manifest, install_dir=target_dir)

    def uninstall(self, package_id: str) -> bool:
        clean = str(package_id or "").strip().lower()
        if not _PKG_ID_RE.match(clean):
            return False
        target_dir = (self.packages_root / clean).resolve()
        if target_dir.exists() and target_dir.is_dir():
            shutil.rmtree(target_dir)
            return True
        return False

    def load_plugin(self, pkg: InstalledWidgetPackage, daemon: "CoreDaemon") -> WidgetPlugin:
        m = pkg.manifest
        extra_meta = {
            "package_id": m.package_id,
            "version": m.version,
            "author": m.author,
            "description": m.description,
            "external": True,
            "install_dir": str(pkg.install_dir),
            "api_setup_schema": [dict(x) for x in m.api_setup_schema],
            "permissions": list(m.permissions),
            "icon_path": str((pkg.install_dir / m.icon).resolve()) if m.icon else "",
        }
        if not m.service_entry:
            async def _create_pure_qml(d: "CoreDaemon") -> BaseWidgetService:
                return PureQmlWidgetService(m.widget_id, d, m)

            return WidgetPlugin(
                widget_id=m.widget_id,
                display_name=m.name,
                anchor=m.default_anchor,
                slot_group=m.slot_group,
                default_keybind=m.default_keybind,
                qml_entry=pkg.qml_path,
                create_service=_create_pure_qml,
                expanded_size=m.expanded_size,
                compact_size=m.compact_size,
                surface_size=m.surface_size or m.expanded_size,
                extra_meta=extra_meta,
            )

        mod_part, _, fn_name = m.service_entry.partition(":")
        fn_name = fn_name or "register_widget"
        rel_mod = mod_part.replace(".", "/")
        candidates = [
            pkg.install_dir / f"{rel_mod}.py",
            pkg.install_dir / rel_mod / "__init__.py",
        ]
        entry_file = next((c for c in candidates if c.is_file()), None)
        if entry_file is None:
            raise WidgetPackageError(
                f"Cannot resolve service_entry '{m.service_entry}' in {pkg.install_dir}"
            )

        ns_name = f"shapeless_ext_{m.package_id.replace('-', '_')}"
        pkg_dir_str = str(pkg.install_dir)
        if pkg_dir_str not in sys.path:
            sys.path.insert(0, pkg_dir_str)
        spec = importlib.util.spec_from_file_location(ns_name, entry_file)
        if spec is None or spec.loader is None:
            raise WidgetPackageError(f"Failed creating import spec for {entry_file}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[ns_name] = mod
        spec.loader.exec_module(mod)
        reg_fn = getattr(mod, fn_name, None)
        if not callable(reg_fn):
            raise WidgetPackageError(f"Callable '{fn_name}' not found in {entry_file}")
        plugin = reg_fn(daemon)
        if not isinstance(plugin, WidgetPlugin):
            raise WidgetPackageError(f"'{fn_name}' did not return a WidgetPlugin instance")
        merged_meta = dict(plugin.extra_meta)
        merged_meta.update(extra_meta)
        return WidgetPlugin(
            widget_id=plugin.widget_id,
            display_name=plugin.display_name,
            anchor=plugin.anchor,
            slot_group=plugin.slot_group,
            default_keybind=plugin.default_keybind,
            qml_entry=pkg.qml_path if pkg.qml_path.is_file() else plugin.qml_entry,
            create_service=plugin.create_service,
            expanded_size=plugin.expanded_size,
            compact_size=plugin.compact_size,
            surface_size=plugin.surface_size,
            extra_meta=merged_meta,
        )

    def pack_directory(self, source_dir: Path | str, output_path: Path | str) -> Path:
        src = Path(source_dir).expanduser().resolve()
        manifest = self.validate_directory(src)
        out = Path(output_path).expanduser().resolve()
        if out.is_dir() or not out.name.endswith((".shapeless-widget", ".zip")):
            out = out / f"{manifest.package_id}-{manifest.version}.shapeless-widget"
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(src.rglob("*")):
                if not item.is_file() or "__pycache__" in item.parts or item.suffix == ".pyc":
                    continue
                zf.write(item, arcname=item.relative_to(src).as_posix())
        return out

    def scaffold_widget(
        self,
        target_dir: Path | str,
        package_id: str,
        name: str,
        *,
        pure_qml: bool = True,
        anchor: AnchorZone = "top_right",
        author: str = "Community",
    ) -> Path:
        clean_id = str(package_id or "").strip().lower()
        if not _PKG_ID_RE.match(clean_id):
            raise WidgetPackageError(f"Invalid package_id '{clean_id}'")
        dest = Path(target_dir).expanduser().resolve()
        (dest / "qml").mkdir(parents=True, exist_ok=True)
        (dest / "assets").mkdir(parents=True, exist_ok=True)

        manifest = WidgetPackageManifest(
            api_version=WIDGET_API_VERSION,
            widget_id=f"ext_{clean_id.replace('-', '_')}",
            package_id=clean_id,
            name=name.strip() or clean_id,
            version="1.0.0",
            author=author,
            description=f"Custom Shapeless widget: {name.strip() or clean_id}",
            qml_entry="qml/Main.qml",
            default_anchor=anchor,
            slot_group=None,
            default_keybind="",
            expanded_size=(380, 220),
            compact_size=(320, 96),
            surface_size=(380, 220),
            service_entry="" if pure_qml else "backend:register_widget",
            icon="assets/icon.svg",
            permissions=("network",) if not pure_qml else (),
        )
        (dest / "widget.json").write_text(
            json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        (dest / "assets" / "icon.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            '<rect x="3" y="3" width="18" height="18" rx="4"/>'
            '<circle cx="12" cy="12" r="3"/></svg>\n',
            encoding="utf-8",
        )
        (dest / "qml" / "Main.qml").write_text(
            "// Custom Shapeless External Widget (pure ASCII, inherits all styles & themes)\n"
            "import QtQuick\n"
            "import QtQuick.Layouts\n"
            "import \"file://" + str(AppPaths.UI_DIR) + "\"\n"
            "\n"
            "Item {\n"
            "    id: root\n"
            "    width: 380\n"
            "    height: 220\n"
            "    implicitWidth: 380\n"
            "    implicitHeight: 220\n"
            "\n"
            "    readonly property color accentColor: (typeof ThemeTokens !== \"undefined\" && ThemeTokens)\n"
            "                                         ? ThemeTokens.accentColor : \"#e8c02e\"\n"
            "\n"
            "    RefractivePanel {\n"
            "        id: glassPanel\n"
            "        anchors.fill: parent\n"
            f'        widgetId: "{manifest.widget_id}"\n'
            "        primaryRect: Qt.rect(0, 0, parent.width, parent.height)\n"
            "\n"
            "        ColumnLayout {\n"
            "            anchors.fill: parent\n"
            "            anchors.margins: 16\n"
            "            spacing: 10\n"
            "\n"
            "            RowLayout {\n"
            "                Layout.fillWidth: true\n"
            "                spacing: 8\n"
            "                TopLeftSlotPager {\n"
            "                    slots: []\n"
            "                    accentColor: root.accentColor\n"
            "                }\n"
            "                Text {\n"
            "                    Layout.fillWidth: true\n"
            f'                    text: "{manifest.name}"\n'
            "                    color: \"#F8FAFC\"\n"
            "                    font.pixelSize: 14\n"
            "                    font.bold: true\n"
            "                    elide: Text.ElideRight\n"
            "                }\n"
            "            }\n"
            "\n"
            "            GlassSurface {\n"
            "                Layout.fillWidth: true\n"
            "                Layout.fillHeight: true\n"
            "                radius: 12\n"
            "                variant: \"card\"\n"
            "\n"
            "                Text {\n"
            "                    anchors.centerIn: parent\n"
            "                    text: \"Ready to customize!\"\n"
            "                    color: \"#CBD5E1\"\n"
            "                    font.pixelSize: 12\n"
            "                }\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        if not pure_qml:
            (dest / "backend").mkdir(parents=True, exist_ok=True)
            (dest / "backend" / "__init__.py").write_text(
                '"""Custom widget backend service."""\n'
                "from __future__ import annotations\n\n"
                "from pathlib import Path\n"
                "from core.daemon.plugin_api import BaseWidgetService, WidgetPlugin\n\n\n"
                "class CustomWidgetService(BaseWidgetService):\n"
                "    async def start(self) -> None:\n"
                "        return None\n\n"
                "    async def stop(self) -> None:\n"
                "        return None\n\n\n"
                "def register_widget(daemon) -> WidgetPlugin:\n"
                "    pkg_root = Path(__file__).resolve().parents[1]\n"
                "    async def _factory(d):\n"
                f'        return CustomWidgetService("{manifest.widget_id}", d)\n'
                "    return WidgetPlugin(\n"
                f'        widget_id="{manifest.widget_id}",\n'
                f'        display_name="{manifest.name}",\n'
                f'        anchor="{manifest.default_anchor}",\n'
                "        slot_group=None,\n"
                '        default_keybind="",\n'
                '        qml_entry=pkg_root / "qml" / "Main.qml",\n'
                "        create_service=_factory,\n"
                "        expanded_size=(380, 220),\n"
                "        compact_size=(320, 96),\n"
                "        surface_size=(380, 220),\n"
                "    )\n",
                encoding="utf-8",
            )
        return dest

    def pack_official_optional_widget(self, widget_id: str, output_dir: Path | str) -> Path:
        """Package a first-party optional widget from src/ into a distributable `.shapeless-widget`."""
        meta = OPTIONAL_OFFICIAL_WIDGETS.get(widget_id)
        if meta is None:
            raise WidgetPackageError(f"Unknown optional official widget '{widget_id}'")
        src_folder = AppPaths.SRC_DIR / meta["src_rel"]
        if not src_folder.is_dir():
            raise WidgetPackageError(f"Source directory missing: {src_folder}")
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="shapeless_pack_official_") as td:
            staging = Path(td) / meta["package_id"]
            backend_dst = staging / "backend"
            shutil.copytree(
                src_folder,
                backend_dst,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
            qml_src = backend_dst / meta["qml_file"]
            if not qml_src.is_file():
                raise WidgetPackageError(f"QML entry missing: {qml_src}")

            # Rewrite relative core/ui import inside staged QML so it resolves via engine importPath
            for qml_f in backend_dst.rglob("*.qml"):
                txt = qml_f.read_text(encoding="utf-8")
                txt = txt.replace('import "../../core/ui"', 'import "core/ui"').replace(
                    'import "../../core/ui/"', 'import "core/ui"'
                )
                qml_f.write_text(txt, encoding="utf-8")

            icon_src = AppPaths.ICONS_DIR / f"{meta['icon_name']}.svg"
            icon_rel = ""
            if icon_src.is_file():
                (staging / "assets").mkdir(parents=True, exist_ok=True)
                shutil.copy2(icon_src, staging / "assets" / "icon.svg")
                icon_rel = "assets/icon.svg"

            manifest = WidgetPackageManifest(
                api_version=WIDGET_API_VERSION,
                widget_id=widget_id,
                package_id=meta["package_id"],
                name=meta["name"],
                version="1.2.0",
                author="Shapeless",
                description=meta["description"],
                qml_entry=f"backend/{meta['qml_file']}",
                default_anchor=meta["default_anchor"],
                slot_group=meta["slot_group"],
                default_keybind=meta["default_keybind"],
                expanded_size=tuple(meta["expanded_size"]),
                compact_size=tuple(meta["compact_size"]),
                surface_size=tuple(meta["surface_size"]),
                service_entry="backend:register_widget",
                icon=icon_rel,
                python_deps=tuple(meta.get("python_deps", ())),
                permissions=("network", "secrets_vault"),
                api_setup_schema=tuple(meta.get("api_setup_schema", ())),
            )
            (staging / "widget.json").write_text(
                json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8"
            )
            return self.pack_directory(staging, out_root)

