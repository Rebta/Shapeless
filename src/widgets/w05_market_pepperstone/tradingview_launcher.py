"""3-tier Linux TradingView launcher with Pepperstone symbol deep-linking.

Tier 1: Check ``xdg-mime query default x-scheme-handler/tradingview``; if registered,
        launch ``xdg-open tradingview://chart?symbol=PEPPERSTONE:{SYMBOL}&interval={TF}``.
Tier 2: Fallback to ``shutil.which("tradingview")`` desktop binary.
Tier 3: Fallback to ``xdg-open https://www.tradingview.com/chart/?symbol=PEPPERSTONE:{SYMBOL}&interval={TF}``.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

TV_INTERVAL_MAP: dict[str, str] = {
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "2h": "120",
    "4h": "240",
    "1d": "1D",
    "1w": "1W",
}

CommandResult = tuple[int, str, str]
RunCommandFn = Callable[[list[str]], CommandResult]
SpawnCommandFn = Callable[[list[str]], bool]
WhichFn = Callable[[str], str | None]


@dataclass(frozen=True)
class LaunchResult:
    """Structured outcome returned by :func:`launch_tradingview`."""

    tier: str
    command: list[str]
    target: str
    launched: bool


def normalize_pepperstone_symbol(symbol: str) -> str:
    clean = symbol.strip().upper()
    if ":" in clean:
        clean = clean.split(":", 1)[1]
    return clean or "XAUUSD"


def to_tradingview_interval(timeframe: str) -> str:
    tf = timeframe.strip().lower()
    return TV_INTERVAL_MAP.get(tf, "60")


def build_tradingview_deep_link(symbol: str, timeframe: str) -> str:
    sym = normalize_pepperstone_symbol(symbol)
    interval = to_tradingview_interval(timeframe)
    return f"tradingview://chart?symbol=PEPPERSTONE:{sym}&interval={interval}"


def build_tradingview_web_url(symbol: str, timeframe: str) -> str:
    sym = normalize_pepperstone_symbol(symbol)
    interval = to_tradingview_interval(timeframe)
    return f"https://www.tradingview.com/chart/?symbol=PEPPERSTONE:{sym}&interval={interval}"


def _default_run_cmd(cmd: list[str]) -> CommandResult:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=5)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except Exception as exc:
        logger.debug("Command %s failed: %s", cmd, exc)
        return 1, "", str(exc)


def _default_spawn_cmd(cmd: list[str]) -> bool:
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception as exc:
        logger.debug("Failed spawning %s: %s", cmd, exc)
        return False


def has_tradingview_scheme_handler(run_cmd: RunCommandFn | None = None) -> bool:
    """Return True if ``x-scheme-handler/tradingview`` has a registered desktop entry."""
    runner = run_cmd or _default_run_cmd
    code, stdout, _stderr = runner(["xdg-mime", "query", "default", "x-scheme-handler/tradingview"])
    return code == 0 and bool(stdout.strip())


def launch_tradingview(
    symbol: str,
    timeframe: str = "1h",
    run_cmd: RunCommandFn | None = None,
    spawn_cmd: SpawnCommandFn | None = None,
    which_fn: WhichFn | None = None,
) -> LaunchResult:
    """Launch TradingView chart using the 3-tier Arch Linux fallback chain."""
    runner = run_cmd or _default_run_cmd
    spawner = spawn_cmd or _default_spawn_cmd
    which = which_fn or shutil.which

    deep_link = build_tradingview_deep_link(symbol, timeframe)
    web_url = build_tradingview_web_url(symbol, timeframe)

    # Tier 1: xdg-mime registered tradingview:// scheme handler
    if has_tradingview_scheme_handler(runner):
        cmd = ["xdg-open", deep_link]
        launched = spawner(cmd)
        return LaunchResult(
            tier="scheme_handler",
            command=cmd,
            target=deep_link,
            launched=launched,
        )

    # Tier 2: tradingview desktop binary on PATH
    tv_bin = which("tradingview")
    if tv_bin:
        cmd = [tv_bin, web_url]
        launched = spawner(cmd)
        return LaunchResult(
            tier="desktop_binary",
            command=cmd,
            target=web_url,
            launched=launched,
        )

    # Tier 3: Web fallback via xdg-open
    cmd = ["xdg-open", web_url]
    launched = spawner(cmd)
    return LaunchResult(
        tier="web_fallback",
        command=cmd,
        target=web_url,
        launched=launched,
    )
