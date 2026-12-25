#!/usr/bin/env bash
# Build a universal KDE Plasma 6 Linux distribution tarball + separate optional `.shapeless-widget` packs.
# Usage:
#   ./packaging/universal/build_bundle.sh [--core-only] [--version 0.2-beta] [--out ./dist]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
VERSION="0.2-beta"
OUT_DIR="${PROJECT_ROOT}/dist"
CORE_ONLY=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --core-only) CORE_ONLY=1; shift ;;
        --version) VERSION="$2"; shift 2 ;;
        --out) OUT_DIR="$2"; shift 2 ;;
        *) echo "Unknown arg: $1" >&2; exit 2 ;;
    esac
done

mkdir -p "${OUT_DIR}/widgets"
STAGE="$(mktemp -d)"
trap 'rm -rf "${STAGE}"' EXIT

BUNDLE_ROOT="${STAGE}/shapeless-${VERSION}"
mkdir -p "${BUNDLE_ROOT}"

echo "==> Staging Shapeless ${VERSION} core files..."
cp -a "${PROJECT_ROOT}/src" "${BUNDLE_ROOT}/src"
cp -a "${PROJECT_ROOT}/config" "${BUNDLE_ROOT}/config"
cp -a "${PROJECT_ROOT}/assets" "${BUNDLE_ROOT}/assets"
cp -a "${PROJECT_ROOT}/extensions" "${BUNDLE_ROOT}/extensions"
cp -a "${PROJECT_ROOT}/kwin_plugin" "${BUNDLE_ROOT}/kwin_plugin"
cp -a "${PROJECT_ROOT}/scripts" "${BUNDLE_ROOT}/scripts"
cp -a "${PROJECT_ROOT}/packaging" "${BUNDLE_ROOT}/packaging"
cp -a "${PROJECT_ROOT}/pyproject.toml" "${PROJECT_ROOT}/README.md" "${PROJECT_ROOT}/INSTALL.md" "${PROJECT_ROOT}/LICENSE" "${BUNDLE_ROOT}/"

# Clean build/cache artifacts
rm -rf "${BUNDLE_ROOT}/kwin_plugin/build"
find "${BUNDLE_ROOT}" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
find "${BUNDLE_ROOT}" -name '*.pyc' -delete 2>/dev/null || true

# Pack first-party optional widgets into standalone `.shapeless-widget` bundles
echo "==> Packing standalone optional widget packages..."
"${PROJECT_ROOT}/scripts/shapeless-cli" pack-official-widgets --out "${OUT_DIR}/widgets"
if [[ -d "${PROJECT_ROOT}/addons" ]]; then
    for addon_dir in "${PROJECT_ROOT}"/addons/*; do
        if [[ -f "${addon_dir}/widget.json" ]]; then
            echo "==> Packing addon widget: $(basename "${addon_dir}")"
            "${PROJECT_ROOT}/scripts/shapeless-cli" pack-widget "${addon_dir}" --out "${OUT_DIR}/widgets"
        fi
    done
fi

if [[ "${CORE_ONLY}" -eq 1 ]]; then
    echo "==> Stripping optional widgets from core bundle (lean core distribution)..."
    rm -rf "${BUNDLE_ROOT}/src/widgets/w02_anime_planning" \
           "${BUNDLE_ROOT}/src/widgets/w03_osu_profile" \
           "${BUNDLE_ROOT}/src/widgets/w04_steam_library" \
           "${BUNDLE_ROOT}/src/widgets/w05_market_pepperstone" \
           "${BUNDLE_ROOT}/src/ai_companion"
fi

ARCHIVE_NAME="shapeless-${VERSION}-linux-x86_64.tar.zst"
if command -v zstd >/dev/null 2>&1; then
    tar -C "${STAGE}" -I "zstd -T0 -10" -cf "${OUT_DIR}/${ARCHIVE_NAME}" "shapeless-${VERSION}"
else
    ARCHIVE_NAME="shapeless-${VERSION}-linux-x86_64.tar.gz"
    tar -C "${STAGE}" -czf "${OUT_DIR}/${ARCHIVE_NAME}" "shapeless-${VERSION}"
fi

# Build a clean all-in-one ZIP package (ideal for Google Drive / direct download)
# containing top-level INSTALL.md, shapeless-<ver>/ core installer, and optional-widgets/
ZIP_NAME="shapeless-${VERSION}-linux-x86_64.zip"
ZIP_PATH="${OUT_DIR}/${ZIP_NAME}"
python3 - "${STAGE}" "${OUT_DIR}/widgets" "${PROJECT_ROOT}/INSTALL.md" "${ZIP_PATH}" "shapeless-${VERSION}" <<'PY'
import os
import stat
import sys
import zipfile
from pathlib import Path

stage_dir = Path(sys.argv[1])
widgets_dir = Path(sys.argv[2])
install_md = Path(sys.argv[3])
zip_path = Path(sys.argv[4])
bundle_name = sys.argv[5]

def add_file(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    st = os.stat(src)
    zi = zipfile.ZipInfo.from_file(src, arcname=arcname)
    zi.create_system = 3  # Unix permissions
    zi.external_attr = (st.st_mode & 0xFFFF) << 16
    zi.compress_type = zipfile.ZIP_DEFLATED
    with src.open("rb") as fh:
        zf.writestr(zi, fh.read())

if zip_path.exists():
    zip_path.unlink()

with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    if install_md.is_file():
        add_file(zf, install_md, "INSTALL.md")
    bundle_root = stage_dir / bundle_name
    for path in sorted(bundle_root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(stage_dir).as_posix()
            add_file(zf, path, rel)
    if widgets_dir.is_dir():
        for wfile in sorted(widgets_dir.glob("*.shapeless-widget")):
            if wfile.is_file():
                add_file(zf, wfile, f"optional-widgets/{wfile.name}")
PY

echo "==> Built distribution bundle: ${OUT_DIR}/${ARCHIVE_NAME}"
echo "==> Built Google Drive ZIP:    ${ZIP_PATH}"
echo "==> Built optional widget packages in: ${OUT_DIR}/widgets/"
ls -lh "${OUT_DIR}/${ARCHIVE_NAME}" "${ZIP_PATH}" "${OUT_DIR}/widgets/"

