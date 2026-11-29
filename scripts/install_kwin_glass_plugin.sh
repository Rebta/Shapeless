#!/usr/bin/env bash
# Build, install, enable, and live-load the Shapeless Liquid Glass KWin 6 C++ effect plugin.
# Usage:
#   ./scripts/install_kwin_glass_plugin.sh                 # Build, install to /usr, enable & load live
#   ./scripts/install_kwin_glass_plugin.sh --install-deps  # Auto-install missing CMake/ECM/KWin build deps
#   ./scripts/install_kwin_glass_plugin.sh --with-hook     # Also install pacman auto-rebuild hook on kwin upgrades
#   ./scripts/install_kwin_glass_plugin.sh --build-only    # Compile and verify without installing
#   ./scripts/install_kwin_glass_plugin.sh --uninstall     # Unload and remove plugin + pacman hook
#   ./scripts/install_kwin_glass_plugin.sh --pacman-hook   # Non-interactive rebuild called by pacman hook (root)
set -euo pipefail

export LC_ALL="${LC_ALL:-C.UTF-8}"
# Prevent PySide6/.venv bundled Qt libraries from contaminating system cmake/ldd
unset LD_LIBRARY_PATH QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QML_IMPORT_PATH QML2_IMPORT_PATH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PLUGIN_SRC="${PROJECT_ROOT}/kwin_plugin"
BUILD_DIR="${PLUGIN_SRC}/build"
SO_REL="bin/kwin/effects/plugins/shapeless_glass.so"
BUILT_SO="${BUILD_DIR}/${SO_REL}"
INSTALL_DIR="/usr/lib/qt6/plugins/kwin/effects/plugins"
INSTALL_SO="${INSTALL_DIR}/shapeless_glass.so"
HOOK_DIR="/etc/pacman.d/hooks"
HOOK_FILE="${HOOK_DIR}/90-shapeless-kwin-glass.hook"
EFFECT_ID="shapeless_glass"

MODE="install"
WITH_HOOK=0
INSTALL_DEPS=0
for arg in "$@"; do
    case "$arg" in
        --build-only) MODE="build-only" ;;
        --uninstall)  MODE="uninstall" ;;
        --pacman-hook) MODE="pacman-hook" ;;
        --with-hook|--with-pacman-hook) WITH_HOOK=1 ;;
        --install-deps) INSTALL_DEPS=1 ;;
        -h|--help)
            sed -n '2,10p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

run_as_root() {
    if [[ "$(id -u)" -eq 0 ]]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
        sudo "$@"
    elif [[ -t 0 ]] && command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    elif command -v pkexec >/dev/null 2>&1; then
        pkexec "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        echo "ERROR: Root privileges required (sudo/pkexec not found)." >&2
        exit 1
    fi
}

has_kwin_cmake_config() {
    [[ -f /usr/lib/cmake/KWin/KWinConfig.cmake || -f /usr/lib64/cmake/KWin/KWinConfig.cmake || -f /usr/lib/x86_64-linux-gnu/cmake/KWin/KWinConfig.cmake ]]
}

