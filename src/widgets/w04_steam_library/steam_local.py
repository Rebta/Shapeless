"""Pure-Python Valve VDF/ACF parser and local Steam library reader.

Reads ``~/.local/share/Steam`` (falling back to ``~/.steam/steam``) without
requiring external dependencies or a Steam Web API key:
- ``steamapps/libraryfolders.vdf`` (multi-drive library discovery)
- ``steamapps/appmanifest_*.acf`` (installed app metadata)
- ``userdata/<id>/config/localconfig.vdf`` (LastPlayed, Playtime)
- ``appcache/librarycache/<appid>_header.jpg`` (local capsule art)
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def format_playtime(minutes: int) -> str:
    """Format total playtime minutes into a compact ASCII string."""
    mins = max(0, int(minutes))
    if mins == 0:
        return "0m"
    if mins < 60:
        return f"{mins}m"
    hours = mins / 60.0
    if hours >= 100:
        return f"{int(round(hours))}h"
    return f"{hours:.1f}h"


def format_last_played(ts: int, now: float | None = None) -> str:
    """Format a Unix epoch LastPlayed timestamp into a short ASCII label."""
    if ts <= 0:
        return "Never"
    ref = now if now is not None else time.time()
    delta = max(0, int(ref - ts))
    if delta < 3600:
        mins = max(1, delta // 60)
        return f"{mins}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    if days == 1:
        return "Yesterday"
    if days < 30:
        return f"{days}d ago"
    months = days // 30
    return f"{months}mo ago"


def _tokenize_vdf(text: str) -> list[str]:
    """Tokenize Valve KeyValue (VDF/ACF) text into strings and brace markers."""
    tokens: list[str] = []
    n = len(text)
    i = 0
    if text.startswith("\ufeff"):
        i = 1

    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        # Line comment // ...
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch in "{}":
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    elif nxt == "r":
                        buf.append("\r")
                    else:
                        buf.append(nxt)
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                buf.append(c)
                i += 1
            tokens.append("".join(buf))
            continue

        # Unquoted token fallback
        start = i
        while i < n and text[i] not in ' \t\r\n{}"':
            if text[i] == "/" and i + 1 < n and text[i + 1] == "/":
                break
            i += 1
        tokens.append(text[start:i])

    return tokens


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve VDF/ACF text into a nested Python dictionary."""
    if not text or not text.strip():
        return {}
    tokens = _tokenize_vdf(text)
    idx = 0
    n = len(tokens)

    def _parse_block() -> dict[str, Any]:
        nonlocal idx
        result: dict[str, Any] = {}
        while idx < n:
            tok = tokens[idx]
            if tok == "}":
                idx += 1
                return result
            if tok == "{":
                idx += 1
                continue
            key = tok
            idx += 1
            if idx >= n:
                break
            nxt = tokens[idx]
            if nxt == "{":
                idx += 1
                sub = _parse_block()
                existing = result.get(key)
                if isinstance(existing, dict):
                    existing.update(sub)
                else:
                    result[key] = sub
            elif nxt == "}":
                # Key without value before block end; leave empty
                result[key] = ""
            else:
                result[key] = nxt
                idx += 1
        return result

    return _parse_block()


def get_ci(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """Case-insensitive nested lookup inside a parsed VDF dictionary."""
    cur: Any = mapping
    for key in keys:
        if not isinstance(cur, dict):
            return default
        if key in cur:
            cur = cur[key]
            continue
        target = key.lower()
        matched = None
        for k, v in cur.items():
            if str(k).lower() == target:
                matched = v
                break
        if matched is None:
            return default
        cur = matched
    return cur


@dataclass
class SteamGame:
    """Normalized installed/recent Steam game entry."""

    appid: str
    name: str
    install_dir: str = ""
    library_path: str = ""
    size_on_disk: int = 0
    state_flags: int = 0
    last_played: int = 0
    playtime_minutes: int = 0
    playtime_2wks_minutes: int = 0
    capsule_path: str = ""
    installed: bool = True

    @property
    def capsule_url(self) -> str:
        if not self.capsule_path:
            return ""
        if self.capsule_path.startswith(("file://", "http://", "https://")):
            return self.capsule_path
        return Path(self.capsule_path).resolve().as_uri()

    def to_dict(self, now: float | None = None) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "name": self.name,
            "install_dir": self.install_dir,
            "library_path": self.library_path,
            "size_on_disk": self.size_on_disk,
            "state_flags": self.state_flags,
            "last_played": self.last_played,
            "last_played_text": format_last_played(self.last_played, now=now),
            "playtime_minutes": self.playtime_minutes,
            "playtime_2wks_minutes": self.playtime_2wks_minutes,
            "playtime_text": format_playtime(self.playtime_minutes),
            "capsule_path": self.capsule_path,
            "capsule_url": self.capsule_url,
            "installed": self.installed,
        }


