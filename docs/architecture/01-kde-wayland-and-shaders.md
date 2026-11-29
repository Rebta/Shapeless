[Wiki Home](../INDEX.md) | [00 Audit](../00-project-audit-and-risks.md) | [Next: Daemon IPC & Spatial Rules →](02-daemon-ipc-and-spatial-rules.md)

# 01 — KDE Plasma Wayland, LayerShellQt & Optical Shader Pipeline

This document specifies how the widget shell integrates natively into **Arch Linux / KDE Plasma 6 (KWin Wayland)** using **PySide6 + Qt 6.12 QML + `LayerShellQt`** and reproduces your **DaVinci Resolve Fusion** optical pipeline at `60–144 Hz`.

---

## 1. Wayland Layer-Shell Window Integration (`LayerShellQt`)

Every widget window is a frameless, transparent Qt 6 `QQuickView` / QML `Window` bound to the Wayland `zwlr_layer_shell_v1` protocol via KDE's **`LayerShellQt`** (`LayerShellQt::Window::get(qwindow)`):

* **No Titlebars, No Taskbar, No `Alt+Tab`**: Layer-shell surfaces are native desktop overlays managed directly by KWin.
* **Dynamic Layering**:
  * **Passive Wallpaper Mode (`W1`)**: `LayerShellQt.Window.LayerBottom` (sits cleanly above the desktop wallpaper and behind normal apps).
  * **Over-Window Mini Mode (`W1c`) / Active Focus / Hotkey Summon**: Promotes to `LayerShellQt.Window.LayerTop`.
* **Exclusive Zone**: Always `0` (widgets never shrink maximized windows' workspace).
* **Keyboard Interactivity (Zero Focus Stealing)**:
  * Default: `LayerShellQt.Window.KeyboardInteractivityNone` (never steals keyboard focus mid-game in `osu!` or Steam).
  * Switches to `KeyboardInteractivityOnDemand` **only** when the user explicitly clicks a text input (`07 AI` prompt, `08 Mailbox` reply, `09 Settings`) or triggers `Meta+Space`.
* **Origin & Screen Anchor Parity (`2560×1440` Reference, `32px` Margin)**:

| Anchor Zone | LayerShell Anchors | Margins (`T, R, B, L`) | Assigned Widgets |
| :--- | :--- | :--- | :--- |
| **Top-Center (`TC`)** | `AnchorTop` | `32, 0, 0, 0` | `01 Clock + Pomodoro` |
| **Top-Left (`TL`)** | `AnchorTop \| AnchorLeft` | `32, 0, 0, 32` | `02 Anime`, `03 osu!`, `04 Steam`, `08 Mailbox` *(Mutex)* |
| **Top-Right (`TR`)** | `AnchorTop \| AnchorRight` | `32, 32, 0, 0` | `05 Market (Pepperstone + TV)` |
| **Left-Center (`LC`)** | `AnchorLeft` | `0, 0, 0, 32` | `07 AI Companion` (`9:16`) |
| **Bottom-Left (`BL`)** | `AnchorBottom \| AnchorLeft` | `0, 0, 32, 32` | `06 Music Player` |

---

## 2. Single-Surface Mitosis & Wayland Click-Through Masking

To render the **liquid `0.215` Gaussian metaball bridge** across the `16px` gap during a Mitosis split:
1. Each widget owns **one single transparent `LayerShellQt` surface** large enough to hold `W1` plus its Mitosis child(ren) (`W2`, and `W3` for `04 Steam` and `07 AI`).
2. A helper (`input_mask_manager.py`) updates `QWindow.setMask(QRegion)` whenever a child opens, closes, or switches `W1 <-> W1c` so only the active card rectangle(s) accept pointer events—everything else is 100% click-through.
3. **Fullscreen Game Protection**: When the KWin tracker reports an active fullscreen game (`osu!`, Steam), all passive widgets set an empty input region (`QRegion()`) unless the user holds the `Meta` key.

---

## 3. DaVinci Fusion Optical Shader Pipeline (`.qsb` GLSL + KWin Effects)

### Reference Parameters (From [`config/widget_design_tokens.json`](../../config/widget_design_tokens.json))
* **Corner Radius**: `25px` in Expanded Wallpaper Mode (`W1`); `15px` in Over-App Mini Mode (`W1c`) to match KDE rounded corners.
* **Background Gaussian Blur**: `0.120`
* **Window Edge Definition Gaussian Blur**: `0.215` (creates the "popping up from below screen" bevel + liquid Mitosis bridge)
* **Color Correction**: `Saturation: 1.40`, `Contrast: 1.15`, `Gain: 0.65`
* **XY Alpha Displacement**: `X Refraction: +0.005`, `Y Refraction: -0.005`, `Light Angle: 145.0°` (Top-Left), `Light Power: 3.0`, `Spread: 0.0`.

### Dual-Mode Wayland Implementation (Zero Compositor Security Violations)

1. **Wallpaper Mode (`W1`) — Full Fusion GLSL Shader (`src/core/shaders/glass_mitosis.frag.qsb`)**:
   * `wallpaper_provider.py` reads the active KDE wallpaper file from `~/.config/plasma-org.kde.plasma.desktop-appletsrc` (with `inotify` reload on wallpaper change), crops the exact widget `QRect`, and binds it as `sampler2D u_wallpaper`.
   * The fragment shader computes:
     * Smooth minimum SDF of `W1` and `W2`/`W3`: `d = smin(sdRoundBox(p, W1), sdRoundBox(p, W2), k_mitosis)` where `k_mitosis` animates over `350ms cubic-bezier`.
     * Soft alpha ramp (`0.215` edge width) and surface normal `vec2 N = normalize(vec2(dFdx(alpha), dFdy(alpha)))`.
     * UV displacement: `vec2 uv_refr = uv + N * vec2(0.005, -0.005)`.
     * Dual-Kawase blur (`0.120` radius) sampled at `uv_refr`, graded with `Sat 1.40`, `Cont 1.15`, `Gain 0.65`.
     * Directional `145°` specular rim highlight: `rim = pow(max(0.0, dot(N, vec2(-0.819, -0.574))), 3.0) * edge_band`.
2. **Over-App Mini Mode (`W1c`) — Native KWin Compositor Blur + Rim Shader**:
   * Calls `KWindowEffects::enableBlurBehind(win, true, roundedRegion)` and `KWindowEffects::enableBackgroundContrast(win, true, 1.15, 0.65, 1.40, roundedRegion)` so KWin blurs and color-grades the **live moving application windows** underneath.
   * Our `.qsb` shader draws only the translucent `145°` alpha-bevel specular rim and drop-shadow over KWin's live frosted backdrop.

---

## 4. KWin Wayland Active-Window Tracker Script (`src/core/kwin_tracker/`)

Because Wayland clients cannot query other apps' window rectangles directly, Phase 0 installs a lightweight KDE 6 KWin Script registered via `org.kde.KWin /Scripting`:
* Subscribes to `workspace.windowAdded`, `workspace.windowRemoved`, `window.frameGeometryChanged`, `workspace.windowActivated`, and `window.fullScreenChanged`.
* Calls D-Bus method `org.smartwidgets.WindowTracker.UpdateGeometry(rects_json, active_is_fullscreen, active_app_class)`.
* Our daemon compares `rects_json` against each widget's anchor rect to smoothly toggle `W1` (Wallpaper, `R:25px`) $\leftrightarrow$ `W1c` (Mini Fit-Content, `R:15px`, `Pad=16px`) in `260ms`.