ensure_build_deps() {
    local missing=()
    command -v cmake >/dev/null 2>&1 || missing+=("cmake")
    if ! command -v g++ >/dev/null 2>&1 && ! command -v c++ >/dev/null 2>&1; then
        missing+=("g++")
    fi
    if ! command -v ninja >/dev/null 2>&1 && ! command -v make >/dev/null 2>&1; then
        missing+=("ninja")
    fi
    [[ -d /usr/share/ECM ]] || missing+=("extra-cmake-modules")
    [[ -f /usr/include/vulkan/vulkan.h ]] || missing+=("vulkan-headers")
    has_kwin_cmake_config || missing+=("kwin-dev")

    if [[ ${#missing[@]} -eq 0 ]]; then
        return 0
    fi

    echo "==> Missing KWin plugin build dependencies: ${missing[*]}"
    if [[ "${INSTALL_DEPS}" -ne 1 ]]; then
        if command -v pacman >/dev/null 2>&1; then
            echo "ERROR: Missing build deps (${missing[*]}). Install with: sudo pacman -S --needed cmake ninja gcc extra-cmake-modules kwin qt6-shadertools vulkan-headers (or re-run with --install-deps)" >&2
        elif command -v dnf >/dev/null 2>&1; then
            echo "ERROR: Missing build deps (${missing[*]}). Install with: sudo dnf install cmake ninja-build gcc-c++ extra-cmake-modules kwin-devel qt6-qtshadertools-devel vulkan-headers" >&2
        elif command -v apt-get >/dev/null 2>&1; then
            echo "ERROR: Missing build deps (${missing[*]}). Install with: sudo apt install build-essential cmake ninja-build extra-cmake-modules kwin-dev qt6-shader-tools libvulkan-dev" >&2
        else
            echo "ERROR: Missing build deps (${missing[*]})." >&2
        fi
        exit 1
    fi

    echo "==> Installing missing build dependencies (${missing[*]})..."
    if command -v pacman >/dev/null 2>&1; then
        # Map ONLY missing build-only tools/headers so we NEVER partially upgrade
        # already-installed Qt6 / KF6 / KWin runtime libraries on Arch/CachyOS.
        local pacman_pkgs=()
        for m in "${missing[@]}"; do
            case "$m" in
                cmake) pacman_pkgs+=("cmake") ;;
                g++) pacman_pkgs+=("gcc") ;;
                ninja) pacman_pkgs+=("ninja") ;;
                extra-cmake-modules) pacman_pkgs+=("extra-cmake-modules") ;;
                vulkan-headers) pacman_pkgs+=("vulkan-headers") ;;
                kwin-dev) pacman_pkgs+=("kwin") ;;
            esac
        done
        local sync_flag=""
        if ! ls /var/lib/pacman/sync/*.db >/dev/null 2>&1; then
            sync_flag="-y"
        fi
        run_as_root pacman -S ${sync_flag} --needed --noconfirm "${pacman_pkgs[@]}"
    elif command -v dnf >/dev/null 2>&1; then
        run_as_root dnf install -y \
            cmake ninja-build gcc-c++ extra-cmake-modules kwin-devel \
            qt6-qtbase-devel qt6-qtdeclarative-devel qt6-qtshadertools-devel \
            kf6-kcoreaddons-devel kf6-kconfig-devel kf6-kwindowsystem-devel \
            vulkan-headers libepoxy-devel libdrm-devel wayland-devel
    elif command -v apt-get >/dev/null 2>&1; then
        run_as_root apt-get update && run_as_root apt-get install -y \
            build-essential cmake ninja-build extra-cmake-modules kwin-dev \
            qt6-base-dev qt6-declarative-dev qt6-shader-tools \
            libkf6coreaddons-dev libkf6config-dev libkf6windowsystem-dev \
            libvulkan-dev libepoxy-dev libdrm-dev libwayland-dev
    else
        echo "ERROR: Unsupported package manager; please install manually: ${missing[*]}" >&2
        exit 1
    fi
}

build_plugin() {
    ensure_build_deps
    echo "==> Configuring & building Shapeless Liquid Glass KWin 6 plugin..."
    local cmake_gen_args=()
    if command -v ninja >/dev/null 2>&1; then
        cmake_gen_args=(-G Ninja)
    fi
    # Reset stale CMakeCache if moved across directories or generator changed
    if [[ -f "${BUILD_DIR}/CMakeCache.txt" ]] && ! grep -Fq "CMAKE_HOME_DIRECTORY:INTERNAL=${PLUGIN_SRC}" "${BUILD_DIR}/CMakeCache.txt" 2>/dev/null; then
        rm -rf "${BUILD_DIR}"
    fi
    cmake -S "${PLUGIN_SRC}" -B "${BUILD_DIR}" "${cmake_gen_args[@]}" \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr
    cmake --build "${BUILD_DIR}" -j"$(nproc)"
    if [[ ! -f "${BUILT_SO}" ]]; then
        echo "ERROR: Expected plugin binary not found at ${BUILT_SO}" >&2
        exit 1
    fi
    local ldd_issues
    ldd_issues="$(ldd -r "${BUILT_SO}" 2>&1 | grep -iE 'undefined symbol|not found' || true)"
    if [[ -n "${ldd_issues}" ]]; then
        local first_issue
        first_issue="$(printf '%s\n' "${ldd_issues}" | head -n 1)"
        echo "ERROR: Unresolved symbols in ${BUILT_SO}: ${first_issue}" >&2
        printf '%s\n' "${ldd_issues}" >&2
        exit 1
    fi
    echo "==> Built cleanly: ${BUILT_SO} ($(du -h "${BUILT_SO}" | cut -f1))"
}

configure_kwin_exclusions() {
    if [[ "$(id -u)" -eq 0 ]]; then
        return 0
    fi
    if ! command -v kreadconfig6 >/dev/null 2>&1 || ! command -v kwriteconfig6 >/dev/null 2>&1; then
        return 0
    fi

    # 1. Exclude Shapeless from kwin4_effect_shapecorners (prevents 1px outer-outline/shadow drag trails
    #    and preserves Shapeless's own 25px liquid-glass corner radius & ambient rim).
    local cur_excl
    cur_excl="$(kreadconfig6 --file kwinrc --group Round-Corners --key Exclusions 2>/dev/null || true)"
    if [[ ",${cur_excl}," != *",smart-widgets,"* ]]; then
        local new_excl="${cur_excl:+${cur_excl},}smart-widgets"
        kwriteconfig6 --file kwinrc --group Round-Corners --key Exclusions "${new_excl}"
        echo "==> Excluded 'smart-widgets' from [Round-Corners] Exclusions in kwinrc."
    fi

    # 2. If kwin-effects-glass has BlurNonMatching=true, exclude smart-widgets from its WindowClasses
    #    so Shapeless is not double-blurred/double-refracted by a second blur effect.
    local blur_non_matching
    blur_non_matching="$(kreadconfig6 --file kwinrc --group Effect-blurplus --key BlurNonMatching 2>/dev/null || true)"
    if [[ "${blur_non_matching,,}" == "true" ]]; then
        local cur_classes
        cur_classes="$(kreadconfig6 --file kwinrc --group Effect-blurplus --key WindowClasses 2>/dev/null || true)"
        if ! printf '%s\n' "${cur_classes}" | grep -Fxq "smart-widgets"; then
            local new_classes
            if [[ -n "${cur_classes}" ]]; then
                new_classes="${cur_classes}"$'\n'"smart-widgets"
            else
                new_classes="smart-widgets"
            fi
            kwriteconfig6 --file kwinrc --group Effect-blurplus --key WindowClasses "${new_classes}"
            echo "==> Excluded 'smart-widgets' from [Effect-blurplus] WindowClasses in kwinrc."
        fi
    fi
}

enable_and_load_live() {
    if [[ "$(id -u)" -eq 0 ]]; then
        echo "==> Running as root (pacman hook); KWin will load updated plugin automatically on next login or effect reload."
        return 0
    fi
    configure_kwin_exclusions
    if command -v kwriteconfig6 >/dev/null 2>&1; then
        kwriteconfig6 --file kwinrc --group Plugins --key "${EFFECT_ID}Enabled" true
    fi
    local qdbus_bin=""
    if command -v qdbus6 >/dev/null 2>&1; then
        qdbus_bin="qdbus6"
    elif command -v qdbus >/dev/null 2>&1; then
        qdbus_bin="qdbus"
    fi
    if [[ -n "${qdbus_bin}" && -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
        # Reconfigure glass & shapecorners so exclusions take effect immediately
        "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.reconfigureEffect kwin4_effect_shapecorners >/dev/null 2>&1 || true
        "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.reconfigureEffect glass >/dev/null 2>&1 || true
        local was_loaded=0
        if "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.isEffectLoaded "${EFFECT_ID}" 2>/dev/null | grep -qi true; then
            was_loaded=1
            echo "==> Reloading live KWin effect '${EFFECT_ID}'..."
            "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.unloadEffect "${EFFECT_ID}" >/dev/null 2>&1 || true
        fi
        echo "==> Loading '${EFFECT_ID}' into running KWin compositor..."
        if "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.loadEffect "${EFFECT_ID}" 2>/dev/null | grep -qi true; then
            local ver
            ver="$("${qdbus_bin}" org.kde.KWin /ShapelessGlass org.kde.kwin.ShapelessGlass.version 2>/dev/null || true)"
            echo "==> SUCCESS! KWin Shapeless Liquid Glass plugin is LIVE (version=${ver:-unknown})."
            if [[ "${was_loaded}" -eq 1 ]]; then
                echo "==> NOTE: Because '${EFFECT_ID}' was already loaded in kwin_wayland, Qt/dlopen keeps the previous"
                echo "    .so binary in RAM until KWin restarts. Log out & back in (or restart kwin_wayland) to activate the new build."
            fi
        else
            echo "WARNING: KWin did not load '${EFFECT_ID}' immediately (you may need to toggle/reconfigure KWin or log out/in)." >&2
        fi
    fi
}

install_pacman_hook() {
    echo "==> Installing pacman post-upgrade auto-rebuild hook at ${HOOK_FILE}..."
    local tmp_hook
    tmp_hook="$(mktemp)"
    sed "s|@PROJECT_ROOT@|${PROJECT_ROOT}|g" "${PLUGIN_SRC}/90-shapeless-kwin-glass.hook.in" > "${tmp_hook}"
    run_as_root install -Dm644 "${tmp_hook}" "${HOOK_FILE}"
    rm -f "${tmp_hook}"
}

if [[ "${MODE}" == "uninstall" ]]; then
    if [[ "$(id -u)" -ne 0 ]] && [[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
        qdbus_bin="$(command -v qdbus6 || command -v qdbus || true)"
        if [[ -n "${qdbus_bin}" ]]; then
            "${qdbus_bin}" org.kde.KWin /Effects org.kde.kwin.Effects.unloadEffect "${EFFECT_ID}" >/dev/null 2>&1 || true
        fi
        if command -v kwriteconfig6 >/dev/null 2>&1; then
            kwriteconfig6 --file kwinrc --group Plugins --key "${EFFECT_ID}Enabled" false
        fi
    fi
    run_as_root rm -f "${INSTALL_SO}" "${HOOK_FILE}"
    echo "==> Uninstalled Shapeless Liquid Glass KWin plugin and pacman hook."
    exit 0
fi

if [[ "${MODE}" == "build-only" ]]; then
    build_plugin
    exit 0
fi

if [[ "${MODE}" == "pacman-hook" ]]; then
    # Clean build directory on KWin upgrades so CMake re-reads new KWin headers & ABI version
    rm -rf "${BUILD_DIR}"
    build_plugin
    install -Dm755 "${BUILT_SO}" "${INSTALL_SO}"
    echo "==> Rebuilt and installed ${INSTALL_SO} for upgraded KWin."
    exit 0
fi

# Default: full build + install + optional pacman hook + live load
build_plugin
echo "==> Installing ${INSTALL_SO}..."
if [[ "${WITH_HOOK}" -eq 1 ]]; then
    tmp_hook="$(mktemp)"
    sed "s|@PROJECT_ROOT@|${PROJECT_ROOT}|g" "${PLUGIN_SRC}/90-shapeless-kwin-glass.hook.in" > "${tmp_hook}"
    run_as_root sh -c 'install -Dm755 "$1" "$2" && install -Dm644 "$3" "$4"' -- "${BUILT_SO}" "${INSTALL_SO}" "${tmp_hook}" "${HOOK_FILE}"
    rm -f "${tmp_hook}"
    echo "==> Installed pacman post-upgrade auto-rebuild hook at ${HOOK_FILE}."
else
    run_as_root install -Dm755 "${BUILT_SO}" "${INSTALL_SO}"
fi

enable_and_load_live

