"""Beatmap & storyboard library indexing (osu!lazer Realm + custom folders + .osz) & track matcher."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
from typing import Any
import zipfile

from osu_storyboard_backend.storyboard_parser import (
    ParsedStoryboard,
    create_demo_storyboard,
    normalize_asset_path,
    parse_osu_metadata_fast,
    parse_storyboard_texts,
)

logger = logging.getLogger(__name__)

_NOISE_BRACKETS_RE = re.compile(
    r"[\(\[\{]\s*(?:"
    r"official(?:\s+(?:music\s+)?(?:video|audio|lyric(?:s)?(?:\s+video)?|mv|pv|visualizer))?"
    r"|music\s+video|lyric(?:s)?(?:\s+video)?|audio|mv|pv|hq|hd|4k|8k"
    r"|tv\s*size|short\s*ver\.?|cut\s*ver\.?|game\s*ver\.?|full\s*ver\.?|extended(?:\s+ver\.?)?"
    r"|remaster(?:ed)?(?:\s+\d{4})?|\d{4}\s+remaster(?:ed)?|radio\s+edit|explicit|clean"
    r"|(?:feat|ft)\.?\s+[^)\]\}]+"
    r")\s*[\)\]\}]",
    re.IGNORECASE,
)
_FEAT_TAIL_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.+$", re.IGNORECASE)
_TOPIC_RE = re.compile(r"\s*-\s*topic\s*$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^\w\s]", re.UNICODE)
_MULTI_SPACE_RE = re.compile(r"\s+")

AUDIO_EXTS: frozenset[str] = frozenset({".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus"})
IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
VIDEO_EXTS: frozenset[str] = frozenset({".mp4", ".avi", ".mkv", ".webm", ".flv", ".mov"})


def default_storyboards_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "smart-widgets" / "osu_storyboards"


def default_cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "smart-widgets" / "osu_storyboard"


def lazer_hash_path(lazer_root: Path, sha256_hex: str) -> Path:
    """Resolve an osu!lazer SHA-256 file hash into ``<root>/files/<a>/<ab>/<hash>``."""
    h = (sha256_hex or "").strip().lower()
    if len(h) < 3:
        return lazer_root / "files" / h
    return lazer_root / "files" / h[0] / h[:2] / h


def parse_lazer_storage_ini(ini_path: Path) -> Path | None:
    """Parse osu!lazer's ``storage.ini`` (``FullPath = ...``) if present."""
    if not ini_path.is_file():
        return None
    try:
        for line in ini_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.lower().startswith("fullpath"):
                _, _, rhs = s.partition("=")
                target = rhs.strip().strip('"').strip("'")
                if target:
                    return Path(target).expanduser()
    except OSError:
        return None
    return None


def detect_osu_lazer_dir(configured_override: str = "") -> tuple[Path | None, str]:
    """Locate the osu!lazer data root (containing ``client.realm`` and ``files/``).

    Returns ``(resolved_path_or_None, diagnostic_note)``.
    """
    candidates: list[tuple[Path, str]] = []
    if configured_override and configured_override.strip():
        p = Path(configured_override.strip()).expanduser()
        candidates.append((p, "custom osu!lazer path"))

    xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    for base_osu in (
        xdg_data / "osu",
        Path.home() / ".var" / "app" / "sh.ppy.osu" / "data" / "osu",
    ):
        ini_target = parse_lazer_storage_ini(base_osu / "storage.ini")
        if ini_target is not None:
            candidates.append((ini_target, f"storage.ini ({base_osu / 'storage.ini'})"))
        candidates.append((base_osu, f"default osu!lazer dir ({base_osu})"))

    first_missing: tuple[Path, str] | None = None
    for cand, label in candidates:
        try:
            has_realm = (cand / "client.realm").is_file()
            has_files = (cand / "files").is_dir()
            if has_realm and has_files:
                return cand, f"Found osu!lazer via {label}"
            if first_missing is None and (cand.exists() or "storage.ini" in label):
                first_missing = (cand, label)
        except OSError:
            if first_missing is None:
                first_missing = (cand, label)

    if first_missing is not None:
        return first_missing[0], f"osu!lazer path configured ({first_missing[1]}), awaiting access"
    return None, "osu!lazer not found (using custom storyboards folder)"


