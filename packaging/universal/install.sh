#!/usr/bin/env bash
# Universal KDE Plasma 6 Linux installer for Shapeless.
# Installs into ~/.local/opt/shapeless (no root required for core!) with a hermetic uv/python venv,
# registers desktop launcher + KWin Window Tracker script, and optionally builds KWin 6 Liquid Glass.
#
# Usage:
#   ./packaging/universal/install.sh [--with-ai] [--with-kwin-plugin] [--prefix ~/.local/opt/shapeless]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PREFIX="${HOME}/.local/opt/shapeless"
WITH_AI=0
WITH_KWIN_PLUGIN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --with-ai) WITH_AI=1; shift ;;
        --with-kwin-plugin) WITH_KWIN_PLUGIN=1; shift ;;
        --prefix) PREFIX="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

echo "==> Installing Shapeless to ${PREFIX}..."
mkdir -p "${PREFIX}" "${HOME}/.local/bin" "${HOME}/.local/share/applications" "${HOME}/.local/share/icons/hicolor/scalable/apps"

# Stop any running Shapeless daemon before replacing files so upgrades never run stale in-memory Python code
if [[ -x "${PREFIX}/scripts/launch_smart_widgets.sh" ]]; then
    "${PREFIX}/scripts/launch_smart_widgets.sh" --stop >/dev/null 2>&1 || true
fi

if [[ "$(realpath "${SOURCE_ROOT}")" != "$(realpath "${PREFIX}")" ]]; then
    rm -rf "${PREFIX}/src" "${PREFIX}/config" "${PREFIX}/assets" "${PREFIX}/extensions" "${PREFIX}/kwin_plugin" "${PREFIX}/scripts" "${PREFIX}/packaging"
    cp -a "${SOURCE_ROOT}/src" "${SOURCE_ROOT}/config" "${SOURCE_ROOT}/assets" \
          "${SOURCE_ROOT}/extensions" "${SOURCE_ROOT}/kwin_plugin" "${SOURCE_ROOT}/scripts" \
          "${SOURCE_ROOT}/packaging" "${SOURCE_ROOT}/pyproject.toml" "${PREFIX}/"
fi

echo "==> Provisioning isolated Python runtime..."
EXTRAS=""
if [[ "${WITH_AI}" -eq 1 ]]; then
    EXTRAS="[ai]"
fi
if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 "${PREFIX}/.venv" || uv venv "${PREFIX}/.venv"
    uv pip install --python "${PREFIX}/.venv/bin/python" -e "${PREFIX}${EXTRAS}"
else
    python3 -m venv "${PREFIX}/.venv"
    "${PREFIX}/.venv/bin/pip" install --upgrade pip
    "${PREFIX}/.venv/bin/pip" install -e "${PREFIX}${EXTRAS}"
fi

# Install CLI launchers
cat > "${HOME}/.local/bin/shapeless" <<EOF
#!/usr/bin/env bash
exec "${PREFIX}/scripts/launch_smart_widgets.sh" "\$@"
EOF
chmod 755 "${HOME}/.local/bin/shapeless"

cat > "${HOME}/.local/bin/shapeless-cli" <<EOF
#!/usr/bin/env bash
exec "${PREFIX}/scripts/shapeless-cli" "\$@"
EOF
chmod 755 "${HOME}/.local/bin/shapeless-cli"

# Install desktop entry & icon
cp -f "${PREFIX}/assets/branding/shapeless_logo.svg" "${HOME}/.local/share/icons/hicolor/scalable/apps/shapeless.svg"
sed "s|^Exec=shapeless|Exec=${HOME}/.local/bin/shapeless|g" "${PREFIX}/packaging/shapeless.desktop" \
    > "${HOME}/.local/share/applications/shapeless.desktop"

# Install KDE Plasma 6 KWin Window Tracker script (user-local, no root)
if command -v kpackagetool6 >/dev/null 2>&1; then
    kpackagetool6 -t KWin/Script -u "${PREFIX}/src/core/kwin_tracker" >/dev/null 2>&1 \
        || kpackagetool6 -t KWin/Script -i "${PREFIX}/src/core/kwin_tracker" >/dev/null 2>&1 || true
fi

if [[ "${WITH_KWIN_PLUGIN}" -eq 1 ]]; then
    echo "==> Building & installing KWin 6 Liquid Glass plugin (requires root via sudo/pkexec)..."
    HOOK_FLAG=""
    if command -v pacman >/dev/null 2>&1; then
        HOOK_FLAG="--with-hook"
    fi
    "${PREFIX}/scripts/install_kwin_glass_plugin.sh" --install-deps ${HOOK_FLAG}
    if command -v kwin_wayland >/dev/null 2>&1; then
        mkdir -p "${HOME}/.local/share/smart-widgets"
        kwin_wayland --version 2>&1 | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n 1 \
            > "${HOME}/.local/share/smart-widgets/kwin_abi.stamp" || true
    fi
fi

echo "==> Shapeless installed! Launch with: shapeless --setup"

