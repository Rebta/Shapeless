[Wiki Home](../INDEX.md) | [← 02 Daemon & Spatial Rules](02-daemon-ipc-and-spatial-rules.md) | [Next: 04 Repo Structure →](04-repo-and-code-structure.md)

# 03 — Pure Vector SVG Icons, Theming & Chat Bubble Color Math

---

## 1. Pure Vector SVG Icon System (Zero Special Unicode Glyphs Rule)

**Mandatory Rule for All Hydrogen & Neon Agents**:
* **NEVER** place special Unicode icon characters (`▶`, `⏸`, `⏭`, `↻`, `✉`, `✦`, `★`, `♥`, `«`, `»`, `✓`, `●`, or emojis) inside QML `Text {}` elements—custom desktop fonts often lack those glyphs and render missing `▯` boxes.
* Every icon across all 8 widgets and Settings **MUST** use our shared QML component `SvgIcon.qml` backed by monochromatic `24×24` SVGs in [`assets/icons/`](../../assets/icons/README.md):

```qml
// src/ui/common/SvgIcon.qml
import QtQuick
import QtQuick.Effects

Item {
    id: root
    property string name: "play"      // resolves to assets/icons/<name>.svg
    property color tint: "#FFFFFF"
    property int size: 16
    width: size; height: size

    Image {
        id: img
        anchors.fill: parent
        source: "file://" + AppPaths.iconsDir + "/" + root.name + ".svg"
        sourceSize: Qt.size(root.size * 2, root.size * 2)
        visible: false
    }
    MultiEffect {
        anchors.fill: img
        source: img
        colorization: 1.0
        colorizationColor: root.tint
    }
}
```

---

## 2. KDE / GTK Accent & Wallpaper Color Extraction (`src/core/daemon/theme_watcher.py`)

1. **Primary KDE Accent Color**: Reads `AccentColor` (or `Colors:Selection -> BackgroundNormal`) from `~/.config/kdeglobals` via `inotify`. Example user KDE accent color: **`#e8c02e`** (`RGB(232, 192, 46)`).
2. **Wallpaper General Palette Fallback (For `03 osu!` When No Custom `profile_hue` Is Set)**: Reads `~/.config/gtk-4.0/colors.css` (Matugen/Pywal) or extracts the dominant vibrant accent from the active KDE wallpaper image via 3-cluster k-means in Python (`Pillow` + `numpy`).

---

## 3. Exact Mathematical Color Derivation for `07 AI` Translucent Glass Chat Bubbles

Given any user **KDE Theme Accent Color** $\text{RGB}_0 = (R_0, G_0, B_0) \in [0, 255]^3$ with HSV representation $(H_0, S_0, V_0)$ (reference example: `#e8c02e` $= \text{RGB}(232, 192, 46)$, or $H_0 = 47.10^\circ, \; S_0 = 0.8017, \; V_0 = 0.9098$):

### A. User Bubble Translucent Glass Fill (`RGBA(89, 64, 6, 192)` / `#594006` for `#e8c02e`)
Applies a non-linear **Gamma-Gain Darkening Curve** ($\gamma = 1.70$, luminance gain $k = 0.409$, $\alpha = 192 \approx 0.753$) so bright KDE accents become rich, deep dark glass with crisp white-text contrast:

$$\text{RGB}_{\text{fill}} = \text{round}\!\left(255 \times 0.409 \times \left(\frac{\text{RGB}_0}{255}\right)^{1.70}\right), \quad \alpha_{\text{fill}} = 192$$

*Exact verification on `#e8c02e` $(232, 192, 46)$*:
* $R_{\text{fill}} = \text{round}(255 \times 0.409 \times (232/255)^{1.70}) = \text{round}(88.82) = \mathbf{89}$
* $G_{\text{fill}} = \text{round}(255 \times 0.409 \times (192/255)^{1.70}) = \text{round}(64.44) = \mathbf{64}$
* $B_{\text{fill}} = \text{round}(255 \times 0.409 \times (46/255)^{1.70}) = \text{round}(5.66) = \mathbf{6}$

*Equivalent HSV form*:
$$H_{\text{fill}} = (H_0 - 5.17^\circ) \bmod 360^\circ, \quad S_{\text{fill}} = \min(1.0, \; 1.1632 \cdot S_0), \quad V_{\text{fill}} = 0.3836 \cdot V_0$$

### B. User Bubble Specular Rim Outline (`RGBA(227, 191, 73, 255)` / `#e3bf49` for `#e8c02e`)
Softens saturation by $0.8462\times$ and scales value by $0.9784\times$ to produce a luminous glass rim:

$$H_{\text{out}} = (H_0 - 1.12^\circ) \bmod 360^\circ, \quad S_{\text{out}} = 0.8462 \cdot S_0, \quad V_{\text{out}} = 0.9784 \cdot V_0, \quad \alpha_{\text{out}} = 255$$

*Exact verification on `#e8c02e`*: $(45.98^\circ, 0.6784, 0.8902) \implies \text{RGB} = \mathbf{(227, 191, 73)}$.

### C. AI Companion Bubble Fixed Palette (Deep Starry Violet)
* **Fill**: `RGBA(50, 17, 79, 206)` (`#32114F`, $\alpha = 0.808$)
* **Specular Rim Outline**: `RGBA(160, 156, 240, 255)` (`#A09CF0`, $\alpha = 1.00$)
* **Floating Prompt Input Bar (`Z4`)**: Fill `RGBA(24, 24, 42, 218)`, Outline `RGBA(165, 180, 252, 255)`.

### Reference Python Helper (`src/core/daemon/theme_watcher.py`)
```python
import colorsys

def derive_user_bubble_colors(rgb0: tuple[int, int, int]) -> dict:
    r0, g0, b0 = rgb0
    # 1. Exact RGB Gamma-Gain Fill Formula (gamma=1.70, k=0.409, alpha=192)
    fill_rgb = tuple(round(255 * 0.409 * ((c / 255.0) ** 1.70)) for c in (r0, g0, b0))
    # 2. Exact HSV Specular Rim Outline Formula
    h0, s0, v0 = colorsys.rgb_to_hsv(r0 / 255.0, g0 / 255.0, b0 / 255.0)
    ho = ((h0 * 360.0 - 1.12) % 360.0) / 360.0
    so = min(1.0, max(0.0, s0 * 0.8462))
    vo = min(1.0, max(0.0, v0 * 0.9784))
    ro, go, bo = colorsys.hsv_to_rgb(ho, so, vo)
    outline_rgb = (round(ro * 255), round(go * 255), round(bo * 255))
    return {
        "fill_rgba": (*fill_rgb, 192),
        "outline_rgba": (*outline_rgb, 255),
    }
```

