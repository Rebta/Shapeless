#!/usr/bin/env bash
# Clean uninstaller for universal Shapeless installations.
set -euo pipefail

PREFIX="${1:-${HOME}/.local/opt/shapeless}"

if [[ -x "${PREFIX}/scripts/launch_smart_widgets.sh" ]]; then
    "${PREFIX}/scripts/launch_smart_widgets.sh" --stop || true
fi
if [[ -x "${PREFIX}/scripts/install_kwin_glass_plugin.sh" ]] && [[ -f /usr/lib/qt6/plugins/kwin/effects/plugins/shapeless_glass.so ]]; then
    "${PREFIX}/scripts/install_kwin_glass_plugin.sh" --uninstall || true
fi
if command -v kpackagetool6 >/dev/null 2>&1; then
    kpackagetool6 -t KWin/Script -r smart-widgets-window-tracker >/dev/null 2>&1 || true
fi

rm -f "${HOME}/.local/bin/shapeless" \
      "${HOME}/.local/bin/shapeless-cli" \
      "${HOME}/.local/share/applications/shapeless.desktop" \
      "${HOME}/.config/autostart/shapeless.desktop" \
      "${HOME}/.local/share/icons/hicolor/scalable/apps/shapeless.svg"
rm -rf "${PREFIX}"

echo "==> Shapeless uninstalled cleanly. User config (~/.config/smart-widgets) preserved."

