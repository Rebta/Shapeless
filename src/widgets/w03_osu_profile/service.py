"""Widget 03 backend service & PySide6 QObject bridge for QML."""
from __future__ import annotations

import asyncio
import colorsys
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import yaml

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtGui import QColor

from core.daemon.plugin_api import BaseWidgetService
from widgets.w03_osu_profile.osu_client import (
    HttpRequester,
    OsuAccountBundle,
    OsuApiClient,
    OsuProfileStats,
)
from widgets.w03_osu_profile.osuskills_scraper import (
    HtmlFetcher,
    OsuSkillsData,
    OsuSkillsScraper,
    derive_default_skills,
)
from widgets.w03_osu_profile.preview_player import (
    DEFAULT_PREVIEW_VOLUME,
    BeatmapPreviewPlayer,
    PreviewBackend,
    clamp_volume,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

SPATIAL_W2_TRIGGER = "03_osu_profile:W2"


def profile_hue_to_qcolor(hue_deg: int | float) -> QColor:
    """Convert osu! profile_hue (0-359 deg) into a vibrant accent QColor."""
    h = (float(hue_deg) % 360.0) / 360.0
    r, g, b = colorsys.hls_to_rgb(h, 0.65, 0.90)
    return QColor(round(r * 255), round(g * 255), round(b * 255), 255)


def format_playtime(seconds: int) -> str:
    if seconds <= 0:
        return "0h"
    hours = seconds // 3600
    if hours >= 1:
        return f"{hours:,}h"
    mins = max(1, seconds // 60)
    return f"{mins}m"


def format_rank(rank: int) -> str:
    return f"#{rank:,}" if rank > 0 else "#--"


def country_code_to_flag_url(country_code: str) -> str:
    """Return the official osu! Twemoji SVG flag URL for a 2-letter ISO country code."""
    cc = (country_code or "").strip().upper()
    if len(cc) != 2 or not cc.isascii() or not cc.isalpha():
        return ""
    hex_parts = "-".join(f"{0x1F1E6 + (ord(ch) - ord('A')):x}" for ch in cc)
    return f"https://osu.ppy.sh/assets/images/flags/{hex_parts}.svg"


@dataclass(frozen=True, slots=True)
class LutrisOsuEntry:
    """Installed osu! entry discovered in the user's local Lutris library."""

    game_id: int
    name: str
    slug: str
    runner: str
    launch_cmd: list[str]
    exe_path: str = ""


def _read_lutris_game_exe(data_dir: Path, configpath: str) -> str:
    """Read ``game.exe`` from a Lutris game YAML config if present."""
    if not configpath:
        return ""
    candidates = (
        data_dir / "games" / f"{configpath}.yml",
        Path.home() / ".config" / "lutris" / "games" / f"{configpath}.yml",
    )
    for yml_path in candidates:
        if not yml_path.is_file():
            continue
        try:
            parsed = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                game_sec = parsed.get("game")
                if isinstance(game_sec, dict):
                    exe = str(game_sec.get("exe") or "").strip()
                    if exe:
                        return str(Path(exe).expanduser())
        except Exception:
            logger.debug("Failed reading Lutris game YAML %s", yml_path, exc_info=True)
    return ""


def find_lutris_osu_entry(
    *,
    lutris_data_dir: Path | str | None = None,
    lutris_binary: str | None = None,
) -> LutrisOsuEntry | None:
    """Return the installed Lutris osu! entry if Lutris + an osu! game are configured."""
    home = Path.home()
    candidates: list[tuple[list[str], Path]] = []

    if lutris_data_dir is not None:
        base_bin = lutris_binary or shutil.which("lutris") or "lutris"
        candidates.append(([base_bin], Path(lutris_data_dir).expanduser()))
    else:
        native_lutris = lutris_binary or shutil.which("lutris")
        if native_lutris:
            xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share")).expanduser()
            candidates.append(([native_lutris], xdg_data / "lutris"))

        flatpak = shutil.which("flatpak")
        fp_dir = home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris"
        if flatpak and (fp_dir / "pga.db").is_file():
            candidates.append(([flatpak, "run", "net.lutris.Lutris"], fp_dir))

    for launcher_prefix, data_dir in candidates:
        db_path = data_dir / "pga.db"
        if not db_path.is_file():
            continue
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.5)
            row = conn.execute(
                """
                SELECT id, name, slug, runner, configpath
                FROM games
                WHERE installed = 1
                  AND (
                      lower(slug) = 'osu'
                      OR lower(slug) LIKE 'osu-%'
                      OR lower(name) LIKE 'osu%'
                  )
                ORDER BY
                  CASE WHEN lower(COALESCE(runner, '')) = 'linux' THEN 0 ELSE 1 END,
                  CASE WHEN lower(COALESCE(slug, '')) = 'osu' THEN 0 ELSE 1 END,
                  id ASC
                LIMIT 1
                """
            ).fetchone()
            if not row:
                continue
            game_id = int(row[0])
            name = str(row[1] or "osu!")
            slug = str(row[2] or "osu")
            runner = str(row[3] or "").strip().lower()
            configpath = str(row[4] or "").strip()
            exe_path = _read_lutris_game_exe(data_dir, configpath)
            return LutrisOsuEntry(
                game_id=game_id,
                name=name,
                slug=slug,
                runner=runner,
                launch_cmd=[*launcher_prefix, f"lutris:rungameid/{game_id}"],
                exe_path=exe_path,
            )
        except Exception:
            logger.debug("Failed querying Lutris pga.db at %s", db_path, exc_info=True)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return None


def is_osu_running() -> bool:
    """Return True if an osu!lazer or osu!stable game process is currently active."""
    try:
        import psutil  # type: ignore[import-not-found]
    except Exception:
        return False

    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            name = str(proc.info.get("name") or "").lower()
            cmd = [str(part).lower() for part in (proc.info.get("cmdline") or [])]
            joined = " ".join(cmd)
            if "smart-widget" in joined or "lutris" in name or name.startswith("python"):
                continue
            if name in ("osu!", "osu-lazer", "osu!.exe", "osu.appimage"):
                return True
            if any(
                tok.endswith(("osu.appimage", "osu-lazer.appimage", "/osu!", "/osu-lazer", "osu!.exe"))
                for tok in cmd
            ):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def find_osu_lazer_command(configured_path: str = "") -> list[str] | None:
    """Locate the local osu!lazer binary, AppImage, or Flatpak command."""
    if configured_path:
        cfg_p = Path(configured_path).expanduser()
        if cfg_p.is_file() and os.access(cfg_p, os.X_OK):
            return [str(cfg_p)]

    for binary in ("osu-lazer", "osu!", "osu"):
        found = shutil.which(binary)
        if found:
            return [found]

    home = Path.home()
    candidate_files = (
        home / "Documents" / "osu.AppImage",
        home / "Documents" / "osu-lazer.AppImage",
        home / "Applications" / "osu.AppImage",
        home / "Applications" / "osu-lazer.AppImage",
        home / "Games" / "osu.AppImage",
        home / "Games" / "osu-lazer.AppImage",
        home / "Downloads" / "osu.AppImage",
        home / "Downloads" / "osu-lazer.AppImage",
        home / "osu.AppImage",
    )
    for cand in candidate_files:
        if cand.is_file() and os.access(cand, os.X_OK):
            return [str(cand)]

    for folder in (home / "Documents", home / "Applications", home / "Games", home / "Downloads"):
        if not folder.is_dir():
            continue
        try:
            for item in sorted(folder.iterdir()):
                low = item.name.lower()
                if "osu" in low and low.endswith(".appimage") and item.is_file() and os.access(item, os.X_OK):
                    return [str(item)]
        except OSError:
            continue

    flatpak = shutil.which("flatpak")
    if flatpak:
        try:
            res = subprocess.run(
                [flatpak, "info", "sh.ppy.osu"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
            if res.returncode == 0:
                return [flatpak, "run", "sh.ppy.osu"]
        except Exception:
            pass

    return None


def _read_preview_volume(cfg: dict[str, Any] | None, default: float = DEFAULT_PREVIEW_VOLUME) -> float:
    if not isinstance(cfg, dict):
        return default
    osu_cfg = cfg.get("osu")
    if not isinstance(osu_cfg, dict):
        return default
    return clamp_volume(osu_cfg.get("preview_volume", default), default=default)


class OsuService(QObject):
    """PySide6 QObject bridge exposed to OsuWidget.qml as ``OsuService``."""

    stateChanged = Signal()
    playsChanged = Signal()
    skillsChanged = Signal()
    accentChanged = Signal()
    compactChanged = Signal()
    w2Changed = Signal()
    previewChanged = Signal()
    previewVolumeChanged = Signal()
    pagerChanged = Signal()

    def __init__(self, owner: "OsuWidgetService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self._setup_required: bool = True
        self._status: str = "INITIALIZING"
        self._status_message: str = ""
        self._is_compact: bool = False
        self._w2_open: bool = False
        self._plays_tab: str = "top"

        self._profile = OsuProfileStats()
        self._skills = OsuSkillsData()
        self._top_plays: list[dict[str, Any]] = []
        self._recent_plays: list[dict[str, Any]] = []
        self._recent_chronological: list[dict[str, Any]] = []
        self._stats_play_index: int = 0
        self._selected_stats_play: dict[str, Any] = {}
        self._playing_beatmapset_id: int = 0
        self._is_playing_preview: bool = False
        self._preview_volume: float = DEFAULT_PREVIEW_VOLUME
        self._pager_slots: list[dict[str, Any]] = []
        self._accent_color: QColor = QColor(owner.daemon.theme_tokens.accentColor)

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()

    @Property(bool, notify=stateChanged)
    def setupRequired(self) -> bool:  # noqa: N802
        return self._setup_required

    @Property(str, notify=stateChanged)
    def status(self) -> str:
        return self._status

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    @Property(bool, notify=compactChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(bool, notify=w2Changed)
    def w2Open(self) -> bool:  # noqa: N802
        return self._w2_open

    @Property(str, notify=playsChanged)
    def playsTab(self) -> str:  # noqa: N802
        return self._plays_tab

    @Property(QColor, notify=accentChanged)
    def accentColor(self) -> QColor:  # noqa: N802
        return QColor(self._accent_color)

    @Property(bool, notify=accentChanged)
    def hasCustomHue(self) -> bool:  # noqa: N802
        return self._profile.profile_hue is not None

    @Property(str, notify=stateChanged)
    def username(self) -> str:
        return self._profile.username or "osu! Player"

    @Property(int, notify=stateChanged)
    def userId(self) -> int:  # noqa: N802
        return self._profile.user_id

    @Property(str, notify=stateChanged)
    def avatarUrl(self) -> str:  # noqa: N802
        return self._profile.avatar_url

    @Property(str, notify=stateChanged)
    def countryCode(self) -> str:  # noqa: N802
        return self._profile.country_code

    @Property(str, notify=stateChanged)
    def countryName(self) -> str:  # noqa: N802
        return self._profile.country_name

    @Property(str, notify=stateChanged)
    def countryFlagUrl(self) -> str:  # noqa: N802
        return country_code_to_flag_url(self._profile.country_code)

    @Property(int, notify=stateChanged)
    def teamId(self) -> int:  # noqa: N802
        return self._profile.team_id

    @Property(str, notify=stateChanged)
    def teamName(self) -> str:  # noqa: N802
        return self._profile.team_name

    @Property(str, notify=stateChanged)
    def teamShortName(self) -> str:  # noqa: N802
        return self._profile.team_short_name

    @Property(str, notify=stateChanged)
    def teamFlagUrl(self) -> str:  # noqa: N802
        return self._profile.team_flag_url

    @Property(int, notify=stateChanged)
    def globalRank(self) -> int:  # noqa: N802
        return self._profile.global_rank

    @Property(int, notify=stateChanged)
    def countryRank(self) -> int:  # noqa: N802
        return self._profile.country_rank

    @Property(str, notify=stateChanged)
    def globalRankText(self) -> str:  # noqa: N802
        return format_rank(self._profile.global_rank)

    @Property(str, notify=stateChanged)
    def countryRankText(self) -> str:  # noqa: N802
        return format_rank(self._profile.country_rank)

    @Property(float, notify=stateChanged)
    def pp(self) -> float:
        return self._profile.pp

    @Property(str, notify=stateChanged)
    def ppText(self) -> str:  # noqa: N802
        return f"{round(self._profile.pp):,} pp" if self._profile.pp > 0 else "0 pp"

    @Property(float, notify=stateChanged)
    def accuracy(self) -> float:
        return self._profile.accuracy

    @Property(str, notify=stateChanged)
    def accuracyText(self) -> str:  # noqa: N802
        return f"{self._profile.accuracy:.2f}%" if self._profile.accuracy > 0 else "0.00%"

    @Property(int, notify=stateChanged)
    def maxCombo(self) -> int:  # noqa: N802
        return self._profile.max_combo

    @Property(str, notify=stateChanged)
    def maxComboText(self) -> str:  # noqa: N802
        return f"{self._profile.max_combo:,}x" if self._profile.max_combo > 0 else "0x"

    @Property(str, notify=stateChanged)
    def playtimeText(self) -> str:  # noqa: N802
        return format_playtime(self._profile.play_time_seconds)

    @Property(int, notify=stateChanged)
    def medalsCount(self) -> int:  # noqa: N802
        return self._profile.medals_count

    @Property(int, notify=stateChanged)
    def firstRanksCount(self) -> int:  # noqa: N802
        return self._profile.first_ranks_count

    @Property(str, notify=stateChanged)
    def bestPlayPpText(self) -> str:  # noqa: N802
        return f"{round(self._profile.best_play_pp):,} pp" if self._profile.best_play_pp > 0 else "0 pp"

    @Property(int, notify=stateChanged)
    def levelCurrent(self) -> int:  # noqa: N802
        return self._profile.level_current

    @Property(int, notify=stateChanged)
    def levelProgress(self) -> int:  # noqa: N802
        return max(0, min(100, self._profile.level_progress))

    @Property(int, notify=stateChanged)
    def gradeXH(self) -> int:  # noqa: N802
        return self._profile.grade_xh

    @Property(int, notify=stateChanged)
    def gradeX(self) -> int:  # noqa: N802
        return self._profile.grade_x

    @Property(int, notify=stateChanged)
    def gradeSH(self) -> int:  # noqa: N802
        return self._profile.grade_sh

    @Property(int, notify=stateChanged)
    def gradeS(self) -> int:  # noqa: N802
        return self._profile.grade_s

    @Property(int, notify=stateChanged)
    def gradeA(self) -> int:  # noqa: N802
        return self._profile.grade_a

    @Property("QVariantList", notify=stateChanged)
    def rankHistory(self) -> list[int]:  # noqa: N802
        return list(self._profile.rank_history)

    @Property("QVariantList", notify=skillsChanged)
    def radarPoints(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._skills.radar_points()

    @Property("QVariantList", notify=skillsChanged)
    def archetypes(self) -> list[str]:
        return list(self._skills.archetypes)

    @Property("QVariantList", notify=skillsChanged)
    def archetypePills(self) -> list[dict[str, str]]:  # noqa: N802
        if self._skills.archetype_pills:
            return [dict(p) for p in self._skills.archetype_pills]
        return [{"name": a, "color": ""} for a in self._skills.archetypes]

    @Property("QVariantList", notify=playsChanged)
    def topPlays(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._top_plays)

    @Property("QVariantList", notify=playsChanged)
    def recentPlays(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._recent_plays)

    @Property("QVariantList", notify=playsChanged)
    def recentChronological(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._recent_chronological)

    @Property(int, notify=playsChanged)
    def statsPlayIndex(self) -> int:  # noqa: N802
        return self._stats_play_index

    @Property(int, notify=playsChanged)
    def statsPlayCount(self) -> int:  # noqa: N802
        return len(self._recent_chronological)

    @Property("QVariantMap", notify=playsChanged)
    def selectedStatsPlay(self) -> dict[str, Any]:  # noqa: N802
        if self._selected_stats_play:
            return dict(self._selected_stats_play)
        if self._recent_chronological:
            idx = max(0, min(self._stats_play_index, len(self._recent_chronological) - 1))
            return dict(self._recent_chronological[idx])
        if self._recent_plays:
            return dict(self._recent_plays[0])
        if self._top_plays:
            return dict(self._top_plays[0])
        return {}

    @Property(int, notify=previewChanged)
    def playingBeatmapsetId(self) -> int:  # noqa: N802
        return self._playing_beatmapset_id

    @Property(bool, notify=previewChanged)
    def isPlayingPreview(self) -> bool:  # noqa: N802
        return self._is_playing_preview

    @Property(float, notify=previewVolumeChanged)
    def previewVolume(self) -> float:  # noqa: N802
        return self._preview_volume

    @Property("QVariantList", notify=pagerChanged)
    def pagerSlots(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._pager_slots)

    def apply_bundle(
        self,
        bundle: OsuAccountBundle,
        skills: OsuSkillsData | None = None,
        pager_slots: list[dict[str, Any]] | None = None,
    ) -> None:
        self._status = bundle.status
        self._setup_required = bundle.status == "SETUP_REQUIRED"
        self._status_message = bundle.error_message
        if bundle.profile is not None:
            self._profile = bundle.profile
        elif self._setup_required:
            self._profile = OsuProfileStats()

        self._top_plays = [p.to_dict() for p in bundle.top_plays]
        self._recent_plays = [p.to_dict() for p in bundle.recent_plays]
        self._recent_chronological = [
            p.to_dict() for p in (bundle.recent_chronological or bundle.recent_plays or bundle.top_plays[:5])
        ]
        if self._recent_chronological:
            self._stats_play_index = max(0, min(self._stats_play_index, len(self._recent_chronological) - 1))
            self._selected_stats_play = dict(self._recent_chronological[self._stats_play_index])
        else:
            self._stats_play_index = 0
            self._selected_stats_play = {}
        if skills is not None:
            self._skills = skills
        if pager_slots is not None:
            self._pager_slots = pager_slots

        self.refresh_accent()
        self.stateChanged.emit()
        self.playsChanged.emit()
        self.skillsChanged.emit()
        if pager_slots is not None:
            self.pagerChanged.emit()

    def refresh_accent(self) -> None:
        if self._profile.profile_hue is not None:
            new_color = profile_hue_to_qcolor(self._profile.profile_hue)
        else:
            new_color = QColor(self._owner.daemon.theme_tokens.accentColor)
        if new_color != self._accent_color:
            self._accent_color = new_color
            self.accentChanged.emit()

    def set_compact_state(self, compact: bool) -> None:
        val = bool(compact)
        if self._is_compact != val:
            self._is_compact = val
            self.compactChanged.emit()

    def set_w2_state(self, open_state: bool) -> None:
        val = bool(open_state)
        if self._w2_open != val:
            self._w2_open = val
            self.w2Changed.emit()

    def set_preview_state(self, beatmapset_id: int, playing: bool) -> None:
        if self._playing_beatmapset_id != beatmapset_id or self._is_playing_preview != playing:
            self._playing_beatmapset_id = beatmapset_id
            self._is_playing_preview = playing
            self.previewChanged.emit()

    def set_preview_volume_state(self, volume: float) -> None:
        clamped = clamp_volume(volume, default=self._preview_volume)
        if abs(self._preview_volume - clamped) > 1e-6:
            self._preview_volume = clamped
            self.previewVolumeChanged.emit()

    def set_pager_slots(self, slots: list[dict[str, Any]]) -> None:
        self._pager_slots = list(slots)
        self.pagerChanged.emit()

    @Slot()
    def refresh(self) -> None:
        self._schedule(self._owner.refresh(force=True))

    @Slot(bool)
    def setCompact(self, compact: bool) -> None:  # noqa: N802
        self._schedule(self._owner.set_compact(bool(compact)))

    @Slot(bool)
    def setW2Open(self, openState: bool) -> None:  # noqa: N802
        self._schedule(self._owner.set_w2_open(bool(openState)))

    @Slot(str)
    def selectPlaysTab(self, tab: str) -> None:  # noqa: N802
        norm = tab if tab in ("top", "recent", "stats") else "top"
        if self._plays_tab != norm:
            self._plays_tab = norm
            self.playsChanged.emit()

    @Slot(int)
    def stepStatsPlay(self, delta: int) -> None:  # noqa: N802
        if not self._recent_chronological:
            return
        n = len(self._recent_chronological)
        self._stats_play_index = (self._stats_play_index + int(delta)) % n
        self._selected_stats_play = dict(self._recent_chronological[self._stats_play_index])
        self.playsChanged.emit()

    @Slot("QVariantMap")
    def inspectPlayStats(self, playData: dict[str, Any]) -> None:  # noqa: N802
        if isinstance(playData, dict) and playData:
            self._selected_stats_play = dict(playData)
            self._plays_tab = "stats"
            self.playsChanged.emit()

    @Slot(int)
    def togglePreview(self, beatmapsetId: int) -> None:  # noqa: N802
        self._schedule(self._owner.toggle_preview(int(beatmapsetId)))

    @Slot()
    def stopPreview(self) -> None:  # noqa: N802
        self._schedule(self._owner.stop_preview())

    @Slot(float)
    def setPreviewVolume(self, volume: float) -> None:  # noqa: N802
        self._owner.set_preview_volume(float(volume))

    @Slot()
    def openProfile(self) -> None:  # noqa: N802
        uid = self._profile.user_id
        url = f"https://osu.ppy.sh/users/{uid}" if uid > 0 else "https://osu.ppy.sh/"
        self._owner.launch_url(url)

    @Slot()
    def openCountryLeaderboard(self) -> None:  # noqa: N802
        cc = (self._profile.country_code or "").strip().upper()
        if cc:
            url = f"https://osu.ppy.sh/rankings/osu/performance?country={cc}"
        else:
            url = "https://osu.ppy.sh/rankings/osu/performance"
        self._owner.launch_url(url)

    @Slot()
    def openTeam(self) -> None:  # noqa: N802
        tid = int(self._profile.team_id or 0)
        if tid > 0:
            url = f"https://osu.ppy.sh/teams/{tid}"
        else:
            url = "https://osu.ppy.sh/teams"
        self._owner.launch_url(url)

    @Slot()
    def openOsuSkills(self) -> None:  # noqa: N802
        uname = (self._profile.username or "").strip()
        if uname:
            self._owner.launch_url(f"https://osuskills.com/user/{quote(uname, safe='')}")
        else:
            self._owner.launch_url("https://osuskills.com/")

    @Slot()
    def openOsuGame(self) -> None:  # noqa: N802
        self._owner.launch_osu_game()

    @Slot(int)
    def openBeatmap(self, beatmapId: int) -> None:  # noqa: N802
        if int(beatmapId) > 0:
            self._owner.launch_beatmap_in_lazer(int(beatmapId), 0)

    @Slot(int, int)
    def openBeatmapInLazer(self, beatmapId: int, beatmapsetId: int = 0) -> None:  # noqa: N802
        if int(beatmapId) > 0 or int(beatmapsetId) > 0:
            self._owner.launch_beatmap_in_lazer(int(beatmapId), int(beatmapsetId))

    @Slot(int)
    def openBeatmapWeb(self, beatmapId: int) -> None:  # noqa: N802
        if int(beatmapId) > 0:
            self._owner.launch_url(f"https://osu.ppy.sh/b/{int(beatmapId)}")

    @Slot(int, int)
    def openScoreWeb(self, scoreId: int, beatmapId: int = 0) -> None:  # noqa: N802
        self.openScoreUrl("", scoreId, beatmapId)

    @Slot(str, int, int)
    def openScoreUrl(self, scoreUrl: str, scoreId: int = 0, beatmapId: int = 0) -> None:  # noqa: N802
        clean_url = (scoreUrl or "").strip()
        if clean_url.startswith(("https://osu.ppy.sh/", "http://osu.ppy.sh/")):
            self._owner.launch_url(clean_url)
            return
        sid = int(scoreId or 0)
        bid = int(beatmapId or 0)
        if sid > 0:
            self._owner.launch_url(f"https://osu.ppy.sh/scores/{sid}")
        elif bid > 0:
            self._owner.launch_url(f"https://osu.ppy.sh/b/{bid}")

    @Slot(str)
    def selectSlot(self, widgetId: str) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.activate(widgetId, reason="manual"))

    @Slot(int)
    def cycleSlot(self, delta: int) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.cycle(int(delta)))


class OsuWidgetService(BaseWidgetService):
    """Widget 03 lifecycle service coordinating osu! API v2, osuskills, audio ducking & W2 spatial IPC."""

    WIDGET_ID = "03_osu_profile"

    def __init__(
        self,
        daemon: "CoreDaemon",
        cache_db_path: Path | str | None = None,
        http_requester: HttpRequester | None = None,
        html_fetcher: HtmlFetcher | None = None,
        preview_backend: PreviewBackend | None = None,
        use_headless_audio: bool = False,
        poll_interval_seconds: float = 300.0,
    ) -> None:
        super().__init__(self.WIDGET_ID, daemon)
        osu_cfg = daemon.config.get("osu") if isinstance(daemon.config.get("osu"), dict) else {}
        cfg_user = str(osu_cfg.get("username") or "").strip() if osu_cfg else ""

        self.osu_client = OsuApiClient(
            secrets_vault=daemon.secrets_vault,
            cache_db_path=cache_db_path,
            http_requester=http_requester,
            config_username=cfg_user,
        )
        self.skills_scraper = OsuSkillsScraper(
            cache_db_path=cache_db_path,
            html_fetcher=html_fetcher,
        )
        initial_vol = _read_preview_volume(daemon.config, default=DEFAULT_PREVIEW_VOLUME)
        self.bridge = OsuService(self)
        self.bridge._preview_volume = initial_vol
        self.preview_player = BeatmapPreviewPlayer(
            audio_coordinator=daemon.audio_coordinator,
            backend=preview_backend,
            use_headless=use_headless_audio,
            on_state_changed=self.bridge.set_preview_state,
            initial_volume=initial_vol,
        )
        self._poll_interval_seconds = max(30.0, float(poll_interval_seconds))
        self._unsubscribers: list[Callable[[], None]] = []
        self._poll_task: asyncio.Task[None] | None = None
        self._w2_active: bool = False

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"OsuService": self.bridge}

    async def start(self) -> None:
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("slot_changed", self._handle_slot_changed)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._handle_layout_cmd)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("config_updated", self._handle_config_updated)
        )
        self.daemon.theme_tokens.paletteChanged.connect(self._on_theme_palette_changed)

        self.set_preview_volume(_read_preview_volume(self.daemon.config, default=DEFAULT_PREVIEW_VOLUME))
        self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state()["slots"])
        await self.refresh(force=False)
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self._poll_task = None

        try:
            self.daemon.theme_tokens.paletteChanged.disconnect(self._on_theme_palette_changed)
        except Exception:
            pass

        for unsub in self._unsubscribers:
            try:
                unsub()
            except Exception:
                pass
        self._unsubscribers.clear()

        if self._w2_active:
            await self.set_w2_open(False)
        await self.preview_player.stop()
        self.preview_player.close()
        self.osu_client.close()
        self.skills_scraper.close()

    def _on_theme_palette_changed(self) -> None:
        self.bridge.refresh_accent()

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self._poll_interval_seconds)
            try:
                await self.refresh(force=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Periodic osu! refresh failed", exc_info=True)

    async def _handle_slot_changed(self, _topic: str, payload: dict[str, Any]) -> None:
        pager = payload.get("pager")
        if isinstance(pager, dict) and isinstance(pager.get("slots"), list):
            self.bridge.set_pager_slots(list(pager["slots"]))
        else:
            self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state()["slots"])

    def set_preview_volume(self, volume: float) -> float:
        clamped = clamp_volume(volume, default=self.bridge.previewVolume)
        self.preview_player.set_volume(clamped)
        self.bridge.set_preview_volume_state(clamped)
        return clamped

    async def _handle_config_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        cfg = (
            payload.get("config")
            if isinstance(payload, dict) and isinstance(payload.get("config"), dict)
            else (payload if isinstance(payload, dict) and "osu" in payload else self.daemon.config)
        )
        vol = _read_preview_volume(cfg, default=self.bridge.previewVolume)
        self.set_preview_volume(vol)
        osu_cfg = cfg.get("osu") if isinstance(cfg, dict) and isinstance(cfg.get("osu"), dict) else {}
        if osu_cfg.get("username"):
            self.osu_client.set_config_username(str(osu_cfg["username"]))

    async def _handle_layout_cmd(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.WIDGET_ID:
            return
        mode = str(payload.get("mode", ""))
        if mode in ("mini_tucked", "compact"):
            await self.set_compact(True)
        elif mode == "expanded":
            await self.set_compact(False)
        elif mode == "hidden_mutex":
            await self.set_w2_open(False)

    async def set_compact(self, compact: bool) -> None:
        val = bool(compact)
        if val and self._w2_active:
            await self.set_w2_open(False)
        self.bridge.set_compact_state(val)

    async def set_w2_open(self, open_state: bool) -> None:
        val = bool(open_state) and not self.bridge.isCompact
        if val == self._w2_active:
            self.bridge.set_w2_state(val)
            return

        self._w2_active = val
        self.bridge.set_w2_state(val)
        if val:
            await self.daemon.ipc_bus.publish(
                "spatial_expand",
                {"trigger": SPATIAL_W2_TRIGGER},
            )
        else:
            await self.preview_player.on_hover_exit()
            await self.daemon.ipc_bus.publish(
                "spatial_collapse",
                {"trigger": SPATIAL_W2_TRIGGER},
            )

    async def toggle_preview(self, beatmapset_id: int) -> bool:
        return await self.preview_player.toggle(beatmapset_id)

    async def stop_preview(self) -> None:
        await self.preview_player.stop()

    async def refresh(self, force: bool = False) -> OsuAccountBundle:
        osu_cfg = self.daemon.config.get("osu") if isinstance(self.daemon.config.get("osu"), dict) else {}
        if osu_cfg and osu_cfg.get("username"):
            self.osu_client.set_config_username(str(osu_cfg["username"]))

        bundle = await self.osu_client.fetch_bundle(force_refresh=force)
        skills: OsuSkillsData
        if bundle.profile is not None and bundle.profile.username:
            skills = await self.skills_scraper.fetch_skills(
                bundle.profile.username,
                force_refresh=force,
                fallback_pp=bundle.profile.pp,
                fallback_accuracy=bundle.profile.accuracy,
            )
        else:
            skills = derive_default_skills("")

        pager = self.daemon.slot_mutex.get_pager_state()
        self.bridge.apply_bundle(
            bundle=bundle,
            skills=skills,
            pager_slots=list(pager.get("slots", [])),
        )

        await self.daemon.ipc_bus.push_state_update(
            self.WIDGET_ID,
            {
                "status": bundle.status,
                "setup_required": bundle.status == "SETUP_REQUIRED",
                "username": bundle.profile.username if bundle.profile else "",
                "pp": bundle.profile.pp if bundle.profile else 0.0,
                "global_rank": bundle.profile.global_rank if bundle.profile else 0,
                "profile_hue": bundle.profile.profile_hue if bundle.profile else None,
            },
        )
        return bundle

    @staticmethod
    def launch_url(url: str) -> None:
        try:
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            logger.debug("Failed to open URL via xdg-open: %s", url, exc_info=True)

    def _resolve_lazer_ipc_command(self, lutris_entry: LutrisOsuEntry | None) -> list[str] | None:
        """Resolve the native osu!lazer binary used to send single-instance ``osu://`` URIs."""
        osu_cfg = self.daemon.config.get("osu") if isinstance(self.daemon.config.get("osu"), dict) else {}
        cfg_lazer = str(osu_cfg.get("lazer_path") or "").strip() if osu_cfg else ""
        if cfg_lazer:
            cmd = find_osu_lazer_command(cfg_lazer)
            if cmd:
                return cmd
        if lutris_entry is not None and lutris_entry.exe_path:
            exe_p = Path(lutris_entry.exe_path).expanduser()
            if exe_p.is_file() and os.access(exe_p, os.X_OK):
                return [str(exe_p)]
        return find_osu_lazer_command("")

    def _schedule_lutris_uri_handoff(self, ipc_cmd: list[str], osu_uri: str) -> None:
        """Wait for Lutris-launched osu!lazer to start, then hand off ``osu://`` via IPC."""

        def _worker() -> None:
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                if is_osu_running():
                    # Allow osu!lazer's single-instance IPC socket to bind before forwarding URI
                    time.sleep(3.0)
                    if is_osu_running():
                        try:
                            subprocess.Popen(
                                [*ipc_cmd, osu_uri],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                start_new_session=True,
                            )
                        except Exception:
                            logger.debug("Post-Lutris osu URI handoff failed for %s", osu_uri, exc_info=True)
                    return
                time.sleep(0.5)

        t = threading.Thread(target=_worker, name="osu-lutris-uri-handoff", daemon=True)
        t.start()

    def launch_osu_game(self) -> bool:
        """Launch osu! preferring Lutris (to keep custom env/GPU/runner settings)."""
        lutris_entry = find_lutris_osu_entry()
        if lutris_entry is not None:
            try:
                logger.info(
                    "Launching osu! via Lutris (id=%d, slug=%s, runner=%s)",
                    lutris_entry.game_id,
                    lutris_entry.slug,
                    lutris_entry.runner,
                )
                subprocess.Popen(
                    lutris_entry.launch_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception:
                logger.warning("Failed to launch osu! via Lutris", exc_info=True)

        cmd = self._resolve_lazer_ipc_command(None)
        if cmd:
            try:
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception:
                logger.warning("Failed to launch local osu!lazer", exc_info=True)
        return False

    def launch_beatmap_in_lazer(self, beatmap_id: int, beatmapset_id: int = 0) -> bool:
        """Open osu! on the requested beatmap, launching through Lutris when configured."""
        b_id = int(beatmap_id or 0)
        s_id = int(beatmapset_id or 0)
        if b_id <= 0 and s_id <= 0:
            return False

        osu_uri = f"osu://b/{b_id}" if b_id > 0 else f"osu://s/{s_id}"
        lutris_entry = find_lutris_osu_entry()
        ipc_cmd = self._resolve_lazer_ipc_command(lutris_entry)

        # 1. If osu! is already running (e.g. already started via Lutris), jump straight to beatmap
        if is_osu_running() and ipc_cmd:
            try:
                subprocess.Popen(
                    [*ipc_cmd, osu_uri],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception:
                logger.warning("Failed to forward %s to running osu!lazer", osu_uri, exc_info=True)

        # 2. If user has osu! installed in Lutris, launch through Lutris so all custom settings apply
        if lutris_entry is not None:
            try:
                logger.info(
                    "Launching osu! via Lutris (id=%d, slug=%s) for %s",
                    lutris_entry.game_id,
                    lutris_entry.slug,
                    osu_uri,
                )
                subprocess.Popen(
                    lutris_entry.launch_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                if lutris_entry.runner == "linux" and ipc_cmd:
                    self._schedule_lutris_uri_handoff(ipc_cmd, osu_uri)
                return True
            except Exception:
                logger.warning("Failed to launch osu! via Lutris; falling back", exc_info=True)

        # 3. Direct osu!lazer fallback when Lutris doesn't have osu!
        if ipc_cmd:
            try:
                subprocess.Popen(
                    [*ipc_cmd, osu_uri],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception:
                logger.warning("Failed to launch osu!lazer with %s", osu_uri, exc_info=True)

        # 4. Fallback: check if x-scheme-handler/osu is registered via xdg-mime
        try:
            res = subprocess.run(
                ["xdg-mime", "query", "default", "x-scheme-handler/osu"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                self.launch_url(osu_uri)
                return True
        except Exception:
            pass

        # 5. Final fallback: open beatmap web page in browser
        if b_id > 0:
            self.launch_url(f"https://osu.ppy.sh/b/{b_id}")
        else:
            self.launch_url(f"https://osu.ppy.sh/s/{s_id}")
        return False

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "refresh":
            bundle = await self.refresh(force=True)
            return {"ok": True, "status": bundle.status}
        if action == "set_mitosis":
            await self.set_w2_open(bool(args.get("open", False)))
            return {"ok": True, "w2_open": self._w2_active}
        if action == "set_compact":
            await self.set_compact(bool(args.get("compact", False)))
            return {"ok": True, "compact": self.bridge.isCompact}
        if action == "play_preview":
            playing = await self.preview_player.play(int(args.get("beatmapset_id", 0)))
            return {"ok": playing, "beatmapset_id": self.preview_player.current_beatmapset_id}
        if action == "toggle_preview":
            playing = await self.toggle_preview(int(args.get("beatmapset_id", 0)))
            return {"ok": playing, "beatmapset_id": self.preview_player.current_beatmapset_id}
        if action == "stop_preview":
            await self.stop_preview()
            return {"ok": True}
        if action == "set_preview_volume":
            vol = self.set_preview_volume(float(args.get("volume", DEFAULT_PREVIEW_VOLUME)))
            return {"ok": True, "preview_volume": vol}
        if action == "select_plays_tab":
            self.bridge.selectPlaysTab(str(args.get("tab", "top")))
            return {"ok": True, "tab": self.bridge.playsTab}
        if action == "open_profile":
            self.bridge.openProfile()
            return {"ok": True}
        if action == "open_beatmap":
            self.bridge.openBeatmap(int(args.get("beatmap_id", 0)))
            return {"ok": True}
        if action == "launch_game":
            ok = self.launch_osu_game()
            return {"ok": ok}
        return await super().handle_action(action, args)