@dataclass
class StoryboardEntry:
    """One indexed beatmap set with unified asset resolution across lazer, folders, and .osz."""

    entry_id: str
    source: str  # "lazer" | "folder" | "osz" | "demo"
    title: str
    artist: str
    title_unicode: str = ""
    artist_unicode: str = ""
    creator: str = ""
    beatmapset_id: int = 0
    osu_path: Path | None = None
    osb_path: Path | None = None
    audio_path: Path | None = None
    background_path: Path | None = None
    video_path: Path | None = None
    asset_map: dict[str, Path] = field(default_factory=dict)
    has_osb: bool = False
    has_inline_sb: bool = False
    has_video: bool = False
    sprite_hint_count: int = 0
    source_root: str = ""

    @property
    def has_storyboard(self) -> bool:
        return bool(self.has_osb or self.has_inline_sb)

    @property
    def display_title(self) -> str:
        return self.title or self.title_unicode or "Untitled Beatmap"

    @property
    def display_artist(self) -> str:
        return self.artist or self.artist_unicode or "Unknown Artist"

    def load_storyboard(self, *, cache_dir: Path | None = None) -> Any:
        """Read and compile the full storyboard timelines (native C++17 fast-path + Python fallback)."""
        try:
            from osu_storyboard_backend.native_engine import load_storyboard_native_files

            native_sb = load_storyboard_native_files(
                self.osu_path,
                self.osb_path,
                cache_dir=cache_dir,
            )
            if native_sb is not None:
                if not native_sb.title:
                    native_sb.title = self.display_title
                if not native_sb.artist:
                    native_sb.artist = self.display_artist
                return native_sb
        except Exception:
            logger.debug("Native C++ storyboard load failed; falling back to Python parser", exc_info=True)

        osu_txt = ""
        osb_txt = ""
        if self.osu_path is not None and self.osu_path.is_file():
            osu_txt = self.osu_path.read_text(encoding="utf-8", errors="ignore")
        if self.osb_path is not None and self.osb_path.is_file():
            osb_txt = self.osb_path.read_text(encoding="utf-8", errors="ignore")
        sb = parse_storyboard_texts(osu_text=osu_txt, osb_text=osb_txt)
        if not sb.title:
            sb.title = self.display_title
        if not sb.artist:
            sb.artist = self.display_artist
        return sb

    def resolve_asset(self, asset_key: str) -> Path | None:
        """Resolve a normalized osu! relative path (or stem fallback) to a file on disk."""
        norm = normalize_asset_path(asset_key)
        if not norm:
            return None
        direct = self.asset_map.get(norm)
        if direct is not None and direct.is_file():
            return direct
        # Some old .osb scripts omit extensions (e.g. "sb/glow" -> "sb/glow.png")
        if "." not in Path(norm).name:
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                cand = self.asset_map.get(norm + ext)
                if cand is not None and cand.is_file():
                    return cand
        return None

    def to_ui_dict(self) -> dict[str, Any]:
        bg_uri = ""
        if self.background_path is not None and self.background_path.is_file():
            bg_uri = self.background_path.as_uri()
        return {
            "entryId": self.entry_id,
            "source": self.source,
            "title": self.display_title,
            "artist": self.display_artist,
            "creator": self.creator,
            "hasStoryboard": self.has_storyboard,
            "hasOsb": self.has_osb,
            "hasVideo": self.has_video,
            "hasAudio": bool(self.audio_path and self.audio_path.is_file()),
            "spriteHintCount": int(self.sprite_hint_count),
            "backgroundUrl": bg_uri,
            "beatmapsetId": int(self.beatmapset_id),
        }


