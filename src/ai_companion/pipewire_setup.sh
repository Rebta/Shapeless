#!/usr/bin/env bash
set -euo pipefail

# PipeWire / PulseAudio virtual audio bus for Widget 07 (AI Companion)
# Creates:
#   1. smart_ai_tts_sink        - Null sink receiving Kokoro-82M / Qwen3-TTS PCM output
#   2. Headphone loopback       - smart_ai_tts_sink.monitor -> @DEFAULT_AUDIO_SINK@
#   3. smart_ai_virtual_mic     - Virtual microphone combining real mic + optional AI voice
#   4. Direct PipeWire links    - physical default mic capture -> smart_ai_virtual_mic:input_*
#
# IMPORTANT: Never load module-loopback with sink=smart_ai_virtual_mic! Because
# smart_ai_virtual_mic uses media.class=Audio/Source/Virtual (not Audio/Sink), WirePlumber
# falls back to linking module-loopback to @DEFAULT_AUDIO_SINK@ (user headphones), causing
# continuous microphone sidetone. Direct pw-link avoids sidetone completely.

TTS_SINK_NAME="smart_ai_tts_sink"
TTS_SINK_DESC="SmartWidget_AI_Voice_Out"
VIRTUAL_MIC_NAME="smart_ai_virtual_mic"
VIRTUAL_MIC_DESC="SmartWidget_Discord_AI_Mic"

require_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Error: required command '$1' not found in PATH." >&2
        exit 1
    fi
}

sink_exists() {
    local name="$1"
    pactl list short sinks | awk '{print $2}' | grep -Fxq "$name"
}

node_exists() {
    local name="$1"
    if pactl list short sinks | awk '{print $2}' | grep -Fxq "$name"; then
        return 0
    fi
    pactl list short sources | awk '{print $2}' | grep -Fxq "$name"
}

module_loaded() {
    local module_name="$1"
    local arg_pattern="$2"
    pactl list short modules | awk -v mod="$module_name" '$2 == mod {print}' | grep -Fq -- "$arg_pattern"
}

unload_matching_modules() {
    local module_name="$1"
    local arg_pattern="$2"
    local ids
    ids="$(pactl list short modules | awk -v mod="$module_name" '$2 == mod {print}' | grep -F -- "$arg_pattern" | awk '{print $1}' || true)"
    if [[ -n "$ids" ]]; then
        while IFS= read -r mod_id; do
            [[ -n "$mod_id" ]] && pactl unload-module "$mod_id"
        done <<< "$ids"
    fi
}

link_physical_mic_to_virtual_mic() {
    if ! command -v pw-link >/dev/null 2>&1; then
        return 0
    fi
    local all_out_ports=""
    all_out_ports="$(pw-link -o 2>/dev/null || true)"
    if [[ -z "$all_out_ports" ]]; then
        return 0
    fi

    local chosen_src=""
    # Prefer EasyEffects processed mic source when running so Discord gets noise-cancelled audio
    if grep -Fxq "easyeffects_source:capture_FL" <<< "$all_out_ports"; then
        chosen_src="easyeffects_source"
    fi

    if [[ -z "$chosen_src" ]]; then
        local default_src=""
        default_src="$(pactl get-default-source 2>/dev/null || true)"
        case "${default_src,,}" in
            ""|*smart_ai_virtual_mic*|*smartwidget_discord_ai_mic*|*smart_ai_tts_sink*|*.monitor)
                default_src=""
                ;;
        esac
        if [[ -n "$default_src" ]] && grep -Fq "${default_src}:capture_" <<< "$all_out_ports"; then
            chosen_src="$default_src"
        fi
    fi

    # Fallback: pick first real physical ALSA capture source if default source was virtual/monitor
    if [[ -z "$chosen_src" ]]; then
        chosen_src="$(grep -E '^alsa_input\.[^:]+:capture_' <<< "$all_out_ports" | head -n 1 | cut -d: -f1 || true)"
    fi

    if [[ -z "$chosen_src" ]]; then
        return 0
    fi

    local out_ports=""
    out_ports="$(grep -F "${chosen_src}:" <<< "$all_out_ports" || true)"
    if grep -Fxq "${chosen_src}:capture_FL" <<< "$out_ports"; then
        pw-link "${chosen_src}:capture_FL" "${VIRTUAL_MIC_NAME}:input_FL" >/dev/null 2>&1 || true
    fi
    if grep -Fxq "${chosen_src}:capture_FR" <<< "$out_ports"; then
        pw-link "${chosen_src}:capture_FR" "${VIRTUAL_MIC_NAME}:input_FR" >/dev/null 2>&1 || true
    elif grep -Fxq "${chosen_src}:capture_MONO" <<< "$out_ports"; then
        pw-link "${chosen_src}:capture_MONO" "${VIRTUAL_MIC_NAME}:input_FL" >/dev/null 2>&1 || true
        pw-link "${chosen_src}:capture_MONO" "${VIRTUAL_MIC_NAME}:input_FR" >/dev/null 2>&1 || true
    fi
}

