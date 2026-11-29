"""Two-tier custom theme manager for Shapeless.

Supports:
  - Tier A (kind="resource", `.shapeless-theme`): No-code token + asset themes built from
    Shapeless's native styles, colors, radii, optical/neumorphic sliders, fonts, and textures.
  - Tier B (kind="code", `.shapeless-theme-pack`): Full custom GLSL fragment shaders (`.frag`
    compiled to `.qsb` via Qt6 `qsb` or shipped precompiled) + optional QML chrome overlays
    (`PanelChrome.qml` / `SurfaceChrome.qml`) with automatic fallback to `base_style`.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import AppPaths

logger = logging.getLogger(__name__)

THEME_API_VERSION: int = 1
_THEME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_VALID_BASE_STYLES: frozenset[str] = frozenset({"glassy", "matte_frost", "obsidian_flat", "tactile_soft"})


class ThemeError(ValueError):
    """Raised when a custom theme manifest or archive is invalid."""


@dataclass(frozen=True)
class CustomThemeManifest:
    """Validated theme.json manifest for Tier A (resource) and Tier B (code) themes."""

    api_version: int
    theme_id: str
    name: str
    kind: str  # "resource" | "code"
    base_style: str  # "glassy" | "matte_frost" | "obsidian_flat" | "tactile_soft"
    version: str = "1.0.0"
    author: str = "User"
    description: str = ""
    tokens: dict[str, Any] = field(default_factory=dict)
    shaders: dict[str, str] = field(default_factory=dict)
    chrome: dict[str, str] = field(default_factory=dict)
    overlay_image: str = ""
    overlay_opacity: float = 0.0
    font_family: str = ""
    preview: str = ""
    trusted: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "CustomThemeManifest":
        if not isinstance(raw, dict):
            raise ThemeError("theme.json must be a JSON object")
        api_ver = int(raw.get("api_version", 0) or 0)
        if api_ver != THEME_API_VERSION:
            raise ThemeError(f"Unsupported theme api_version={api_ver}; expected {THEME_API_VERSION}")
        tid = str(raw.get("id") or raw.get("theme_id") or "").strip().lower()
        if not _THEME_ID_RE.match(tid) or tid in _VALID_BASE_STYLES:
            raise ThemeError(f"Invalid custom theme id '{tid}'")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ThemeError("theme.json requires a non-empty 'name'")
        kind = str(raw.get("kind") or "resource").strip().lower()
        if kind not in ("resource", "code"):
            kind = "resource"
        base_style = str(raw.get("base_style") or "glassy").strip().lower()
        if base_style not in _VALID_BASE_STYLES:
            base_style = "glassy"

        def _safe_rel(val: Any) -> str:
            s = str(val or "").strip()
            if not s:
                return ""
            p = Path(s)
            if p.is_absolute() or ".." in p.parts:
                raise ThemeError(f"Unsafe relative path in theme.json: {s}")
            return s

        raw_shaders = raw.get("shaders") if isinstance(raw.get("shaders"), dict) else {}
        shaders = {
            k: _safe_rel(v)
            for k, v in raw_shaders.items()
            if k in ("panel_frag", "panel_qsb", "surface_frag", "surface_qsb") and _safe_rel(v)
        }
        raw_chrome = raw.get("chrome") if isinstance(raw.get("chrome"), dict) else {}
        chrome = {
            k: _safe_rel(v)
            for k, v in raw_chrome.items()
            if k in ("panel_qml", "surface_qml") and _safe_rel(v)
        }

        try:
            ov_op = max(0.0, min(1.0, float(raw.get("overlay_opacity", 0.0) or 0.0)))
        except (TypeError, ValueError):
            ov_op = 0.0

        return cls(
            api_version=api_ver,
            theme_id=tid,
            name=name,
            kind=kind,
            base_style=base_style,
            version=str(raw.get("version") or "1.0.0").strip(),
            author=str(raw.get("author") or "User").strip(),
            description=str(raw.get("description") or "").strip(),
            tokens=dict(raw.get("tokens") or {}) if isinstance(raw.get("tokens"), dict) else {},
            shaders=shaders,
            chrome=chrome,
            overlay_image=_safe_rel(raw.get("overlay_image")),
            overlay_opacity=round(ov_op, 2),
            font_family=str(raw.get("font_family") or "").strip()[:80],
            preview=_safe_rel(raw.get("preview")),
            trusted=bool(raw.get("trusted", kind == "resource")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "id": self.theme_id,
            "name": self.name,
            "kind": self.kind,
            "base_style": self.base_style,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "tokens": dict(self.tokens),
            "shaders": dict(self.shaders),
            "chrome": dict(self.chrome),
            "overlay_image": self.overlay_image,
            "overlay_opacity": self.overlay_opacity,
            "font_family": self.font_family,
            "preview": self.preview,
            "trusted": self.trusted,
        }


@dataclass(frozen=True)
class InstalledTheme:
    """Resolved installed custom theme on disk with absolute asset/shader URLs."""

    manifest: CustomThemeManifest
    install_dir: Path

    def _resolve_url(self, rel_path: str) -> str:
        if not rel_path:
            return ""
        candidate = (self.install_dir / rel_path).resolve()
        if candidate.is_file():
            return f"file://{candidate}"
        return ""

    def runtime_overrides(self) -> dict[str, Any]:
        m = self.manifest
        allow_code = (m.kind == "code" and m.trusted)
        panel_qsb = self._resolve_url(m.shaders.get("panel_qsb", "")) if allow_code else ""
        surface_qsb = self._resolve_url(m.shaders.get("surface_qsb", "")) if allow_code else ""
        panel_chrome = self._resolve_url(m.chrome.get("panel_qml", "")) if allow_code else ""
        surface_chrome = self._resolve_url(m.chrome.get("surface_qml", "")) if allow_code else ""
        overlay_url = self._resolve_url(m.overlay_image)
        return {
            "custom_theme_id": m.theme_id,
            "custom_panel_shader_url": panel_qsb,
            "custom_surface_shader_url": surface_qsb,
            "custom_panel_chrome_url": panel_chrome,
            "custom_surface_chrome_url": surface_chrome,
            "custom_overlay_image_url": overlay_url,
            "custom_overlay_opacity": m.overlay_opacity if overlay_url else 0.0,
        }

    def to_ui_dict(self) -> dict[str, Any]:
        d = self.manifest.to_dict()
        d["install_dir"] = str(self.install_dir)
        d["preview_url"] = self._resolve_url(self.manifest.preview)
        d["has_custom_shaders"] = bool(self.manifest.shaders)
        d["has_custom_chrome"] = bool(self.manifest.chrome)
        return d


def _find_qsb_binary() -> str | None:
    for cand in ("qsb", "qsb-qt6", "/usr/lib/qt6/bin/qsb", "/usr/lib64/qt6/bin/qsb"):
        found = shutil.which(cand)
        if found:
            return found
        if Path(cand).is_file():
            return cand
    return None


def _compile_frag_to_qsb(frag_path: Path, out_qsb: Path) -> bool:
    qsb = _find_qsb_binary()
    if not qsb or not frag_path.is_file():
        return False
    try:
        subprocess.run(
            [qsb, "--glsl", "100es,120,150", "--hlsl", "50", "--msl", "12", "-o", str(out_qsb), str(frag_path)],
            check=True,
            capture_output=True,
            timeout=15.0,
        )
        return out_qsb.is_file()
    except Exception as exc:
        logger.warning("Failed compiling custom shader %s: %s", frag_path.name, exc)
        return False


class ThemeRegistry:
    """Manages user-created Tier A resource themes and imported Tier B code theme packs."""

    def __init__(self, themes_root: Path | None = None) -> None:
        self.themes_root: Path = (themes_root or AppPaths.user_themes_dir()).expanduser()

    def list_themes(self) -> list[InstalledTheme]:
        if not self.themes_root.exists():
            return []
        found: list[InstalledTheme] = []
        for child in sorted(self.themes_root.iterdir()):
            mf = child / "theme.json"
            if not child.is_dir() or not mf.is_file():
                continue
            try:
                raw = json.loads(mf.read_text(encoding="utf-8"))
                manifest = CustomThemeManifest.from_dict(raw)
                found.append(InstalledTheme(manifest=manifest, install_dir=child.resolve()))
            except Exception as exc:
                logger.warning("Skipping invalid theme '%s': %s", child.name, exc)
        return found

    def get_theme(self, theme_id: str) -> InstalledTheme | None:
        clean = str(theme_id or "").strip().lower()
        if not clean:
            return None
        for t in self.list_themes():
            if t.manifest.theme_id == clean:
                return t
        return None

    def save_resource_theme(
        self,
        *,
        theme_id: str,
        name: str,
        base_style: str,
        tokens: dict[str, Any],
        description: str = "",
        author: str = "User",
        overlay_image_src: Path | str | None = None,
        overlay_opacity: float = 0.0,
        font_family: str = "",
    ) -> InstalledTheme:
        """Create or update a Tier A resource theme from current/custom appearance tokens."""
        clean_id = re.sub(r"[^a-z0-9_-]+", "_", str(theme_id or name).strip().lower()).strip("_")[:48]
        if len(clean_id) < 2 or clean_id in _VALID_BASE_STYLES:
            clean_id = f"custom_{clean_id or 'theme'}"

        self.themes_root.mkdir(parents=True, exist_ok=True)
        dest = (self.themes_root / clean_id).resolve()
        dest.mkdir(parents=True, exist_ok=True)

        overlay_rel = ""
        if overlay_image_src:
            src_img = Path(overlay_image_src).expanduser().resolve()
            if src_img.is_file():
                assets_dir = dest / "assets"
                assets_dir.mkdir(parents=True, exist_ok=True)
                target_img = assets_dir / f"overlay{src_img.suffix.lower() or '.png'}"
                shutil.copy2(src_img, target_img)
                overlay_rel = f"assets/{target_img.name}"

        manifest = CustomThemeManifest(
            api_version=THEME_API_VERSION,
            theme_id=clean_id,
            name=name.strip() or clean_id,
            kind="resource",
            base_style=base_style if base_style in _VALID_BASE_STYLES else "glassy",
            version="1.0.0",
            author=author.strip() or "User",
            description=description.strip(),
            tokens=dict(tokens),
            overlay_image=overlay_rel,
            overlay_opacity=round(max(0.0, min(1.0, float(overlay_opacity))), 2),
            font_family=font_family.strip(),
            trusted=True,
        )
        (dest / "theme.json").write_text(
            json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        return InstalledTheme(manifest=manifest, install_dir=dest)

    def delete_theme(self, theme_id: str) -> bool:
        clean = str(theme_id or "").strip().lower()
        if not _THEME_ID_RE.match(clean):
            return False
        target = (self.themes_root / clean).resolve()
        if target.is_dir():
            shutil.rmtree(target)
            return True
        return False

    def set_code_theme_trusted(self, theme_id: str, trusted: bool) -> InstalledTheme | None:
        installed = self.get_theme(theme_id)
        if installed is None:
            return None
        data = installed.manifest.to_dict()
        data["trusted"] = bool(trusted)
        (installed.install_dir / "theme.json").write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8"
        )
        return self.get_theme(theme_id)

    def export_theme(self, theme_id: str, output_path: Path | str) -> Path:
        installed = self.get_theme(theme_id)
        if installed is None:
            raise ThemeError(f"Theme not found: {theme_id}")
        ext = ".shapeless-theme-pack" if installed.manifest.kind == "code" else ".shapeless-theme"
        out = Path(output_path).expanduser().resolve()
        if out.is_dir() or not out.name.endswith((".shapeless-theme", ".shapeless-theme-pack", ".zip")):
            out = out / f"{installed.manifest.theme_id}-{installed.manifest.version}{ext}"
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(installed.install_dir.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=item.relative_to(installed.install_dir).as_posix())
        return out

    def import_theme(self, archive_path: Path | str, *, trust_code: bool = False) -> InstalledTheme:
        src = Path(archive_path).expanduser().resolve()
        if not src.is_file():
            raise ThemeError(f"Theme archive not found: {src}")
        with tempfile.TemporaryDirectory(prefix="shapeless_theme_") as td:
            extract_dir = Path(td) / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(src, "r") as zf:
                for member in zf.infolist():
                    mp = Path(member.filename)
                    if mp.is_absolute() or ".." in mp.parts:
                        raise ThemeError(f"Unsafe path in theme archive: {member.filename}")
                    target = (extract_dir / mp).resolve()
                    if not str(target).startswith(str(extract_dir.resolve())):
                        raise ThemeError(f"Zip-slip attempt blocked: {member.filename}")
                zf.extractall(extract_dir)

            root = extract_dir
            if not (root / "theme.json").is_file():
                subs = [d for d in extract_dir.iterdir() if d.is_dir() and (d / "theme.json").is_file()]
                if len(subs) == 1:
                    root = subs[0]
            mf = root / "theme.json"
            if not mf.is_file():
                raise ThemeError("Missing theme.json inside theme archive")
            raw = json.loads(mf.read_text(encoding="utf-8"))
            manifest = CustomThemeManifest.from_dict(raw)

            # Enforce pure ASCII on any bundled QML chrome files
            for qml_f in sorted(root.rglob("*.qml")):
                txt = qml_f.read_text(encoding="utf-8")
                for idx, ch in enumerate(txt):
                    if ord(ch) > 127:
                        raise ThemeError(f"Non-ASCII U+{ord(ch):04X} at {idx} in {qml_f.name}")

            # Auto-compile .frag -> .qsb if a code theme only ships raw GLSL
            shaders = dict(manifest.shaders)
            if manifest.kind == "code":
                for kind_key in ("panel", "surface"):
                    frag_rel = shaders.get(f"{kind_key}_frag", "")
                    qsb_rel = shaders.get(f"{kind_key}_qsb", "")
                    if frag_rel and not qsb_rel:
                        frag_abs = root / frag_rel
                        qsb_abs = frag_abs.with_suffix(".frag.qsb")
                        if _compile_frag_to_qsb(frag_abs, qsb_abs):
                            shaders[f"{kind_key}_qsb"] = qsb_abs.relative_to(root).as_posix()

            data = manifest.to_dict()
            data["shaders"] = shaders
            data["trusted"] = True if manifest.kind == "resource" else bool(trust_code)
            mf.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            self.themes_root.mkdir(parents=True, exist_ok=True)
            dest = (self.themes_root / manifest.theme_id).resolve()
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(root, dest)
            return InstalledTheme(
                manifest=CustomThemeManifest.from_dict(data),
                install_dir=dest,
            )

    def scaffold_code_theme(
        self,
        target_dir: Path | str,
        theme_id: str,
        name: str,
        *,
        base_style: str = "glassy",
        author: str = "Artist",
    ) -> Path:
        """Generate a starter Tier B `.shapeless-theme-pack` directory with chrome overlay & manifest."""
        clean_id = str(theme_id or "").strip().lower()
        if not _THEME_ID_RE.match(clean_id) or clean_id in _VALID_BASE_STYLES:
            raise ThemeError(f"Invalid theme_id '{clean_id}'")
        dest = Path(target_dir).expanduser().resolve()
        (dest / "qml").mkdir(parents=True, exist_ok=True)
        (dest / "shaders").mkdir(parents=True, exist_ok=True)
        (dest / "assets").mkdir(parents=True, exist_ok=True)

        manifest = CustomThemeManifest(
            api_version=THEME_API_VERSION,
            theme_id=clean_id,
            name=name.strip() or clean_id,
            kind="code",
            base_style=base_style if base_style in _VALID_BASE_STYLES else "glassy",
            version="1.0.0",
            author=author,
            description=f"Custom code & shader theme pack: {name.strip() or clean_id}",
            tokens={
                "surface_color_hex": "#161422",
                "surface_opacity": 0.42,
                "accent_override_hex": "#d4af37",
                "wallpaper_radius_px": 6,
                "inner_radius_scale": 0.25,
                "bg_blur": 0.18,
            },
            chrome={"panel_qml": "qml/PanelChrome.qml"},
            trusted=False,
        )
        (dest / "theme.json").write_text(
            json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        (dest / "qml" / "PanelChrome.qml").write_text(
            "// Custom Panel Chrome Overlay (pure ASCII)\n"
            "import QtQuick\n\n"
            "Item {\n"
            "    id: chromeRoot\n"
            "    property rect primaryRect: Qt.rect(0, 0, width, height)\n"
            "    property real cornerRadius: 6\n"
            "    property color accentColor: \"#d4af37\"\n\n"
            "    Rectangle {\n"
            "        x: chromeRoot.primaryRect.x\n"
            "        y: chromeRoot.primaryRect.y\n"
            "        width: chromeRoot.primaryRect.width\n"
            "        height: chromeRoot.primaryRect.height\n"
            "        radius: chromeRoot.cornerRadius\n"
            "        color: \"transparent\"\n"
            "        border.width: 1.5\n"
            "        border.color: Qt.rgba(chromeRoot.accentColor.r, chromeRoot.accentColor.g, chromeRoot.accentColor.b, 0.55)\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        return dest