def _safe_extract_osz(osz_path: Path, dest_dir: Path) -> Path | None:
    """Safely extract a ``.osz`` beatmap archive (zip) with zip-slip protection."""
    try:
        st = osz_path.stat()
    except OSError:
        return None
    sig = hashlib.sha256(f"{osz_path.name}:{st.st_size}:{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", osz_path.stem)[:48] or "beatmap"
    target = (dest_dir / f"{safe_stem}_{sig}").resolve()
    marker = target / ".extracted_ok"
    if marker.is_file():
        return target

    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(osz_path, "r") as zf:
            for member in zf.infolist():
                raw_name = member.filename.replace("\\", "/")
                mp = Path(raw_name)
                if mp.is_absolute() or ".." in mp.parts or not raw_name.strip("/"):
                    continue
                out_file = (target / mp).resolve()
                if not str(out_file).startswith(str(target)):
                    continue
                if member.is_dir():
                    out_file.mkdir(parents=True, exist_ok=True)
                else:
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, out_file.open("wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
        marker.write_text("ok\n", encoding="utf-8")
        return target
    except Exception:
        logger.debug("Failed extracting .osz archive %s", osz_path, exc_info=True)
        return None


def _index_beatmap_folder(folder: Path, source: str = "folder") -> StoryboardEntry | None:
    """Inspect a single unpacked beatmap folder and construct a :class:`StoryboardEntry`."""
    osu_files = sorted(folder.glob("*.osu"))
    osb_files = sorted(folder.glob("*.osb"))
    if not osu_files and not osb_files:
        return None

    # Build full case-insensitive relative asset map
    asset_map: dict[str, Path] = {}
    for item in folder.rglob("*"):
        if item.is_file() and item.name != ".extracted_ok":
            rel = normalize_asset_path(item.relative_to(folder).as_posix())
            asset_map[rel] = item

    best_osu: Path | None = None
    best_meta: dict[str, Any] = {}
    best_inline = -1
    for of in osu_files:
        try:
            txt = of.read_text(encoding="utf-8", errors="ignore")
            meta = parse_osu_metadata_fast(txt)
            cnt = int(meta.get("inline_sprite_count", 0))
            if best_osu is None or cnt > best_inline:
                best_osu = of
                best_meta = meta
                best_inline = cnt
        except OSError:
            continue

    osb_path = max(osb_files, key=lambda p: p.stat().st_size) if osb_files else None
    osb_sprite_hint = 0
    if osb_path is not None:
        try:
            osb_txt = osb_path.read_text(encoding="utf-8", errors="ignore")
            for ln in osb_txt.splitlines():
                ls = ln.strip().lower()
                if ls.startswith(("sprite,", "4,", "animation,", "6,")):
                    osb_sprite_hint += 1
        except OSError:
            pass

    audio_rel = normalize_asset_path(best_meta.get("audio_filename", ""))
    audio_path = asset_map.get(audio_rel) if audio_rel else None
    if audio_path is None:
        for rel, p in asset_map.items():
            if Path(rel).suffix in AUDIO_EXTS and "/" not in rel:
                audio_path = p
                break

    bg_rel = best_meta.get("background_asset", "")
    bg_path = asset_map.get(bg_rel) if bg_rel else None
    vid_rel = best_meta.get("video_asset", "")
    vid_path = asset_map.get(vid_rel) if vid_rel else None

    title = best_meta.get("title") or folder.name
    artist = best_meta.get("artist") or ""
    if not artist and " - " in folder.name:
        parts = folder.name.split(" - ", 1)
        artist = re.sub(r"^\d+\s+", "", parts[0]).strip()
        if title == folder.name:
            title = parts[1].strip()

    eid = hashlib.sha256(f"{source}:{folder.resolve()}".encode("utf-8")).hexdigest()[:16]
    return StoryboardEntry(
        entry_id=eid,
        source=source,
        title=title,
        artist=artist,
        title_unicode=best_meta.get("title_unicode", ""),
        artist_unicode=best_meta.get("artist_unicode", ""),
        creator=best_meta.get("creator", ""),
        beatmapset_id=int(best_meta.get("beatmapset_id", 0)),
        osu_path=best_osu,
        osb_path=osb_path,
        audio_path=audio_path,
        background_path=bg_path,
        video_path=vid_path,
        asset_map=asset_map,
        has_osb=osb_path is not None and osb_sprite_hint > 0,
        has_inline_sb=best_inline >= 1,
        has_video=vid_path is not None,
        sprite_hint_count=max(0, best_inline) + osb_sprite_hint,
        source_root=str(folder),
    )


def normalize_match_text(raw: str) -> str:
    """Normalize a song title or artist string for resilient cross-service matching."""
    s = (raw or "").strip()
    if not s:
        return ""
    s = _TOPIC_RE.sub("", s)
    s = _NOISE_BRACKETS_RE.sub(" ", s)
    s = _FEAT_TAIL_RE.sub("", s)
    s = s.lower()
    s = _NON_ALNUM_RE.sub(" ", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


def _split_combined_artist_title(artist: str, title: str) -> list[tuple[str, str]]:
    """Generate candidate (artist, title) interpretations for YouTube/Spotify metadata."""
    pairs: list[tuple[str, str]] = [(artist, title)]
    if " - " in title:
        left, right = title.split(" - ", 1)
        pairs.append((left.strip(), right.strip()))
        if artist:
            pairs.append((artist, right.strip()))
    return pairs


def _str_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    seq = SequenceMatcher(None, a, b).ratio()
    ta = set(a.split())
    tb = set(b.split())
    if ta and tb:
        jac = len(ta & tb) / len(ta | tb)
        # Containment boost when one title is a clean prefix/substring (e.g. TV Size vs Full)
        if ta.issubset(tb) or tb.issubset(ta):
            jac = max(jac, 0.88)
        return max(seq, 0.55 * seq + 0.45 * jac)
    return seq


def match_track_to_storyboard(
    artist: str,
    title: str,
    entries: list[StoryboardEntry],
    *,
    require_storyboard: bool = True,
    allow_video_only: bool = True,
    min_score: float = 0.78,
) -> tuple[StoryboardEntry | None, float]:
    """Find the best matching osu! storyboard beatmap for an active media track."""
    if not title or not entries:
        return None, 0.0

    query_pairs = [
        (normalize_match_text(qa), normalize_match_text(qt))
        for qa, qt in _split_combined_artist_title(artist, title)
    ]
    query_pairs = [(qa, qt) for qa, qt in query_pairs if qt]
    if not query_pairs:
        return None, 0.0

    best_entry: StoryboardEntry | None = None
    best_score = 0.0

    for entry in entries:
        if require_storyboard and not entry.has_storyboard:
            if not (allow_video_only and entry.has_video):
                continue

        e_titles = [
            normalize_match_text(t)
            for t in (entry.title, entry.title_unicode)
            if t and t.strip()
        ]
        e_artists = [
            normalize_match_text(a)
            for a in (entry.artist, entry.artist_unicode)
            if a and a.strip()
        ]
        if not e_titles:
            continue

        entry_best = 0.0
        for qa, qt in query_pairs:
            t_sim = max(_str_similarity(qt, et) for et in e_titles)
            if t_sim < 0.72:
                continue
            if qa and e_artists:
                a_sim = max(_str_similarity(qa, ea) for ea in e_artists)
                # Also handle artist mentioned inside title or vice versa
                if a_sim < 0.55 and any(ea in qt or qa in et for ea in e_artists for et in e_titles):
                    a_sim = 0.75
                if a_sim < 0.48:
                    # Reject same-title songs by completely different artists unless title is very distinctive & exact
                    if not (t_sim >= 0.98 and len(qt) >= 14):
                        continue
                score = 0.68 * t_sim + 0.32 * a_sim
            else:
                score = t_sim * 0.92

            if score > entry_best:
                entry_best = score

        if entry_best < min_score:
            continue

        # Tie-breaker bonus favoring rich .osb storyboards over video-only/small inline maps
        richness_bonus = 0.0
        if entry.has_osb:
            richness_bonus += 0.04
        elif entry.has_inline_sb:
            richness_bonus += 0.02
        if entry.sprite_hint_count > 30:
            richness_bonus += 0.015
        if entry.audio_path is not None:
            richness_bonus += 0.01
        total = entry_best + richness_bonus

        if total > best_score:
            best_score = total
            best_entry = entry

    return best_entry, min(1.0, best_score)


class BeatmapLibrary:
    """Unified indexer combining osu!lazer Realm DB, custom folders, .osz files, and built-in demo."""

    def __init__(
        self,
        *,
        custom_folder: Path | None = None,
        lazer_override: str = "",
        cache_dir: Path | None = None,
        reader_project_dir: Path | None = None,
    ) -> None:
        self.custom_folder: Path = (custom_folder or default_storyboards_dir()).expanduser()
        self.lazer_override: str = lazer_override
        self.cache_dir: Path = (cache_dir or default_cache_dir()).expanduser()
        self.reader_project_dir: Path = reader_project_dir or (
            Path(__file__).resolve().parent / "lazer_realm_reader"
        )
        self.entries: list[StoryboardEntry] = []
        self.lazer_dir: Path | None = None
        self.lazer_status: str = ""
        self.last_sync_message: str = ""

    def ensure_custom_folder(self) -> Path:
        self.custom_folder.mkdir(parents=True, exist_ok=True)
        return self.custom_folder

    def _lazer_index_cache_path(self) -> Path:
        return self.cache_dir / "lazer_index.json"

    def _lazer_meta_cache_path(self) -> Path:
        return self.cache_dir / "lazer_index.meta.json"

    def _reader_bin_path(self) -> Path:
        return self.cache_dir / "lazer_reader_bin" / "LazerRealmExporter"

    def _detect_dotnet_tfm(self) -> str:
        """Pick the highest installed .NET major version (net8.0/net9.0/net10.0)."""
        dotnet = shutil.which("dotnet")
        if not dotnet:
            return "net8.0"
        try:
            import subprocess

            out = subprocess.check_output([dotnet, "--list-sdks"], text=True, timeout=5.0)
            majors = []
            for ln in out.splitlines():
                m = re.match(r"^\s*(\d+)\.", ln)
                if m:
                    majors.append(int(m.group(1)))
            if majors:
                return f"net{max(majors)}.0"
        except Exception:
            pass
        return "net8.0"

    async def build_and_run_lazer_exporter(self, lazer_dir: Path) -> tuple[bool, str]:
        """Compile (once) and run the read-only C# Realm exporter against ``client.realm``."""
        realm_path = lazer_dir / "client.realm"
        if not realm_path.is_file():
            return False, f"client.realm not found inside {lazer_dir}"

        dotnet = shutil.which("dotnet")
        if not dotnet:
            return False, ".NET SDK (dotnet) not installed; use the Storyboards folder or install dotnet-sdk"

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        out_bin_dir = self.cache_dir / "lazer_reader_bin"
        exe_path = self._reader_bin_path()
        dll_path = out_bin_dir / "LazerRealmExporter.dll"

        if not exe_path.is_file() and not dll_path.is_file():
            if not (self.reader_project_dir / "Program.cs").is_file():
                return False, "Bundled lazer_realm_reader source missing"
            build_src = self.cache_dir / "lazer_reader_src"
            if build_src.exists():
                shutil.rmtree(build_src, ignore_errors=True)
            shutil.copytree(self.reader_project_dir, build_src)
            tfm = self._detect_dotnet_tfm()
            csproj = build_src / "LazerRealmExporter.csproj"
            csproj.write_text(
                csproj.read_text(encoding="utf-8").replace("net10.0", tfm),
                encoding="utf-8",
            )
            proc = await asyncio.create_subprocess_exec(
                dotnet,
                "build",
                str(csproj),
                "-c",
                "Release",
                "-o",
                str(out_bin_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120.0)
            if proc.returncode != 0:
                err_txt = (stderr or stdout).decode("utf-8", errors="ignore").strip().splitlines()
                tail = err_txt[-1] if err_txt else f"exit code {proc.returncode}"
                return False, f"Could not build osu!lazer reader: {tail}"

        index_json = self._lazer_index_cache_path()
        cmd = [str(exe_path), str(realm_path), str(index_json)] if exe_path.is_file() else [
            dotnet,
            str(dll_path),
            str(realm_path),
            str(index_json),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=90.0)
        if proc.returncode != 0:
            err_txt = (stderr or stdout).decode("utf-8", errors="ignore").strip()
            return False, f"osu!lazer Realm export failed: {err_txt[:180]}"

        try:
            st = realm_path.stat()
            self._lazer_meta_cache_path().write_text(
                json.dumps(
                    {"realm_path": str(realm_path), "mtime_ns": st.st_mtime_ns, "size": st.st_size}
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
        return True, (stdout.decode("utf-8", errors="ignore").strip() or "Synced osu!lazer library")

    def _load_lazer_entries_from_cache(self, lazer_dir: Path) -> list[StoryboardEntry]:
        index_json = self._lazer_index_cache_path()
        if not index_json.is_file():
            return []
        try:
            raw = json.loads(index_json.read_text(encoding="utf-8"))
        except Exception:
            logger.debug("Invalid lazer_index.json cache", exc_info=True)
            return []

        out: list[StoryboardEntry] = []
        for item in raw.get("beatmapsets", []):
            if not isinstance(item, dict):
                continue
            raw_files = item.get("files") or {}
            if not isinstance(raw_files, dict) or not raw_files:
                continue

            asset_map: dict[str, Path] = {}
            osb_candidates: list[Path] = []
            osu_candidates: list[Path] = []
            for rel_name, sha in raw_files.items():
                norm = normalize_asset_path(str(rel_name))
                fpath = lazer_hash_path(lazer_dir, str(sha))
                asset_map[norm] = fpath
                if norm.endswith(".osb"):
                    osb_candidates.append(fpath)
                elif norm.endswith(".osu"):
                    osu_candidates.append(fpath)

            # Inspect .osu files to locate best inline storyboard, background, video, audio
            best_osu: Path | None = None
            best_meta: dict[str, Any] = {}
            best_inline = -1
            for of in osu_candidates:
                if not of.is_file():
                    continue
                try:
                    meta = parse_osu_metadata_fast(of.read_text(encoding="utf-8", errors="ignore"))
                    cnt = int(meta.get("inline_sprite_count", 0))
                    if best_osu is None or cnt > best_inline:
                        best_osu = of
                        best_meta = meta
                        best_inline = cnt
                except OSError:
                    continue

            osb_path: Path | None = None
            osb_sprite_hint = 0
            for cand in osb_candidates:
                if cand.is_file():
                    osb_path = cand
                    try:
                        for ln in cand.read_text(encoding="utf-8", errors="ignore").splitlines():
                            ls = ln.strip().lower()
                            if ls.startswith(("sprite,", "4,", "animation,", "6,")):
                                osb_sprite_hint += 1
                    except OSError:
                        pass
                    break

            audio_rel = normalize_asset_path(
                str(item.get("audio_file") or best_meta.get("audio_filename") or "")
            )
            bg_rel = normalize_asset_path(
                str(item.get("background_file") or best_meta.get("background_asset") or "")
            )
            vid_rel = normalize_asset_path(str(best_meta.get("video_asset") or ""))

            audio_path = asset_map.get(audio_rel) if audio_rel else None
            bg_path = asset_map.get(bg_rel) if bg_rel else None
            vid_path = asset_map.get(vid_rel) if vid_rel else None

            sid = str(item.get("id") or "")
            online_id = int(item.get("online_id") or best_meta.get("beatmapset_id") or 0)
            eid = hashlib.sha256(f"lazer:{sid}:{online_id}:{item.get('title', '')}".encode("utf-8")).hexdigest()[:16]

            out.append(
                StoryboardEntry(
                    entry_id=eid,
                    source="lazer",
                    title=str(item.get("title") or best_meta.get("title") or "Untitled"),
                    artist=str(item.get("artist") or best_meta.get("artist") or ""),
                    title_unicode=str(item.get("title_unicode") or best_meta.get("title_unicode") or ""),
                    artist_unicode=str(item.get("artist_unicode") or best_meta.get("artist_unicode") or ""),
                    creator=str(item.get("creator") or best_meta.get("creator") or ""),
                    beatmapset_id=online_id,
                    osu_path=best_osu,
                    osb_path=osb_path,
                    audio_path=audio_path if (audio_path and audio_path.is_file()) else None,
                    background_path=bg_path if (bg_path and bg_path.is_file()) else None,
                    video_path=vid_path if (vid_path and vid_path.is_file()) else None,
                    asset_map=asset_map,
                    has_osb=osb_path is not None and osb_sprite_hint > 0,
                    has_inline_sb=best_inline >= 1,
                    has_video=bool(vid_path and vid_path.is_file()),
                    sprite_hint_count=max(0, best_inline) + osb_sprite_hint,
                    source_root=str(lazer_dir),
                )
            )
        return out

    def _scan_custom_folder(self) -> list[StoryboardEntry]:
        folder = self.ensure_custom_folder()
        extracted_root = self.cache_dir / "extracted_osz"
        out: list[StoryboardEntry] = []

        # 1. Check if folder itself is a single beatmap directory
        direct = _index_beatmap_folder(folder, source="folder")
        if direct is not None:
            out.append(direct)

        # 2. Scan child directories (1 level deep) and .osz archives
        for child in sorted(folder.iterdir()):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                entry = _index_beatmap_folder(child, source="folder")
                if entry is not None:
                    out.append(entry)
                else:
                    # Also allow nested 2nd-level category folders (e.g. Favorites/<map>)
                    for sub in sorted(child.iterdir()):
                        if sub.is_dir() and not sub.name.startswith("."):
                            sub_e = _index_beatmap_folder(sub, source="folder")
                            if sub_e is not None:
                                out.append(sub_e)
            elif child.is_file() and child.suffix.lower() == ".osz":
                ext_dir = _safe_extract_osz(child, extracted_root)
                if ext_dir is not None:
                    entry = _index_beatmap_folder(ext_dir, source="osz")
                    if entry is not None:
                        out.append(entry)
        return out

    def ensure_demo_entry(self) -> StoryboardEntry:
        demo_dir = self.cache_dir / "demo_storyboard"
        create_demo_storyboard(demo_dir)
        entry = _index_beatmap_folder(demo_dir, source="demo")
        assert entry is not None
        return entry

    def _lazer_cache_is_fresh(self, lazer_dir: Path) -> bool:
        realm_path = lazer_dir / "client.realm"
        if not realm_path.is_file() or not self._lazer_index_cache_path().is_file():
            return False
        if not self._lazer_meta_cache_path().is_file():
            return False
        try:
            meta = json.loads(self._lazer_meta_cache_path().read_text(encoding="utf-8"))
            st = realm_path.stat()
            return (
                str(meta.get("realm_path", "")) == str(realm_path)
                and int(meta.get("mtime_ns", -1)) == st.st_mtime_ns
                and int(meta.get("size", -1)) == st.st_size
            )
        except Exception:
            return False

    async def refresh(self, *, sync_lazer: bool = False) -> list[StoryboardEntry]:
        """Rescan custom folder/.osz AND osu!lazer (building Realm cache when requested)."""
        lazer_dir, lazer_note = detect_osu_lazer_dir(self.lazer_override)
        self.lazer_dir = lazer_dir
        self.lazer_status = lazer_note

        lazer_entries: list[StoryboardEntry] = []
        if lazer_dir is not None and (lazer_dir / "client.realm").is_file():
            if sync_lazer and not self._lazer_cache_is_fresh(lazer_dir):
                ok, msg = await self.build_and_run_lazer_exporter(lazer_dir)
                self.last_sync_message = msg
                self.lazer_status = msg if ok else f"osu!lazer: {msg}"
            elif self._lazer_index_cache_path().is_file():
                self.lazer_status = f"osu!lazer synced ({lazer_dir.name})"
            else:
                self.lazer_status = "osu!lazer found - click Sync Lazer to index client.realm"

            if self._lazer_index_cache_path().is_file():
                lazer_entries = await asyncio.to_thread(self._load_lazer_entries_from_cache, lazer_dir)

        folder_entries = await asyncio.to_thread(self._scan_custom_folder)

        combined = folder_entries + lazer_entries
        # Sort storyboard-equipped beatmaps first, then alphabetically by artist/title
        combined.sort(
            key=lambda e: (
                0 if e.has_osb else (1 if e.has_inline_sb else (2 if e.has_video else 3)),
                -e.sprite_hint_count,
                e.display_artist.lower(),
                e.display_title.lower(),
            )
        )
        self.entries = combined
        return self.entries

    def get_by_id(self, entry_id: str) -> StoryboardEntry | None:
        for e in self.entries:
            if e.entry_id == entry_id:
                return e
        return None
