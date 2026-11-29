"""Linux KDE Plasma 6 hardware profiler, AI tier gating, smart GPU/CPU ratio engine, and agy CLI checks."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from core.paths import AppPaths

logger = logging.getLogger(__name__)

AI_TIER_IDS: tuple[str, ...] = ("none", "light", "medium_gpu", "strong_hybrid")


@dataclass(frozen=True)
class HardwareProfile:
    """Snapshot of host compute, memory, GPU VRAM, and storage capabilities."""

    cpu_model: str
    cpu_cores: int
    cpu_threads: int
    has_avx2: bool
    ram_total_gb: float
    ram_available_gb: float
    gpu_name: str
    gpu_vendor: str  # "nvidia" | "amd" | "intel" | "none"
    vram_total_gb: float
    vram_free_gb: float
    disk_free_gb: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TierEvaluation:
    """Evaluated availability, lock reason, resource footprint, and compute split for an AI tier."""

    tier_id: str
    name: str
    subtitle: str
    available: bool
    recommended: bool
    lock_reason: str
    ram_footprint_gb: float
    vram_footprint_gb: float
    disk_footprint_gb: float
    gpu_layers: int
    cpu_threads: int
    gpu_share_pct: int
    cpu_share_pct: int
    supports_cloud_offload: bool
    model_summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read_cpu_info() -> tuple[str, int, int, bool]:
    model = "Unknown CPU"
    logical = max(1, os.cpu_count() or 1)
    physical_ids: set[tuple[str, str]] = set()
    has_avx2 = False
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore")
        cur_phys = ""
        cur_core = ""
        for line in text.splitlines():
            if ":" not in line:
                if cur_phys or cur_core:
                    physical_ids.add((cur_phys, cur_core))
                    cur_phys = ""
                    cur_core = ""
                continue
            key, val = [p.strip() for p in line.split(":", 1)]
            if key == "model name" and model == "Unknown CPU":
                model = val
            elif key == "physical id":
                cur_phys = val
            elif key == "core id":
                cur_core = val
            elif key == "flags" and "avx2" in val.lower().split():
                has_avx2 = True
        if cur_phys or cur_core:
            physical_ids.add((cur_phys, cur_core))
    except Exception:
        pass
    cores = len(physical_ids) if physical_ids else max(1, logical // 2)
    return model, max(1, cores), logical, has_avx2


def _read_mem_info_gb() -> tuple[float, float]:
    total_kb = 0
    avail_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
    except Exception:
        pass
    return round(total_kb / (1024 * 1024), 2), round(avail_kb / (1024 * 1024), 2)


def _probe_nvidia_gpu() -> tuple[str, float, float] | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=2.5,
            text=True,
        ).strip()
        if not out:
            return None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        if len(parts) >= 3:
            name = parts[0]
            total_gb = round(float(parts[1]) / 1024.0, 2)
            free_gb = round(float(parts[2]) / 1024.0, 2)
            return name, total_gb, free_gb
    except Exception:
        return None
    return None


def _probe_sysfs_gpu() -> tuple[str, str, float, float] | None:
    drm_root = Path("/sys/class/drm")
    if not drm_root.is_dir():
        return None
    best: tuple[str, str, float, float] | None = None
    for card in sorted(drm_root.glob("card[0-9]*")):
        dev = card / "device"
        if not dev.is_dir():
            continue
        vendor_file = dev / "vendor"
        vendor_hex = ""
        try:
            vendor_hex = vendor_file.read_text(encoding="utf-8").strip().lower()
        except Exception:
            continue
        vendor = "none"
        if vendor_hex == "0x1002":
            vendor = "amd"
        elif vendor_hex == "0x10de":
            vendor = "nvidia"
        elif vendor_hex == "0x8086":
            vendor = "intel"
        else:
            continue

        total_bytes = 0
        used_bytes = 0
        for cand in ("mem_info_vram_total", "lmem_total_bytes"):
            p = dev / cand
            if p.is_file():
                try:
                    total_bytes = int(p.read_text(encoding="utf-8").strip())
                    break
                except Exception:
                    pass
        for cand in ("mem_info_vram_used", "lmem_used_bytes"):
            p = dev / cand
            if p.is_file():
                try:
                    used_bytes = int(p.read_text(encoding="utf-8").strip())
                    break
                except Exception:
                    pass

        total_gb = round(total_bytes / (1024**3), 2) if total_bytes > 0 else 0.0
        free_gb = round(max(0, total_bytes - used_bytes) / (1024**3), 2) if total_bytes > 0 else 0.0
        name = f"{vendor.upper()} GPU ({card.name})"
        if best is None or total_gb > best[2]:
            best = (name, vendor, total_gb, free_gb)
    return best


def probe_hardware(models_dir: Path | None = None) -> HardwareProfile:
    """Inspect real host CPU, RAM, dedicated GPU VRAM, and free disk space."""
    cpu_model, cpu_cores, cpu_threads, has_avx2 = _read_cpu_info()
    ram_total_gb, ram_avail_gb = _read_mem_info_gb()

    gpu_name = "Integrated / Software"
    gpu_vendor = "none"
    vram_total_gb = 0.0
    vram_free_gb = 0.0

    nv = _probe_nvidia_gpu()
    if nv is not None:
        gpu_name, vram_total_gb, vram_free_gb = nv
        gpu_vendor = "nvidia"
    else:
        sysfs = _probe_sysfs_gpu()
        if sysfs is not None:
            gpu_name, gpu_vendor, vram_total_gb, vram_free_gb = sysfs

    check_dir = models_dir or (AppPaths.user_data_dir() / "models")
    try:
        probe_path = check_dir if check_dir.exists() else check_dir.parent
        probe_path.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(probe_path)
        disk_free_gb = round(usage.free / (1024**3), 2)
    except Exception:
        disk_free_gb = 0.0

    return HardwareProfile(
        cpu_model=cpu_model,
        cpu_cores=cpu_cores,
        cpu_threads=cpu_threads,
        has_avx2=has_avx2,
        ram_total_gb=ram_total_gb,
        ram_available_gb=ram_avail_gb,
        gpu_name=gpu_name,
        gpu_vendor=gpu_vendor,
        vram_total_gb=vram_total_gb,
        vram_free_gb=vram_free_gb,
        disk_free_gb=disk_free_gb,
    )


def compute_smart_hybrid_ratio(
    vram_total_gb: float,
    ram_total_gb: float,
    cpu_cores: int,
    *,
    total_model_layers: int = 36,
    model_size_gb: float = 5.4,
) -> dict[str, int]:
    """Compute optimal GPU layer offload (`-ngl`) and CPU thread cap leaving KDE/gaming headroom.

    Reserves >= 1.5 GB VRAM for KWin/desktop and caps CPU threads so the UI stays locked at 144 Hz.
    """
    usable_vram = max(0.0, float(vram_total_gb) - 1.5)
    raw_gpu_ratio = max(0.0, min(1.0, usable_vram / max(1.0, float(model_size_gb))))
    if usable_vram < 1.5:
        raw_gpu_ratio = 0.0
    gpu_layers = int(round(total_model_layers * raw_gpu_ratio))
    gpu_share_pct = int(round(raw_gpu_ratio * 100.0))
    cpu_share_pct = max(0, 100 - gpu_share_pct)

    # Keep at least 2 physical cores free for KDE compositor + UI responsiveness
    safe_threads = max(2, min(12, max(2, int(cpu_cores) - 2)))
    if ram_total_gb < 16.0:
        safe_threads = min(safe_threads, 4)

    return {
        "gpu_layers": gpu_layers,
        "cpu_threads": safe_threads,
        "gpu_share_pct": gpu_share_pct,
        "cpu_share_pct": cpu_share_pct,
    }


def evaluate_ai_tiers(hw: HardwareProfile) -> list[TierEvaluation]:
    """Evaluate all 4 AI tiers against detected hardware, locking unfit tiers with clear reasons."""
    # Tier 0: No AI
    t_none = TierEvaluation(
        tier_id="none",
        name="No AI",
        subtitle="Zero AI footprint; disables AI Companion and skips all model downloads.",
        available=True,
        recommended=False,
        lock_reason="",
        ram_footprint_gb=0.0,
        vram_footprint_gb=0.0,
        disk_footprint_gb=0.0,
        gpu_layers=0,
        cpu_threads=0,
        gpu_share_pct=0,
        cpu_share_pct=0,
        supports_cloud_offload=False,
        model_summary="Disabled (0 MB)",
    )

    # Tier 1: Lightest AI (Qwen 3.5 2B Q4_K_M, CPU or light GPU + optional Cloud Offload)
    light_ok = hw.ram_total_gb >= 6.0 and hw.disk_free_gb >= 2.5
    light_reasons: list[str] = []
    if hw.ram_total_gb < 6.0:
        light_reasons.append(f"Requires >= 6 GB RAM (detected {hw.ram_total_gb:.1f} GB)")
    if hw.disk_free_gb < 2.5:
        light_reasons.append(f"Requires >= 2.5 GB free disk (detected {hw.disk_free_gb:.1f} GB)")
    light_gpu_layers = 16 if hw.vram_total_gb >= 2.5 else 0
    light_gpu_pct = 55 if light_gpu_layers > 0 else 0
    t_light = TierEvaluation(
        tier_id="light",
        name="Lightest AI",
        subtitle="Compact Qwen 3.5 2B local chat, optional agy CLI cloud offloading for heavy tasks.",
        available=light_ok,
        recommended=False,
        lock_reason="; ".join(light_reasons),
        ram_footprint_gb=1.9 if light_gpu_layers == 0 else 1.1,
        vram_footprint_gb=1.2 if light_gpu_layers > 0 else 0.0,
        disk_footprint_gb=1.8,
        gpu_layers=light_gpu_layers,
        cpu_threads=max(2, min(6, max(2, hw.cpu_cores - 1))),
        gpu_share_pct=light_gpu_pct,
        cpu_share_pct=100 - light_gpu_pct,
        supports_cloud_offload=True,
        model_summary="Qwen 3.5 2B (Q4_K_M) + Optional Cloud CLI",
    )

    # Tier 2: Medium AI (GPU-only Qwen 3.5 4B Q4_K_M)
    med_ok = hw.vram_total_gb >= 4.0 and hw.ram_total_gb >= 8.0 and hw.disk_free_gb >= 4.5
    med_reasons: list[str] = []
    if hw.vram_total_gb < 4.0:
        med_reasons.append(f"Requires >= 4 GB GPU VRAM (detected {hw.vram_total_gb:.1f} GB)")
    if hw.ram_total_gb < 8.0:
        med_reasons.append(f"Requires >= 8 GB RAM (detected {hw.ram_total_gb:.1f} GB)")
    if hw.disk_free_gb < 4.5:
        med_reasons.append(f"Requires >= 4.5 GB free disk (detected {hw.disk_free_gb:.1f} GB)")
    t_med = TierEvaluation(
        tier_id="medium_gpu",
        name="Medium AI (GPU Only)",
        subtitle="Full GPU-resident Qwen 3.5 4B + fast Whisper voice with near-zero CPU overhead.",
        available=med_ok,
        recommended=False,
        lock_reason="; ".join(med_reasons),
        ram_footprint_gb=1.2,
        vram_footprint_gb=3.6,
        disk_footprint_gb=3.4,
        gpu_layers=99,
        cpu_threads=2,
        gpu_share_pct=100,
        cpu_share_pct=0,
        supports_cloud_offload=True,
        model_summary="Qwen 3.5 4B (Q4_K_M) 100% GPU + Whisper Base",
    )

    # Tier 3: Strong AI (Smart Hybrid GPU + CPU ratio)
    hybrid = compute_smart_hybrid_ratio(hw.vram_total_gb, hw.ram_total_gb, hw.cpu_cores)
    has_compute = (hw.vram_total_gb >= 6.0) or (hw.vram_total_gb >= 4.0 and hw.cpu_cores >= 8)
    strong_ok = hw.ram_total_gb >= 16.0 and has_compute and hw.disk_free_gb >= 8.0
    strong_reasons: list[str] = []
    if hw.ram_total_gb < 16.0:
        strong_reasons.append(f"Requires >= 16 GB RAM (detected {hw.ram_total_gb:.1f} GB)")
    if not has_compute:
        strong_reasons.append(
            f"Requires >= 6 GB VRAM or (>= 4 GB VRAM + 8 CPU cores); detected {hw.vram_total_gb:.1f} GB VRAM / {hw.cpu_cores} cores"
        )
    if hw.disk_free_gb < 8.0:
        strong_reasons.append(f"Requires >= 8 GB free disk (detected {hw.disk_free_gb:.1f} GB)")
    t_strong = TierEvaluation(
        tier_id="strong_hybrid",
        name="Strong AI (Smart Hybrid)",
        subtitle="Smart GPU/CPU split with full Qwen 3.5 4B/9B, Memory Brain Dreaming, and Bilingual TTS.",
        available=strong_ok,
        recommended=False,
        lock_reason="; ".join(strong_reasons),
        ram_footprint_gb=round(3.0 + 4.5 * (hybrid["cpu_share_pct"] / 100.0), 1),
        vram_footprint_gb=round(max(2.5, 5.4 * (hybrid["gpu_share_pct"] / 100.0)), 1),
        disk_footprint_gb=6.8,
        gpu_layers=hybrid["gpu_layers"],
        cpu_threads=hybrid["cpu_threads"],
        gpu_share_pct=hybrid["gpu_share_pct"],
        cpu_share_pct=hybrid["cpu_share_pct"],
        supports_cloud_offload=True,
        model_summary=f"Qwen 3.5 Hybrid ({hybrid['gpu_share_pct']}% GPU / {hybrid['cpu_share_pct']}% CPU) + Voice + Dream",
    )

    tiers = [t_none, t_light, t_med, t_strong]
    best_id = "none"
    if t_strong.available:
        best_id = "strong_hybrid"
    elif t_med.available:
        best_id = "medium_gpu"
    elif t_light.available:
        best_id = "light"

    return [
        TierEvaluation(
            **{**asdict(t), "recommended": (t.tier_id == best_id)}
        )
        for t in tiers
    ]


def check_agy_cli(cli_template: str = "agy -p {prompt}") -> dict[str, Any]:
    """Inspect whether the configured cloud CLI binary (default `agy`) is installed and executable."""
    binary = "agy"
    try:
        tokens = shlex.split(cli_template or "agy")
        if tokens:
            binary = tokens[0]
    except ValueError:
        binary = "agy"
    resolved = shutil.which(binary)
    version = ""
    if resolved:
        try:
            proc = subprocess.run(
                [resolved, "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            version = (proc.stdout or proc.stderr or "").strip().splitlines()[0][:80] if (proc.stdout or proc.stderr) else ""
        except Exception:
            version = ""
    return {
        "binary": binary,
        "installed": bool(resolved),
        "path": resolved or "",
        "version": version,
    }


async def test_agy_connection(
    cli_template: str = "agy -p {prompt} --model gemini-4-hydrogen-low --output-format text",
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Run a quick live handshake test against the user's configured `agy` cloud CLI."""
    info = check_agy_cli(cli_template)
    if not info["installed"]:
        return {
            "ok": False,
            "message": f"'{info['binary']}' not found in PATH. Install or link it in your terminal first.",
        }
    try:
        cmd_str = cli_template.replace("{prompt}", shlex.quote("Reply with exactly OK"))
        args = shlex.split(cmd_str)
    except ValueError as exc:
        return {"ok": False, "message": f"Invalid CLI template: {exc}"}

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        out = stdout_b.decode("utf-8", errors="replace").strip()
        err = stderr_b.decode("utf-8", errors="replace").strip()
        if proc.returncode == 0 and out:
            return {"ok": True, "message": f"Connected ({out[:60]})"}
        return {
            "ok": False,
            "message": (err or out or f"Exited with code {proc.returncode}")[:140],
        }
    except asyncio.TimeoutError:
        return {"ok": False, "message": f"Timed out after {int(timeout_s)}s waiting for {info['binary']}."}
    except Exception as exc:
        return {"ok": False, "message": str(exc)[:140]}