unlink_virtual_mic_inputs() {
    if ! command -v pw-link >/dev/null 2>&1; then
        return 0
    fi
    pw-link -d "${TTS_SINK_NAME}:monitor_FL" "${VIRTUAL_MIC_NAME}:input_FL" >/dev/null 2>&1 || true
    pw-link -d "${TTS_SINK_NAME}:monitor_FR" "${VIRTUAL_MIC_NAME}:input_FR" >/dev/null 2>&1 || true

    # Disconnect any physical microphone capture ports linked into smart_ai_virtual_mic
    local current_src=""
    while IFS= read -r line; do
        if [[ "$line" == *"|-> "* ]]; then
            local target="${line#*|-> }"
            if [[ "$target" == "${VIRTUAL_MIC_NAME}:input_"* && -n "$current_src" ]]; then
                pw-link -d "$current_src" "$target" >/dev/null 2>&1 || true
            fi
        elif [[ "$line" != " "* && -n "$line" ]]; then
            current_src="$line"
        fi
    done < <(pw-link -l 2>/dev/null || true)
}

setup_bus() {
    require_cmd pactl

    # Proactively remove any legacy broken mic->virtual_mic module-loopback (prevents headphone sidetone)
    unload_matching_modules "module-loopback" "sink=${VIRTUAL_MIC_NAME}"

    # 1. Create a null sink where Kokoro-82M / Qwen3-TTS outputs its PCM stream
    if ! sink_exists "$TTS_SINK_NAME"; then
        pactl load-module module-null-sink \
            "sink_name=${TTS_SINK_NAME}" \
            "sink_properties=device.description=\"${TTS_SINK_DESC}\"" >/dev/null
    fi

    # 2. Loopback AI voice to default headphones (safe 60ms latency keeps PipeWire at QUANT=1024)
    if ! module_loaded "module-loopback" "source=${TTS_SINK_NAME}.monitor"; then
        pactl load-module module-loopback \
            "source=${TTS_SINK_NAME}.monitor" \
            "sink=@DEFAULT_AUDIO_SINK@" \
            "latency_msec=60" >/dev/null
    fi

    # 3. Create combined virtual microphone (Real Mic + AI Voice) for Discord
    if ! node_exists "$VIRTUAL_MIC_NAME"; then
        pactl load-module module-null-sink \
            "media.class=Audio/Source/Virtual" \
            "sink_name=${VIRTUAL_MIC_NAME}" \
            "sink_properties=device.description=\"${VIRTUAL_MIC_DESC}\"" >/dev/null
    fi

    # 4. Link physical mic directly to smart_ai_virtual_mic input ports via pw-link (zero sidetone)
    link_physical_mic_to_virtual_mic
}

unload_loopbacks() {
    require_cmd pactl
    unlink_virtual_mic_inputs
    unload_matching_modules "module-loopback" "sink=${VIRTUAL_MIC_NAME}"
    unload_matching_modules "module-loopback" "source=${TTS_SINK_NAME}.monitor"
}

teardown_bus() {
    require_cmd pactl

    # Unlink all virtual mic input bridges (AI TTS + physical mic)
    unlink_virtual_mic_inputs

    # Unload loopbacks first, then virtual sinks
    unload_matching_modules "module-loopback" "sink=${VIRTUAL_MIC_NAME}"
    unload_matching_modules "module-loopback" "source=${TTS_SINK_NAME}.monitor"
    unload_matching_modules "module-null-sink" "sink_name=${VIRTUAL_MIC_NAME}"
    unload_matching_modules "module-null-sink" "sink_name=${TTS_SINK_NAME}"
}

main() {
    case "${1:-}" in
        "")
            setup_bus
            ;;
        --teardown)
            teardown_bus
            ;;
        --unload-loopbacks)
            unload_loopbacks
            ;;
        -h|--help)
            echo "Usage: $0 [--teardown|--unload-loopbacks]"
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Usage: $0 [--teardown]" >&2
            exit 2
            ;;
    esac
}

main "$@"
