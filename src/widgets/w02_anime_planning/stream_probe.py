"""Universal anime streaming site resolver, language detector, and 6-hour SQLite probe cache.

Works with any user-configured anime website URL (catalogue-route sites, generic search-form
sites, or custom URL templates containing ``{query}`` / ``{slug}``), and automatically detects
whether the configured site is primarily French (VOSTFR / VF) or English (SUB / DUB).
"""
from __future__ import annotations

import difflib
import html as html_mod
import logging
import re
import sqlite3
import subprocess
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import aiohttp

from core.paths import AppPaths

logger = logging.getLogger(__name__)

DEFAULT_ANIME_SITE_URL = ""
PROBE_CACHE_TTL_SECONDS = 6 * 3600  # 6 hours
SITE_PROFILE_TTL_SECONDS = 24 * 3600  # 24 hours

_SEASON_PATTERNS = (
    re.compile(r"\b(?:season|saison)\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"\b(\d+)(?:st|nd|rd|th)\s+season\b", re.IGNORECASE),
    re.compile(r"\bpart(?:ie)?\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"\bs(\d+)\b", re.IGNORECASE),
)

_CATALOGUE_LINK_RE = re.compile(
    r'href=["\'](?:https?://[^"\']+)?/catalogue/([a-z0-9][a-z0-9_-]*)/?["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_CATALOGUE_SLUG_ONLY_RE = re.compile(r"/catalogue/([a-z0-9][a-z0-9_-]{1,80})/?", re.IGNORECASE)
_ANCHOR_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.IGNORECASE | re.DOTALL)
_ATTR_ACTION_RE = re.compile(r'action=["\']([^"\']*)["\']', re.IGNORECASE)
_INPUT_NAME_RE = re.compile(r'<input\b[^>]*name=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)
_HTML_LANG_RE = re.compile(r'<html\b[^>]*\blang=["\']([a-zA-Z_-]+)["\']', re.IGNORECASE)
_OG_LOCALE_RE = re.compile(
    r'<meta\b[^>]*property=["\']og:locale["\'][^>]*content=["\']([a-zA-Z_-]+)["\']',
    re.IGNORECASE,
)
_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style|noscript|svg)\b[^>]*>.*?</(?:script|style|noscript|svg)>", re.IGNORECASE | re.DOTALL)
_HTML_STRIP_RE = re.compile(r"<[^>]+>")

_FRENCH_MARKERS: frozenset[str] = frozenset(
    {
        "accueil",
        "catalogue",
        "saison",
        "rechercher",
        "recherche",
        "derniers",
        "dernieres",
        "ajouts",
        "vostfr",
        "vf",
        "regarder",
        "voir",
        "les",
        "des",
        "une",
        "pour",
        "avec",
        "dans",
        "sur",
        "tous",
        "toutes",
        "plus",
        "vous",
        "notre",
        "sorties",
        "aujourdhui",
        "semaine",
        "gratuit",
        "francais",
    }
)

_ENGLISH_MARKERS: frozenset[str] = frozenset(
    {
        "home",
        "browse",
        "schedule",
        "season",
        "search",
        "latest",
        "watch",
        "sub",
        "dub",
        "subbed",
        "dubbed",
        "trending",
        "popular",
        "ongoing",
        "completed",
        "episodes",
        "the",
        "and",
        "for",
        "with",
        "from",
        "this",
        "that",
        "your",
        "all",
        "most",
        "top",
        "new",
        "recently",
        "updated",
        "english",
    }
)

_SEARCH_PARAM_PRIORITY = ("keyword", "q", "query", "search", "s", "term", "k")


def normalize_lang_pref(lang: str) -> str:
    """Normalize any user/legacy language preference into canonical ``'original'`` or ``'dub'``."""
    raw = str(lang or "").strip().lower()
    if raw in ("dub", "vf", "fr", "en_dub", "dubbed"):
        return "dub"
    return "original"


def lang_labels_for_site(site_lang: str) -> dict[str, str]:
    """Return UI selector labels & tooltips appropriate for the site's primary language."""
    norm = str(site_lang or "").strip().lower()
    if norm == "fr":
        return {
            "site_lang": "fr",
            "primary_label": "VOSTFR",
            "dub_label": "VF",
            "primary_tooltip": "Original audio with French subtitles (VOSTFR)",
            "dub_tooltip": "French dub (VF)",
        }
    if norm == "en":
        return {
            "site_lang": "en",
            "primary_label": "SUB",
            "dub_label": "DUB",
            "primary_tooltip": "Original audio with English subtitles (SUB)",
            "dub_tooltip": "English dub (DUB)",
        }
    return {
        "site_lang": "",
        "primary_label": "",
        "dub_label": "",
        "primary_tooltip": "",
        "dub_tooltip": "",
    }


def detect_html_language(html_text: str, url: str = "") -> str:
    """Detect whether an HTML page is mostly French (``'fr'``) or English (``'en'``)."""
    fr_score = 0
    en_score = 0

    if html_text:
        m_lang = _HTML_LANG_RE.search(html_text)
        if m_lang:
            code = m_lang.group(1).strip().lower()
            if code.startswith("fr"):
                fr_score += 8
            elif code.startswith("en"):
                en_score += 8

        m_og = _OG_LOCALE_RE.search(html_text)
        if m_og:
            loc = m_og.group(1).strip().lower()
            if loc.startswith("fr"):
                fr_score += 5
            elif loc.startswith("en"):
                en_score += 5

        visible = _SCRIPT_STYLE_RE.sub(" ", html_text)
        visible = html_mod.unescape(_HTML_STRIP_RE.sub(" ", visible))
        # Count accented French characters as a strong signal (pure ASCII escape literal)
        _fr_accents = "\u00e9\u00e8\u00ea\u00eb\u00e0\u00e2\u00f9\u00fb\u00e7\u00f4\u00ee\u00ef\u00c9\u00c8\u00ca\u00cb\u00c0\u00c2\u00d9\u00db\u00c7\u00d4\u00ce\u00cf"
        accent_hits = sum(1 for ch in visible if ch in _fr_accents)
        if accent_hits >= 4:
            fr_score += min(12, accent_hits // 2)

        folded = unicodedata.normalize("NFKD", visible).encode("ascii", "ignore").decode("ascii").lower()
        tokens = re.findall(r"[a-z]{2,20}", folded)[:1200]
        for tok in tokens:
            if tok in _FRENCH_MARKERS:
                fr_score += 1
            if tok in _ENGLISH_MARKERS:
                en_score += 1

        # Strong catalogue/French route markers in HTML
        low_html = html_text.lower()
        if "/catalogue/" in low_html and ("vostfr" in low_html or "/saison" in low_html):
            fr_score += 10

    if fr_score == 0 and en_score == 0 and url:
        host = (urlparse(url).hostname or "").lower()
        if host.endswith(".fr"):
            return "fr"
        return "en"

    return "fr" if fr_score > en_score else "en"


def detect_search_template_from_html(base_url: str, html_text: str) -> str:
    """Inspect HTML forms to infer a site's search URL template containing ``{query}``."""
    if not html_text or not base_url:
        return ""
    for m_form in _FORM_RE.finditer(html_text):
        attrs = m_form.group(1) or ""
        body = m_form.group(2) or ""
        input_names = [n.strip() for n in _INPUT_NAME_RE.findall(body)]
        matched_param = ""
        for cand in _SEARCH_PARAM_PRIORITY:
            for nm in input_names:
                if nm.lower() == cand:
                    matched_param = nm
                    break
            if matched_param:
                break
        if not matched_param:
            continue
        m_act = _ATTR_ACTION_RE.search(attrs)
        action = (m_act.group(1).strip() if m_act else "") or "/"
        resolved = urljoin(base_url.rstrip("/") + "/", action)
        sep = "&" if "?" in resolved else "?"
        return f"{resolved}{sep}{matched_param}={{query}}"
    return ""


def _normalize_match_text(text: str) -> str:
    cleaned = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()
    return cleaned


def score_catalogue_candidate(
    slug: str,
    label: str,
    target_titles: list[str],
) -> float:
    """Compute fuzzy match confidence [0.0..1.0] between a site entry and target titles."""
    slug_norm = _normalize_match_text(slug.replace("-", " ").replace("_", " "))
    label_norm = _normalize_match_text(label)
    cand_forms = [f for f in (slug_norm, label_norm) if f]
    if not cand_forms:
        return 0.0

    best = 0.0
    for raw_t in target_titles:
        t_slug, _ = slugify_anime_title(raw_t)
        t_norm = _normalize_match_text(t_slug.replace("-", " "))
        if not t_norm:
            continue
        t_tokens = set(t_norm.split())
        for c_form in cand_forms:
            if c_form == t_norm:
                return 1.0
            c_tokens = set(c_form.split())
            seq = difflib.SequenceMatcher(None, t_norm, c_form).ratio()
            inter = len(t_tokens & c_tokens)
            union = max(1, len(t_tokens | c_tokens))
            jaccard = inter / union
            min_len = max(1, min(len(t_tokens), len(c_tokens)))
            subset_ratio = inter / min_len
            contain_bonus = 0.0
            if len(t_norm) >= 4 and len(c_form) >= 4 and (t_norm in c_form or c_form in t_norm):
                contain_bonus = 0.28 if (t_norm.startswith(c_form) or c_form.startswith(t_norm)) else 0.20
            elif inter >= 2 and subset_ratio >= 0.99:
                contain_bonus = 0.22
            score = min(1.0, 0.50 * seq + 0.35 * jaccard + 0.15 * subset_ratio + contain_bonus)
            if score > best:
                best = score
    return best


def extract_catalogue_candidates_from_html(html_text: str) -> list[tuple[str, str]]:
    """Extract (slug, label) pairs from catalogue-style search HTML fragments."""
    if not html_text:
        return []
    found: dict[str, str] = {}
    for m in _CATALOGUE_LINK_RE.finditer(html_text):
        slug = m.group(1).strip().lower()
        if not slug or slug in ("search", "index", "index.php"):
            continue
        raw_lbl = html_mod.unescape(_HTML_STRIP_RE.sub(" ", m.group(2) or ""))
        lbl = re.sub(r"\s+", " ", raw_lbl).strip()
        if slug not in found or len(lbl) > len(found[slug]):
            found[slug] = lbl
    for m in _CATALOGUE_SLUG_ONLY_RE.finditer(html_text):
        slug = m.group(1).strip().lower()
        if slug and slug not in found and slug not in ("search", "index", "index.php"):
            found[slug] = slug.replace("-", " ")
    return list(found.items())


def extract_generic_links_from_html(base_url: str, html_text: str) -> list[tuple[str, str]]:
    """Extract candidate (absolute_url, label) pairs from any site's search result HTML."""
    if not html_text or not base_url:
        return []
    base_host = (urlparse(base_url).hostname or "").lower()
    out: dict[str, str] = {}
    for m in _ANCHOR_LINK_RE.finditer(html_text):
        href = (m.group(1) or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url.rstrip("/") + "/", href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if base_host and (parsed.hostname or "").lower() != base_host:
            continue
        path_low = parsed.path.lower().strip("/")
        if not path_low or path_low in ("home", "login", "register", "search", "contact", "dmca", "privacy", "terms"):
            continue
        raw_lbl = html_mod.unescape(_HTML_STRIP_RE.sub(" ", m.group(2) or ""))
        lbl = re.sub(r"\s+", " ", raw_lbl).strip()
        if len(lbl) < 2:
            continue
        if abs_url not in out or len(lbl) > len(out[abs_url]):
            out[abs_url] = lbl
    return list(out.items())


def default_anime_cache_db_path() -> Path:
    return AppPaths.user_data_dir() / "anime_cache.db"


def slugify_anime_title(title: str) -> tuple[str, int]:
    """Convert an anime title into a URL slug and season number."""
    season = 1
    cleaned = title or ""
    for pat in _SEASON_PATTERNS:
        match = pat.search(cleaned)
        if match:
            try:
                parsed = int(match.group(1))
                if parsed > 0:
                    season = parsed
            except (TypeError, ValueError):
                pass
            cleaned = pat.sub(" ", cleaned)
            break

    normalized = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    return (slug or "unknown", season)


def build_catalogue_url(
    base_url: str,
    slug: str,
    season: int = 1,
    lang: str = "original",
    site_lang: str = "fr",
) -> str:
    """Build `<base_url>/catalogue/<slug>/saison<n>/<route_lang>/` for catalogue-style sites."""
    base = (base_url or "").rstrip("/")
    if not base:
        return ""
    pref = normalize_lang_pref(lang)
    if str(site_lang).lower() == "en":
        route_lang = "dub" if pref == "dub" else "sub"
    else:
        route_lang = "vf" if pref == "dub" else "vostfr"
    clean_slug = slug.strip("/") or "unknown"
    saison_num = max(1, int(season))
    return f"{base}/catalogue/{clean_slug}/saison{saison_num}/{route_lang}/"


def build_generic_search_url(
    base_url: str,
    title: str,
    *,
    lang: str = "original",
    site_lang: str = "en",
    search_template: str = "",
    season: int = 1,
) -> str:
    """Build a direct search or template URL for any generic streaming website."""
    base = (base_url or "").strip()
    if not base:
        return ""
    pref = normalize_lang_pref(lang)
    slug, parsed_season = slugify_anime_title(title)
    eff_season = season if season > 1 else parsed_season
    lang_tok = ("vf" if pref == "dub" else "vostfr") if site_lang == "fr" else ("dub" if pref == "dub" else "sub")

    if "{query}" in base or "{slug}" in base:
        q_str = title if "{lang}" in base or pref != "dub" else f"{title} {lang_tok}"
        return (
            base.replace("{query}", quote_plus(q_str))
            .replace("{slug}", slug)
            .replace("{season}", str(max(1, eff_season)))
            .replace("{lang}", lang_tok)
        )

    query_text = f"{title} {lang_tok}" if pref == "dub" else title
    if search_template and "{query}" in search_template:
        return search_template.replace("{query}", quote_plus(query_text))

    clean_base = base.rstrip("/")
    return f"{clean_base}/search?q={quote_plus(query_text)}"


@dataclass
class SiteProfile:
    """Cached language and URL-routing profile detected for a configured streaming website."""

    base_url: str
    site_lang: str  # 'fr' | 'en' | ''
    site_mode: str  # 'catalogue' | 'search_form' | 'template' | 'generic' | 'none'
    search_template: str = ""
    checked_at: float = 0.0


@dataclass
class ProbeEntry:
    """Probe state for a single language route."""

    url: str
    available: bool
    http_status: int
    cloudflare_fallback: bool
    cached: bool = False
    checked_at: float = 0.0


@dataclass
class StreamResolution:
    """Combined original + dub resolution and preferred launch URL for an anime."""

    slug: str
    season: int
    original_url: str
    dub_url: str
    original_available: bool
    dub_available: bool
    original_status: int
    dub_status: int
    cloudflare_fallback: bool
    preferred_lang: str  # 'original' | 'dub'
    launch_url: str
    site_lang: str = "en"  # 'fr' | 'en' | ''
    site_mode: str = "generic"
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        labels = lang_labels_for_site(self.site_lang)
        pref_label = labels["dub_label"] if self.preferred_lang == "dub" else labels["primary_label"]
        return {
            "slug": self.slug,
            "season": self.season,
            "original_url": self.original_url,
            "dub_url": self.dub_url,
            "original_available": self.original_available,
            "dub_available": self.dub_available,
            "original_status": self.original_status,
            "dub_status": self.dub_status,
            "cloudflare_fallback": self.cloudflare_fallback,
            "preferred_lang": self.preferred_lang,
            "preferred_lang_label": pref_label,
            "site_lang": self.site_lang,
            "site_mode": self.site_mode,
            "launch_url": self.launch_url,
            "cached": self.cached,
        }


def launch_browser_url(
    url: str,
    runner: Callable[[list[str]], Any] | None = None,
) -> bool:
    """Open URL in user's default browser via ``xdg-open``."""
    if not url:
        return False
    cmd = ["xdg-open", url]
    try:
        if runner is not None:
            runner(cmd)
        else:
            subprocess.Popen(
                cmd,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return True
    except Exception:
        logger.exception("Failed launching browser for URL: %s", url)
        return False


class AnimeStreamProbe:
    """Universal SQLite-cached HTTP probe & language detector for any anime streaming website."""

    def __init__(
        self,
        base_url: str = DEFAULT_ANIME_SITE_URL,
        db_path: Path | str | None = None,
        session: aiohttp.ClientSession | None = None,
        ttl_seconds: float = PROBE_CACHE_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.db_path = Path(db_path) if db_path is not None else default_anime_cache_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._session = session
        self._owns_session = session is None
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock or time.time
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._site_profile: SiteProfile | None = None

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS probe_cache (
                    cache_key TEXT PRIMARY KEY,
                    base_url TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    season INTEGER NOT NULL,
                    lang TEXT NOT NULL,
                    target_url TEXT NOT NULL,
                    available INTEGER NOT NULL,
                    http_status INTEGER NOT NULL,
                    cloudflare_fallback INTEGER NOT NULL,
                    checked_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS anime_preferences (
                    mal_id INTEGER PRIMARY KEY,
                    preferred_lang TEXT NOT NULL,
                    custom_slug TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS site_profiles (
                    base_url TEXT PRIMARY KEY,
                    site_lang TEXT NOT NULL,
                    site_mode TEXT NOT NULL,
                    search_template TEXT NOT NULL DEFAULT '',
                    checked_at REAL NOT NULL
                )
                """
            )

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    async def close_async(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None
        self.close()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=10.0)
            self._session = aiohttp.ClientSession(timeout=timeout)
            self._owns_session = True
        return self._session

    def set_base_url(self, base_url: str) -> None:
        cleaned = (base_url or "").strip().rstrip("/")
        if cleaned != self.base_url:
            self.base_url = cleaned
            self._site_profile = None

    def get_cached_site_profile(self) -> SiteProfile:
        """Return currently cached site profile without network I/O."""
        if not self.base_url:
            return SiteProfile(base_url="", site_lang="", site_mode="none")
        if self._site_profile is not None and self._site_profile.base_url == self.base_url:
            return self._site_profile
        row = self._conn.execute(
            "SELECT * FROM site_profiles WHERE base_url = ?",
            (self.base_url,),
        ).fetchone()
        if row is not None:
            prof = SiteProfile(
                base_url=str(row["base_url"]),
                site_lang=str(row["site_lang"]),
                site_mode=str(row["site_mode"]),
                search_template=str(row["search_template"] or ""),
                checked_at=float(row["checked_at"]),
            )
            self._site_profile = prof
            return prof
        if "{query}" in self.base_url or "{slug}" in self.base_url:
            return SiteProfile(
                base_url=self.base_url,
                site_lang=detect_html_language("", self.base_url),
                site_mode="template",
            )
        return SiteProfile(
            base_url=self.base_url,
            site_lang=detect_html_language("", self.base_url),
            site_mode="generic",
        )

    def _save_site_profile(self, profile: SiteProfile) -> None:
        self._site_profile = profile
        if not profile.base_url:
            return
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO site_profiles (base_url, site_lang, site_mode, search_template, checked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(base_url) DO UPDATE SET
                    site_lang = excluded.site_lang,
                    site_mode = excluded.site_mode,
                    search_template = excluded.search_template,
                    checked_at = excluded.checked_at
                """,
                (
                    profile.base_url,
                    profile.site_lang,
                    profile.site_mode,
                    profile.search_template,
                    float(profile.checked_at),
                ),
            )

    def _has_catalogue_history_for_base(self) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM probe_cache WHERE base_url = ? AND target_url LIKE '%/catalogue/%' LIMIT 1",
            (self.base_url,),
        ).fetchone()
        return row is not None

    async def detect_site_profile(self, force_refresh: bool = False) -> SiteProfile:
        """Fetch homepage once (24h cached) to detect French vs English text and URL layout."""
        if not self.base_url:
            self._site_profile = SiteProfile(base_url="", site_lang="", site_mode="none")
            return self._site_profile

        now = float(self._clock())
        if not force_refresh:
            row = self._conn.execute(
                "SELECT * FROM site_profiles WHERE base_url = ?",
                (self.base_url,),
            ).fetchone()
            if row is not None and (now - float(row["checked_at"])) < SITE_PROFILE_TTL_SECONDS:
                prof = SiteProfile(
                    base_url=str(row["base_url"]),
                    site_lang=str(row["site_lang"]),
                    site_mode=str(row["site_mode"]),
                    search_template=str(row["search_template"] or ""),
                    checked_at=float(row["checked_at"]),
                )
                self._site_profile = prof
                return prof

        is_template = "{query}" in self.base_url or "{slug}" in self.base_url
        fetch_root = self.base_url
        if is_template:
            parsed = urlparse(self.base_url)
            fetch_root = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""

        html_body = ""
        http_status = 0
        if fetch_root:
            session = await self._get_session()
            headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SmartWidgets/1.0"}
            try:
                async with session.get(fetch_root, allow_redirects=True, headers=headers) as resp:
                    http_status = int(resp.status)
                    if 200 <= http_status < 400:
                        html_body = (await resp.text(errors="replace"))[:120_000]
            except Exception as exc:
                logger.debug("Site profile homepage probe failed for %s: %s", fetch_root, exc)

        # If homepage succeeded, classify language & routing layout from real page HTML
        if html_body:
            site_lang = detect_html_language(html_body, fetch_root)
            if is_template:
                prof = SiteProfile(self.base_url, site_lang, "template", "", now)
            elif "/catalogue/" in html_body.lower():
                prof = SiteProfile(self.base_url, site_lang, "catalogue", "", now)
            else:
                search_tmpl = detect_search_template_from_html(fetch_root, html_body)
                mode = "search_form" if search_tmpl else "generic"
                prof = SiteProfile(self.base_url, site_lang, mode, search_tmpl, now)
            self._save_site_profile(prof)
            return prof

        # Fallback if homepage returned 403/503 or failed: check /catalogue/ once
        if not is_template and fetch_root:
            session = await self._get_session()
            headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SmartWidgets/1.0"}
            try:
                async with session.get(f"{fetch_root}/catalogue/", allow_redirects=True, headers=headers) as resp:
                    if 200 <= resp.status < 400:
                        cat_html = (await resp.text(errors="replace"))[:80_000]
                        site_lang = detect_html_language(cat_html, fetch_root)
                        prof = SiteProfile(self.base_url, site_lang, "catalogue", "", now)
                        self._save_site_profile(prof)
                        return prof
            except Exception:
                pass

        # Preserve previously cached profile if still in SQLite, or infer from history/TLD
        prev = self._conn.execute(
            "SELECT * FROM site_profiles WHERE base_url = ?",
            (self.base_url,),
        ).fetchone()
        if prev is not None:
            prof = SiteProfile(
                base_url=str(prev["base_url"]),
                site_lang=str(prev["site_lang"]),
                site_mode=str(prev["site_mode"]),
                search_template=str(prev["search_template"] or ""),
                checked_at=now,
            )
            self._site_profile = prof
            return prof

        if not is_template and self._has_catalogue_history_for_base():
            prof = SiteProfile(self.base_url, "fr", "catalogue", "", now)
            self._site_profile = prof
            return prof

        fallback_mode = "template" if is_template else "generic"
        fallback_lang = detect_html_language("", self.base_url)
        prof = SiteProfile(self.base_url, fallback_lang, fallback_mode, "", now)
        if http_status > 0:
            self._save_site_profile(prof)
        else:
            self._site_profile = prof
        return prof

    def get_preferred_lang(self, mal_id: int) -> str:
        row = self._conn.execute(
            "SELECT preferred_lang FROM anime_preferences WHERE mal_id = ?",
            (int(mal_id),),
        ).fetchone()
        if row and row["preferred_lang"]:
            return normalize_lang_pref(str(row["preferred_lang"]))
        return "original"

    def set_preferred_lang(self, mal_id: int, lang: str) -> str:
        norm = normalize_lang_pref(lang)
        now = float(self._clock())
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO anime_preferences (mal_id, preferred_lang, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(mal_id) DO UPDATE SET
                    preferred_lang = excluded.preferred_lang,
                    updated_at = excluded.updated_at
                """,
                (int(mal_id), norm, now),
            )
        return norm

    def get_custom_slug(self, mal_id: int) -> str:
        row = self._conn.execute(
            "SELECT custom_slug FROM anime_preferences WHERE mal_id = ?",
            (int(mal_id),),
        ).fetchone()
        if row and row["custom_slug"]:
            return str(row["custom_slug"]).strip().lower()
        return ""

    def set_custom_slug(self, mal_id: int, slug: str) -> None:
        clean = (slug or "").strip().lower().strip("/")
        if not clean or clean == "unknown":
            return
        now = float(self._clock())
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO anime_preferences (mal_id, preferred_lang, custom_slug, updated_at)
                VALUES (?, 'original', ?, ?)
                ON CONFLICT(mal_id) DO UPDATE SET
                    custom_slug = excluded.custom_slug,
                    updated_at = excluded.updated_at
                """,
                (int(mal_id), clean, now),
            )

    def _cache_key(self, slug: str, season: int, lang: str) -> str:
        return f"{self.base_url}|{slug}|{season}|{lang}"

    def _read_cached_probe(self, slug: str, season: int, lang: str) -> ProbeEntry | None:
        key = self._cache_key(slug, season, lang)
        row = self._conn.execute(
            "SELECT * FROM probe_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        age = float(self._clock()) - float(row["checked_at"])
        if age >= self.ttl_seconds:
            return None
        return ProbeEntry(
            url=str(row["target_url"]),
            available=bool(row["available"]),
            http_status=int(row["http_status"]),
            cloudflare_fallback=bool(row["cloudflare_fallback"]),
            cached=True,
            checked_at=float(row["checked_at"]),
        )

    def _write_cached_probe(
        self,
        slug: str,
        season: int,
        lang: str,
        entry: ProbeEntry,
    ) -> None:
        key = self._cache_key(slug, season, lang)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO probe_cache (
                    cache_key, base_url, slug, season, lang, target_url,
                    available, http_status, cloudflare_fallback, checked_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    target_url = excluded.target_url,
                    available = excluded.available,
                    http_status = excluded.http_status,
                    cloudflare_fallback = excluded.cloudflare_fallback,
                    checked_at = excluded.checked_at
                """,
                (
                    key,
                    self.base_url,
                    slug,
                    int(season),
                    lang,
                    entry.url,
                    1 if entry.available else 0,
                    int(entry.http_status),
                    1 if entry.cloudflare_fallback else 0,
                    float(entry.checked_at),
                ),
            )

    async def probe_catalogue_route(
        self,
        slug: str,
        season: int = 1,
        lang: str = "original",
        site_lang: str = "fr",
        force_refresh: bool = False,
    ) -> ProbeEntry:
        """Probe a single catalogue route (cached for 6h in SQLite)."""
        norm_lang = normalize_lang_pref(lang)
        if not force_refresh:
            cached = self._read_cached_probe(slug, season, norm_lang)
            if cached is not None:
                return cached

        target_url = build_catalogue_url(
            self.base_url, slug, season=season, lang=norm_lang, site_lang=site_lang
        )
        now = float(self._clock())
        session = await self._get_session()

        available = False
        http_status = 0
        cloudflare_fallback = False

        try:
            async with session.get(
                target_url,
                allow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SmartWidgets/1.0"},
            ) as resp:
                http_status = int(resp.status)
                if 200 <= http_status < 400:
                    available = True
                elif http_status in (403, 503):
                    available = True
                    cloudflare_fallback = True
                else:
                    available = False
        except Exception as exc:
            logger.debug("Probe error for %s: %s", target_url, exc)
            available = True
            cloudflare_fallback = True
            http_status = 0

        entry = ProbeEntry(
            url=target_url,
            available=available,
            http_status=http_status,
            cloudflare_fallback=cloudflare_fallback,
            cached=False,
            checked_at=now,
        )
        if http_status > 0:
            self._write_cached_probe(slug, season, norm_lang, entry)
        return entry

    async def search_catalogue_slug(self, titles: list[str]) -> str | None:
        """Search a catalogue-style streaming site when direct slug guesses return 404."""
        queries: list[str] = []
        seen_q: set[str] = set()
        for t in titles:
            slug_part, _ = slugify_anime_title(t)
            norm = _normalize_match_text(slug_part.replace("-", " "))
            if not norm:
                continue
            words = norm.split()
            for q in (norm, " ".join(words[:3]), words[0] if len(words[0]) >= 4 else ""):
                q_clean = q.strip()
                if len(q_clean) >= 3 and q_clean not in seen_q:
                    seen_q.add(q_clean)
                    queries.append(q_clean)
            if len(queries) >= 4:
                break

        if not queries:
            return None

        session = await self._get_session()
        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SmartWidgets/1.0",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{self.base_url}/catalogue/",
        }
        discovered: dict[str, str] = {}
        for query in queries[:3]:
            try:
                async with session.post(
                    f"{self.base_url}/template-php/defaut/fetch.php",
                    data={"query": query},
                    headers=headers,
                ) as resp:
                    if 200 <= resp.status < 300:
                        body = await resp.text(errors="replace")
                        for slug, lbl in extract_catalogue_candidates_from_html(body):
                            if slug not in discovered or len(lbl) > len(discovered[slug]):
                                discovered[slug] = lbl
            except Exception as exc:
                logger.debug("Catalogue AJAX search error for %r: %s", query, exc)

            if not discovered:
                try:
                    async with session.get(
                        f"{self.base_url}/catalogue/?search={quote_plus(query)}",
                        headers=headers,
                    ) as resp:
                        if 200 <= resp.status < 300:
                            body = await resp.text(errors="replace")
                            for slug, lbl in extract_catalogue_candidates_from_html(body):
                                if slug not in discovered or len(lbl) > len(discovered[slug]):
                                    discovered[slug] = lbl
                except Exception as exc:
                    logger.debug("Catalogue GET search error for %r: %s", query, exc)

            if discovered:
                break

        if not discovered:
            return None

        best_slug: str | None = None
        best_score = 0.0
        for slug, lbl in discovered.items():
            sc = score_catalogue_candidate(slug, lbl, titles)
            if sc > best_score:
                best_score = sc
                best_slug = slug

        if best_slug and best_score >= 0.52:
            logger.info(
                "Smart catalogue fallback matched %r -> slug=%r (score=%.2f)",
                titles[0] if titles else "",
                best_slug,
                best_score,
            )
            return best_slug
        return None

    async def _resolve_generic_site(
        self,
        mal_id: int,
        titles: list[str],
        profile: SiteProfile,
        preferred: str,
        force_refresh: bool = False,
    ) -> StreamResolution:
        """Resolve watch/search URLs for any generic, search-form, or template website."""
        primary_title = titles[0] if titles else "unknown"
        slug, season = slugify_anime_title(primary_title)

        orig_search = build_generic_search_url(
            self.base_url,
            primary_title,
            lang="original",
            site_lang=profile.site_lang,
            search_template=profile.search_template,
            season=season,
        )
        dub_search = build_generic_search_url(
            self.base_url,
            primary_title,
            lang="dub",
            site_lang=profile.site_lang,
            search_template=profile.search_template,
            season=season,
        )

        # Check SQLite cache for resolved direct page URL on this site
        if not force_refresh:
            cached_orig = self._read_cached_probe(slug, season, "original")
            cached_dub = self._read_cached_probe(slug, season, "dub")
            if cached_orig is not None and cached_dub is not None:
                launch = cached_dub.url if preferred == "dub" else cached_orig.url
                return StreamResolution(
                    slug=slug,
                    season=season,
                    original_url=cached_orig.url,
                    dub_url=cached_dub.url,
                    original_available=True,
                    dub_available=True,
                    original_status=cached_orig.http_status,
                    dub_status=cached_dub.http_status,
                    cloudflare_fallback=(
                        cached_orig.cloudflare_fallback or cached_dub.cloudflare_fallback
                    ),
                    preferred_lang=preferred,
                    launch_url=launch,
                    site_lang=profile.site_lang,
                    site_mode=profile.site_mode,
                    cached=True,
                )

        orig_url = orig_search
        dub_url = dub_search
        http_status = 0
        cf_fallback = False
        now = float(self._clock())

        # For search_form sites, optionally inspect search HTML to find a direct series page link
        if profile.site_mode == "search_form" and orig_search:
            session = await self._get_session()
            headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SmartWidgets/1.0"}
            try:
                async with session.get(orig_search, allow_redirects=True, headers=headers) as resp:
                    http_status = int(resp.status)
                    if 200 <= http_status < 400:
                        body = (await resp.text(errors="replace"))[:120_000]
                        links = extract_generic_links_from_html(self.base_url, body)
                        best_url = ""
                        best_score = 0.0
                        for cand_url, lbl in links:
                            path_slug = urlparse(cand_url).path.strip("/").split("/")[-1]
                            sc = score_catalogue_candidate(path_slug, lbl, titles)
                            if sc > best_score:
                                best_score = sc
                                best_url = cand_url
                        if best_url and best_score >= 0.62:
                            orig_url = best_url
                    elif http_status in (403, 503):
                        cf_fallback = True
            except Exception as exc:
                logger.debug("Generic site search probe error for %s: %s", orig_search, exc)

        if http_status > 0:
            self._write_cached_probe(
                slug,
                season,
                "original",
                ProbeEntry(orig_url, True, http_status, cf_fallback, False, now),
            )
            self._write_cached_probe(
                slug,
                season,
                "dub",
                ProbeEntry(dub_url, True, http_status, cf_fallback, False, now),
            )

        launch = dub_url if preferred == "dub" else orig_url
        return StreamResolution(
            slug=slug,
            season=season,
            original_url=orig_url,
            dub_url=dub_url,
            original_available=True,
            dub_available=True,
            original_status=http_status,
            dub_status=http_status,
            cloudflare_fallback=cf_fallback,
            preferred_lang=preferred,
            launch_url=launch,
            site_lang=profile.site_lang,
            site_mode=profile.site_mode,
            cached=False,
        )

    async def resolve_anime(
        self,
        mal_id: int,
        title: str,
        force_refresh: bool = False,
        fallback_titles: list[str] | None = None,
    ) -> StreamResolution:
        """Resolve original & dub routes plus preferred launch URL for any configured site."""
        preferred = self.get_preferred_lang(mal_id)
        primary_slug, primary_season = slugify_anime_title(title)

        if not self.base_url:
            mal_url = f"https://myanimelist.net/anime/{int(mal_id)}"
            return StreamResolution(
                slug=primary_slug,
                season=primary_season,
                original_url=mal_url,
                dub_url=mal_url,
                original_available=False,
                dub_available=False,
                original_status=0,
                dub_status=0,
                cloudflare_fallback=False,
                preferred_lang=preferred,
                launch_url=mal_url,
                site_lang="",
                site_mode="none",
                cached=False,
            )

        profile = await self.detect_site_profile(force_refresh=force_refresh)

        raw_candidates: list[str] = [title]
        if fallback_titles:
            raw_candidates.extend(fallback_titles)

        if profile.site_mode != "catalogue":
            return await self._resolve_generic_site(
                mal_id, raw_candidates, profile, preferred, force_refresh=force_refresh
            )

        # Catalogue-route site: learned slug -> direct slug probes -> fuzzy search fallback
        candidates: list[tuple[str, int]] = []
        seen_pairs: set[tuple[str, int]] = set()

        learned_slug = self.get_custom_slug(mal_id)
        if learned_slug:
            pair = (learned_slug, primary_season)
            seen_pairs.add(pair)
            candidates.append(pair)

        for cand_title in raw_candidates:
            if not (cand_title or "").strip():
                continue
            pair = slugify_anime_title(cand_title)
            if pair[0] != "unknown" and pair not in seen_pairs:
                seen_pairs.add(pair)
                candidates.append(pair)
        if not candidates:
            candidates.append((primary_slug, primary_season))

        async def _probe_pair(slug: str, season: int) -> StreamResolution:
            orig_entry = await self.probe_catalogue_route(
                slug, season, "original", site_lang=profile.site_lang, force_refresh=force_refresh
            )
            dub_entry = await self.probe_catalogue_route(
                slug, season, "dub", site_lang=profile.site_lang, force_refresh=force_refresh
            )

            if preferred == "dub" and dub_entry.available:
                launch_url = dub_entry.url
            elif orig_entry.available:
                launch_url = orig_entry.url
            elif dub_entry.available:
                launch_url = dub_entry.url
            else:
                launch_url = dub_entry.url if preferred == "dub" else orig_entry.url

            return StreamResolution(
                slug=slug,
                season=season,
                original_url=orig_entry.url,
                dub_url=dub_entry.url,
                original_available=orig_entry.available,
                dub_available=dub_entry.available,
                original_status=orig_entry.http_status,
                dub_status=dub_entry.http_status,
                cloudflare_fallback=(
                    orig_entry.cloudflare_fallback or dub_entry.cloudflare_fallback
                ),
                preferred_lang=preferred,
                launch_url=launch_url,
                site_lang=profile.site_lang,
                site_mode=profile.site_mode,
                cached=(orig_entry.cached and dub_entry.cached),
            )

        first_result: StreamResolution | None = None
        for slug, season in candidates:
            res = await _probe_pair(slug, season)
            if first_result is None:
                first_result = res
            if res.original_available or res.dub_available:
                return res

        discovered_slug = await self.search_catalogue_slug(raw_candidates)
        if discovered_slug:
            for try_season in (primary_season, 1) if primary_season > 1 else (1,):
                if (discovered_slug, try_season) in seen_pairs:
                    continue
                res = await _probe_pair(discovered_slug, try_season)
                if res.original_available or res.dub_available:
                    self.set_custom_slug(mal_id, discovered_slug)
                    return res

        assert first_result is not None
        return first_result