@dataclass
class SteamLocalSnapshot:
    """Combined snapshot of discovered Steam roots, libraries, and games."""

    steam_roots: list[Path] = field(default_factory=list)
    library_folders: list[Path] = field(default_factory=list)
    games: list[SteamGame] = field(default_factory=list)


class SteamLocalLibrary:
    """Reads local Steam VDF/ACF files and launches Steam URIs."""

    def __init__(
        self,
        steam_root: Path | str | None = None,
        candidate_roots: list[Path | str] | None = None,
        launcher: Callable[[list[str]], Any] | None = None,
    ) -> None:
        self._explicit_root: Path | None = (
            Path(steam_root).expanduser() if steam_root is not None else None
        )
        self._candidate_roots: list[Path] | None = (
            [Path(p).expanduser() for p in candidate_roots]
            if candidate_roots is not None
            else None
        )
        self._launcher = launcher

    def resolve_steam_roots(self) -> list[Path]:
        """Return existing Steam root directories in priority order."""
        if self._explicit_root is not None:
            return [self._explicit_root] if self._explicit_root.exists() else []

        candidates = self._candidate_roots or [
            Path.home() / ".local" / "share" / "Steam",
            Path.home() / ".steam" / "steam",
        ]
        resolved: list[Path] = []
        seen: set[Path] = set()
        for cand in candidates:
            if not cand.exists():
                continue
            try:
                real = cand.resolve()
            except OSError:
                real = cand
            if real not in seen:
                seen.add(real)
                resolved.append(cand)
        return resolved

    def discover_library_folders(self, steam_roots: list[Path] | None = None) -> list[Path]:
        """Discover all Steam library folder paths from ``libraryfolders.vdf``."""
        roots = steam_roots if steam_roots is not None else self.resolve_steam_roots()
        libraries: list[Path] = []
        seen: set[Path] = set()

        def _add_lib(path: Path) -> None:
            try:
                norm = path.expanduser().resolve()
            except OSError:
                norm = path.expanduser()
            if norm not in seen and path.exists():
                seen.add(norm)
                libraries.append(path)

        for root in roots:
            if (root / "steamapps").exists():
                _add_lib(root)
            vdf_path = root / "steamapps" / "libraryfolders.vdf"
            if not vdf_path.exists():
                continue
            try:
                parsed = parse_vdf(vdf_path.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                logger.warning("Failed reading %s: %s", vdf_path, exc)
                continue

            lf_section = get_ci(parsed, "libraryfolders", default=parsed)
            if not isinstance(lf_section, dict):
                continue

            for key, val in lf_section.items():
                if isinstance(val, dict):
                    raw_path = get_ci(val, "path", default="")
                    if isinstance(raw_path, str) and raw_path.strip():
                        _add_lib(Path(raw_path.strip()))
                elif isinstance(val, str) and str(key).isdigit() and val.strip():
                    _add_lib(Path(val.strip()))

        return libraries

    def _find_capsule_art(self, appid: str, steam_roots: list[Path]) -> str:
        """Locate best local Steam cover art (flat or nested hash cache) with CDN fallback."""
        image_exts = {".jpg", ".jpeg", ".png", ".webp"}
        preferred_names = (
            "library_header",
            "header",
            "capsule_616x353",
            "library_hero",
            "library_capsule",
            "library_600x900",
        )

        def _score_candidate(path: Path) -> tuple[int, int, str]:
            stem = path.stem.lower()
            # Skip blurred heroes, transparent logos, and tiny square icons
            if "blur" in stem or "logo" in stem or stem == "icon":
                return (99, 0, stem)
            for idx, pref in enumerate(preferred_names):
                if stem == pref or stem.endswith(f"_{pref}") or stem.startswith(pref):
                    return (idx, 0, stem)
            return (50, 0, stem)

        best_path: Path | None = None
        best_rank: tuple[int, int, str] | None = None

        for root in steam_roots:
            cache_dir = root / "appcache" / "librarycache"
            if not cache_dir.exists():
                continue

            # 1. Legacy flat cache files directly in librarycache/
            flat_candidates = [
                cache_dir / f"{appid}_library_header.jpg",
                cache_dir / f"{appid}_header.jpg",
                cache_dir / f"{appid}_library_hero.jpg",
                cache_dir / f"{appid}_library_600x900.jpg",
                cache_dir / f"{appid}_library_capsule.jpg",
            ]
            for img in flat_candidates:
                if img.is_file():
                    rank = _score_candidate(img)
                    if best_rank is None or rank < best_rank:
                        best_rank = rank
                        best_path = img

            # 2. Modern Steam cache layout: librarycache/<appid>/<sha1-hash>/library_header.jpg
            app_dir = cache_dir / str(appid)
            if app_dir.is_dir():
                try:
                    for img in app_dir.rglob("*"):
                        if not img.is_file() or img.suffix.lower() not in image_exts:
                            continue
                        rank = _score_candidate(img)
                        if rank[0] >= 99:
                            continue
                        if best_rank is None or rank < best_rank:
                            best_rank = rank
                            best_path = img
                except OSError:
                    continue

            if best_path is not None and best_rank is not None and best_rank[0] <= 1:
                return str(best_path)

        if best_path is not None:
            return str(best_path)

        # 3. Online Steam CDN fallback when local cache has not downloaded art yet
        clean_id = str(appid or "").strip()
        if clean_id.isdigit():
            return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{clean_id}/header.jpg"
        return ""

    def parse_app_manifests(
        self,
        library_folders: list[Path] | None = None,
        steam_roots: list[Path] | None = None,
    ) -> dict[str, SteamGame]:
        """Parse all ``appmanifest_*.acf`` files across discovered library drives."""
        roots = steam_roots if steam_roots is not None else self.resolve_steam_roots()
        libs = (
            library_folders
            if library_folders is not None
            else self.discover_library_folders(roots)
        )
        games: dict[str, SteamGame] = {}

        for lib in libs:
            steamapps = lib / "steamapps"
            if not steamapps.is_dir():
                continue
            for acf_path in sorted(steamapps.glob("appmanifest_*.acf")):
                try:
                    raw = acf_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                parsed = parse_vdf(raw)
                app_state = get_ci(parsed, "AppState", default=parsed)
                if not isinstance(app_state, dict):
                    continue

                stem_id = acf_path.stem.removeprefix("appmanifest_")
                appid = str(get_ci(app_state, "appid", default="") or stem_id).strip()
                if not appid or not appid.isdigit():
                    continue

                install_dir = str(get_ci(app_state, "installdir", default="") or "").strip()
                raw_name = str(get_ci(app_state, "name", default="") or "").strip()
                name = raw_name or install_dir or f"App {appid}"
                size_on_disk = _safe_int(get_ci(app_state, "SizeOnDisk", default=0))
                state_flags = _safe_int(get_ci(app_state, "StateFlags", default=4), default=4)
                acf_last_played = _safe_int(get_ci(app_state, "LastPlayed", default=0))

                capsule_path = self._find_capsule_art(appid, roots)
                games[appid] = SteamGame(
                    appid=appid,
                    name=name,
                    install_dir=install_dir,
                    library_path=str(lib),
                    size_on_disk=size_on_disk,
                    state_flags=state_flags,
                    last_played=acf_last_played,
                    capsule_path=capsule_path,
                    installed=True,
                )

        return games

    def parse_localconfig(
        self, steam_roots: list[Path] | None = None
    ) -> dict[str, dict[str, int]]:
        """Extract ``LastPlayed`` and ``Playtime`` per appid from ``localconfig.vdf``."""
        roots = steam_roots if steam_roots is not None else self.resolve_steam_roots()
        stats: dict[str, dict[str, int]] = {}

        config_files: list[Path] = []
        for root in roots:
            userdata = root / "userdata"
            if not userdata.is_dir():
                continue
            for account_dir in userdata.iterdir():
                if not account_dir.is_dir():
                    continue
                lc = account_dir / "config" / "localconfig.vdf"
                if lc.is_file():
                    config_files.append(lc)

        # Process oldest first so newest modified account wins on ties, while keeping max timestamps
        config_files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0)

        for lc_path in config_files:
            try:
                raw = lc_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            parsed = parse_vdf(raw)
            apps_node = get_ci(
                parsed,
                "UserLocalConfigStore",
                "Software",
                "Valve",
                "Steam",
                "apps",
                default={},
            )
            if not isinstance(apps_node, dict):
                continue

            for appid_key, app_data in apps_node.items():
                appid = str(appid_key).strip()
                if not appid.isdigit() or not isinstance(app_data, dict):
                    continue
                last_played = _safe_int(get_ci(app_data, "LastPlayed", default=0))
                playtime = _safe_int(get_ci(app_data, "Playtime", default=0))
                playtime_2wks = _safe_int(get_ci(app_data, "Playtime2wks", default=0))

                prev = stats.get(appid)
                if prev is None:
                    stats[appid] = {
                        "last_played": last_played,
                        "playtime": playtime,
                        "playtime_2wks": playtime_2wks,
                    }
                else:
                    prev["last_played"] = max(prev["last_played"], last_played)
                    prev["playtime"] = max(prev["playtime"], playtime)
                    prev["playtime_2wks"] = max(prev["playtime_2wks"], playtime_2wks)

        return stats

    def load_snapshot(self) -> SteamLocalSnapshot:
        """Load complete local Steam state (roots, libraries, merged games)."""
        roots = self.resolve_steam_roots()
        libraries = self.discover_library_folders(roots)
        manifest_games = self.parse_app_manifests(libraries, roots)
        lc_stats = self.parse_localconfig(roots)

        for appid, game in manifest_games.items():
            lc = lc_stats.get(appid)
            if lc is not None:
                game.last_played = max(game.last_played, lc["last_played"])
                game.playtime_minutes = max(game.playtime_minutes, lc["playtime"])
                game.playtime_2wks_minutes = max(
                    game.playtime_2wks_minutes, lc["playtime_2wks"]
                )

        sorted_games = sorted(
            manifest_games.values(),
            key=lambda g: (-g.last_played, -g.playtime_minutes, g.name.lower()),
        )
        return SteamLocalSnapshot(
            steam_roots=roots,
            library_folders=libraries,
            games=sorted_games,
        )

    def get_installed_games(self) -> list[SteamGame]:
        return self.load_snapshot().games

    def get_top_recent_games(self, limit: int = 3) -> list[SteamGame]:
        return self.load_snapshot().games[: max(0, int(limit))]

    def get_watch_paths(self) -> list[Path]:
        """Return paths whose mtime indicates local library or playtime updates."""
        roots = self.resolve_steam_roots()
        paths: list[Path] = []
        for root in roots:
            userdata = root / "userdata"
            if userdata.is_dir():
                for acc in userdata.iterdir():
                    lc = acc / "config" / "localconfig.vdf"
                    if lc.is_file():
                        paths.append(lc)
            lf = root / "steamapps" / "libraryfolders.vdf"
            if lf.is_file():
                paths.append(lf)
        for lib in self.discover_library_folders(roots):
            sa = lib / "steamapps"
            if sa.is_dir():
                paths.append(sa)
        return paths

    def _spawn_uri(self, uri: str, prefer_steam_bin: bool = True) -> bool:
        if self._launcher is not None:
            cmd = ["steam", uri] if prefer_steam_bin else ["xdg-open", uri]
            self._launcher(cmd)
            return True

        if prefer_steam_bin and shutil.which("steam"):
            cmd = ["steam", uri]
        elif shutil.which("xdg-open"):
            cmd = ["xdg-open", uri]
        else:
            logger.warning("Neither steam nor xdg-open found in PATH to launch %s", uri)
            return False

        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy(),
            )
            return True
        except OSError as exc:
            logger.warning("Failed launching Steam URI %s: %s", uri, exc)
            return False

    def launch_game(self, appid: str | int) -> bool:
        """Launch an installed game via ``steam steam://rungameid/<appid>``."""
        clean = str(appid).strip()
        if not clean.isdigit():
            return False
        return self._spawn_uri(f"steam://rungameid/{clean}", prefer_steam_bin=True)

    def open_workshop(self, appid: str | int) -> bool:
        """Open Steam Workshop page for ``appid``."""
        clean = str(appid).strip()
        if not clean.isdigit():
            return False
        return self._spawn_uri(f"steam://url/SteamWorkshopPage/{clean}", prefer_steam_bin=False)

    def open_store_page(self, appid: str | int) -> bool:
        """Open Steam Store page for ``appid``."""
        clean = str(appid).strip()
        if not clean.isdigit():
            return False
        return self._spawn_uri(f"steam://store/{clean}", prefer_steam_bin=False)
