#!/usr/bin/env python3
"""Download CPU-only ONNX voice models (Kokoro-82M int8, voices-v1.0.bin, Silero VAD v5)."""
from __future__ import annotations

import urllib.request
from pathlib import Path

MODELS_DIR = Path.home() / ".local" / "share" / "smart-widgets" / "models"

ASSETS = {
    "kokoro-v1.0.int8.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx"
    ),
    "voices-v1.0.bin": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
    ),
    "silero_vad.onnx": (
        "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"
    ),
}


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for fname, url in ASSETS.items():
        dst = MODELS_DIR / fname
        if dst.exists() and dst.stat().st_size > 100_000:
            print(f"EXISTS: {dst} ({dst.stat().st_size / (1024**2):.1f} MiB)")
            continue
        tmp = dst.with_suffix(dst.suffix + ".part")
        print(f"DOWNLOADING: {fname} ...")
        req = urllib.request.Request(url, headers={"User-Agent": "SmartWidgetSystem/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            while chunk := resp.read(1024 * 256):
                out.write(chunk)
        tmp.replace(dst)
        print(f"SAVED: {dst} ({dst.stat().st_size / (1024**2):.1f} MiB)")


if __name__ == "__main__":
    main()