def check_kwin_environment() -> dict[str, Any]:
    """Check KDE Plasma 6 / Wayland environment, KWin plugin binary, build tools, and distro family."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    session = os.environ.get("XDG_SESSION_TYPE", "")
    is_kde = "kde" in desktop.lower() or "plasma" in desktop.lower()
    is_wayland = session.lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))

    kwin_ver = ""
    if shutil.which("kwin_wayland"):
        try:
            out = subprocess.check_output(
                ["kwin_wayland", "--version"], stderr=subprocess.STDOUT, text=True, timeout=2.5
            ).strip()
            m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
            kwin_ver = m.group(1) if m else out[:40]
        except Exception:
            pass

    plugin_paths = [
        Path("/usr/lib/qt6/plugins/kwin/effects/plugins/shapeless_glass.so"),
        Path("/usr/lib64/qt6/plugins/kwin/effects/plugins/shapeless_glass.so"),
        Path("/usr/lib/x86_64-linux-gnu/qt6/plugins/kwin/effects/plugins/shapeless_glass.so"),
    ]
    plugin_so = next((p for p in plugin_paths if p.is_file()), None)
    stamp_file = AppPaths.user_data_dir() / "kwin_abi.stamp"
    stamped_ver = ""
    if stamp_file.is_file():
        try:
            stamped_ver = stamp_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    abi_mismatch = bool(plugin_so and kwin_ver and stamped_ver and stamped_ver != kwin_ver)

    has_cmake = bool(shutil.which("cmake"))
    has_ninja = bool(shutil.which("ninja"))
    has_gxx = bool(shutil.which("g++") or shutil.which("c++"))
    has_pacman = bool(shutil.which("pacman"))
    pacman_hook_installed = Path("/etc/pacman.d/hooks/90-shapeless-kwin-glass.hook").is_file()
    autostart_desktop = Path.home() / ".config" / "autostart" / "shapeless.desktop"

    return {
        "is_kde": is_kde,
        "is_wayland": is_wayland,
        "desktop": desktop or "Unknown",
        "session_type": session or ("wayland" if is_wayland else "unknown"),
        "kwin_version": kwin_ver,
        "plugin_installed": plugin_so is not None,
        "plugin_path": str(plugin_so) if plugin_so else "",
        "abi_mismatch": abi_mismatch,
        "can_build_plugin": has_cmake and has_gxx,
        "has_cmake": has_cmake,
        "has_ninja": has_ninja,
        "has_gxx": has_gxx,
        "has_pacman": has_pacman,
        "pacman_hook_installed": pacman_hook_installed,
        "autostart_enabled": autostart_desktop.is_file(),
        "extension_dir": str(AppPaths.extensions_dir()),
        "extension_available": AppPaths.extensions_dir().is_dir(),
    }

