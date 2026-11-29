#!/usr/bin/env bash
# Smart Desktop Widget System — Launch Wrapper for KDE Plasma 6 (Wayland)
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="${PROJECT_ROOT}/.venv/bin/python"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/smart-widgets"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp/smart-widgets-$(id -u)}"
PID_FILE="${RUNTIME_DIR}/smart_widgets.pid"
LOG_FILE="${DATA_DIR}/smart-widgets.log"

mkdir -p "${DATA_DIR}" "${RUNTIME_DIR}"

if [[ "${1:-}" == "--settings" ]]; then
    SOCK="${RUNTIME_DIR}/smart_widgets.sock"
    if [[ -S "${SOCK}" ]]; then
        if "${VENV_PY}" -c '
import json, socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.5)
s.connect(sys.argv[1])
s.sendall((json.dumps({"type": "publish", "topic": "open_settings", "payload": {}}) + "\n").encode())
s.close()
' "${SOCK}" 2>/dev/null; then
            exit 0
        fi
        rm -f "${SOCK}"
    fi
    shift
    set -- --open-settings "$@"
fi

if [[ "${1:-}" == "--setup" ]]; then
    SOCK="${RUNTIME_DIR}/smart_widgets.sock"
    if [[ -S "${SOCK}" ]]; then
        if "${VENV_PY}" -c '
import json, socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.5)
s.connect(sys.argv[1])
s.sendall((json.dumps({"type": "publish", "topic": "open_setup_wizard", "payload": {}}) + "\n").encode())
s.close()
' "${SOCK}" 2>/dev/null; then
            exit 0
        fi
        rm -f "${SOCK}"
    fi
fi

stop_existing_instances() {
    local pids=()
    if [[ -f "${PID_FILE}" ]]; then
        local file_pid
        file_pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
        if [[ -n "${file_pid}" ]] && kill -0 "${file_pid}" 2>/dev/null; then
            pids+=("${file_pid}")
        fi
        rm -f "${PID_FILE}"
    fi
    while IFS= read -r p; do
        [[ -n "${p}" && "${p}" != "$$" ]] && pids+=("${p}")
    done < <(pgrep -f "${PROJECT_ROOT}/src/main.py" 2>/dev/null || true)

    if [[ ${#pids[@]} -eq 0 ]]; then
        rm -f "${RUNTIME_DIR}/smart_widgets.sock"
        return 0
    fi

    kill -TERM "${pids[@]}" 2>/dev/null || true
    for _ in $(seq 1 20); do
        local alive=0
        for p in "${pids[@]}"; do
            if kill -0 "${p}" 2>/dev/null; then
                alive=1
                break
            fi
        done
        [[ "${alive}" -eq 0 ]] && break
        sleep 0.12
    done

    # Escalate to SIGKILL on any wedged/zombie instance so it cannot squat on D-Bus names
    local stuck=()
    for p in "${pids[@]}"; do
        if kill -0 "${p}" 2>/dev/null; then
            stuck+=("${p}")
        fi
    done
    if [[ ${#stuck[@]} -gt 0 ]]; then
        kill -KILL "${stuck[@]}" 2>/dev/null || true
        sleep 0.15
    fi
    rm -f "${RUNTIME_DIR}/smart_widgets.sock"
}

if [[ "${1:-}" == "--stop" ]]; then
    stop_existing_instances
    echo "Stopped Shapeless."
    exit 0
fi

RESTART=0
if [[ "${1:-}" == "--restart" ]]; then
    RESTART=1
    shift
fi

# Prevent duplicate concurrent instances unless --restart is passed
if [[ "${RESTART}" -eq 1 ]]; then
    stop_existing_instances
elif [[ -f "${PID_FILE}" ]]; then
    OLD_PID="$(cat "${PID_FILE}" 2>/dev/null || true)"
    if [[ -n "${OLD_PID}" ]] && kill -0 "${OLD_PID}" 2>/dev/null; then
        echo "Shapeless is already running (PID ${OLD_PID}). Use --restart or --stop."
        exit 0
    else
        rm -f "${PID_FILE}"
    fi
fi

# 1. Clean up any lingering PipeWire AI loopbacks on boot (Discord virtual mic is set up on demand)
if [[ -x "${PROJECT_ROOT}/src/ai_companion/pipewire_setup.sh" ]] && command -v pactl >/dev/null 2>&1; then
    "${PROJECT_ROOT}/src/ai_companion/pipewire_setup.sh" --unload-loopbacks >> "${LOG_FILE}" 2>&1 || true
fi

# 2. Ensure KDE Plasma 6 KWin Window Tracker script is installed
if command -v kpackagetool6 >/dev/null 2>&1; then
    if ! kpackagetool6 -t KWin/Script -s smart-widgets-window-tracker >/dev/null 2>&1; then
        kpackagetool6 -t KWin/Script -i "${PROJECT_ROOT}/src/core/kwin_tracker" >> "${LOG_FILE}" 2>&1 || true
    fi
fi

# 3. Enforce CPU thread caps for ONNX voice models & include ~/.local/bin in PATH
export PATH="${HOME}/.local/bin:${PATH}"
export OMP_NUM_THREADS=2
export ORT_INTRA_OP_NUM_THREADS=2
export SMART_WIDGETS_ROOT="${PROJECT_ROOT}"

if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-wayland}"
fi

echo "=== Launching Smart Widget System ($(date -Iseconds)) ===" >> "${LOG_FILE}"
echo $$ > "${PID_FILE}"
trap 'rm -f "${PID_FILE}"' EXIT

exec "${VENV_PY}" "${PROJECT_ROOT}/src/main.py" "$@" >> "${LOG_FILE}" 2>&1

