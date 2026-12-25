// Unified style-aware surface component for all Shapeless widgets & controls.
// Backed by analytic Gaussian SDF ShaderEffect (glass_surface.frag.qsb) for true,
// zero-artifact dual soft neumorphic shadows, carved insets, and tinted liquid glass.
// Strictly pure ASCII.
import QtQuick

Item {
    id: surfaceRoot

    // Variant: "card" | "button" | "pill" | "input" | "bubble_user" | "bubble_ai" | "chip"
    property string variant: "card"
    property real radius: 12
    property color tintColor: Qt.rgba(0, 0, 0, 0)
    property color borderColorOverride: Qt.rgba(0, 0, 0, 0)
    property real borderWidthOverride: -1
    property bool active: false
    property bool hovered: false
    property bool pressed: false
    property bool recessed: (variant === "input")
    property bool showHighlight: true
    property real opacityMultiplier: 1.0
    property real tintStrength: 1.0
    property bool preserveCircle: false

    // Live style bindings from WidgetHost & ThemeTokens (safe fallbacks for standalone tests)
    readonly property real hostInnerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                                 ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                                 : 1.0
    readonly property real effectiveRadius: preserveCircle
                                            ? Math.max(0.0, Math.min(radius, Math.min(width, height) * 0.5))
                                            : Math.max(0.0, Math.min(radius * hostInnerRadiusScale, Math.min(width, height) * 0.5))
    // Smoothly ramps 0 -> 1 as inner rounding approaches 0% for crisp terminal/square architectural hairlines
    readonly property real sharpnessFactor: preserveCircle
                                            ? 0.0
                                            : Math.max(0.0, Math.min(1.0, 1.0 - hostInnerRadiusScale / 0.25))
    readonly property string uiStyle: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.uiStyle)
                                      ? String(WidgetHost.uiStyle)
                                      : "glassy"
    readonly property int styleModeInt: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.styleMode !== undefined)
                                        ? Number(WidgetHost.styleMode)
                                        : (uiStyle === "matte_frost" ? 1 : (uiStyle === "obsidian_flat" ? 2 : (uiStyle === "tactile_soft" ? 3 : 0)))
    readonly property real hostNeuroIntensity: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveNeuroIntensity !== undefined)
                                               ? Math.max(0.0, Math.min(1.0, Number(WidgetHost.effectiveNeuroIntensity)))
                                               : 0.0
    readonly property real hostNeuroPanelTone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.neuroPanelTone !== undefined)
                                               ? Math.max(-0.50, Math.min(0.50, Number(WidgetHost.neuroPanelTone)))
                                               : 0.0
    readonly property real hostNeuroShadowStrength: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.neuroShadowStrength !== undefined)
                                                    ? Math.max(0.20, Math.min(2.00, Number(WidgetHost.neuroShadowStrength)))
                                                    : 1.0
    readonly property real neuroAmount: (uiStyle === "tactile_soft")
                                        ? Math.max(0.45, hostNeuroIntensity)
                                        : ((uiStyle === "obsidian_flat") ? 0.0 : hostNeuroIntensity)
    readonly property color hostSurfaceColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.surfaceColor)
                                              ? WidgetHost.surfaceColor
                                              : Qt.rgba(0.1686, 0.1804, 0.2078, 1.0)
    readonly property bool hostIsLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property real hostSurfaceOpacity: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.surfaceOpacity !== undefined)
                                               ? Math.max(0.0, Math.min(1.0, Number(WidgetHost.surfaceOpacity)))
                                               : 0.22
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")

    readonly property bool hasCustomTint: tintColor.a > 0.005
    readonly property color effectiveTint: {
        if (hasCustomTint) return tintColor
        if (variant === "bubble_user") return accentColor
        if (variant === "bubble_ai") return Qt.rgba(0.56, 0.52, 0.96, 1.0)
        if (active) return accentColor
        return hostSurfaceColor
    }
    readonly property bool isTintedVariant: hasCustomTint || active || variant === "bubble_user" || variant === "bubble_ai"

    // True Neumorphism rule: matched surface fill, zero hard contrasting border
    readonly property color computedFill: {
        var r = hostSurfaceColor.r
        var g = hostSurfaceColor.g
        var b = hostSurfaceColor.b
        var hoverBoost = hovered ? 0.045 : 0.0

        if (uiStyle === "tactile_soft") {
            // Exact match to parent container background! Depth comes strictly from Gaussian shadows.
            return Qt.rgba(r, g, b, Math.min(1.0, Math.max(0.92, hostSurfaceOpacity) * opacityMultiplier))
        }

        if (uiStyle === "obsidian_flat") {
            if (hostIsLightMode) {
                if (variant === "input") {
                    return Qt.rgba(Math.max(0, r - 0.06), Math.max(0, g - 0.06), Math.max(0, b - 0.06), (active ? 0.96 : 0.90) * opacityMultiplier)
                }
                var lightDelta = (variant === "card") ? -0.02 : (hovered ? -0.055 : -0.03)
                return Qt.rgba(Math.max(0, r + lightDelta), Math.max(0, g + lightDelta), Math.max(0, b + lightDelta), Math.max(0.88, hostSurfaceOpacity) * opacityMultiplier)
            }
            if (variant === "input") {
                return Qt.rgba(r * 0.72, g * 0.72, b * 0.72, (active ? 0.96 : 0.88) * opacityMultiplier)
            }
            var lift = (variant === "card") ? 0.025 : (hovered ? 0.075 : 0.035)
            return Qt.rgba(Math.min(1, r + lift), Math.min(1, g + lift), Math.min(1, b + lift), Math.max(0.86, hostSurfaceOpacity) * opacityMultiplier)
        }

        if (uiStyle === "matte_frost") {
            var frostBase = Math.max(0.28, Math.min(0.66, hostSurfaceOpacity))
            if (hostIsLightMode) {
                if (variant === "input") {
                    return Qt.rgba(Math.max(0, r - 0.08), Math.max(0, g - 0.08), Math.max(0, b - 0.08), (active ? 0.62 : 0.48) * opacityMultiplier)
                }
                return Qt.rgba(Math.min(1, r + 0.04), Math.min(1, g + 0.04), Math.min(1, b + 0.04), (frostBase * 0.78 + hoverBoost * 0.4) * opacityMultiplier)
            }
            if (variant === "input") {
                return Qt.rgba(r * 0.65, g * 0.65, b * 0.65, (active ? 0.54 : 0.42) * opacityMultiplier)
            }
            if (neuroAmount > 0.05) {
                return Qt.rgba(r * 0.85 + 0.06, g * 0.85 + 0.06, b * 0.85 + 0.06, (frostBase * 0.78 + hoverBoost * 0.4) * opacityMultiplier)
            }
            return Qt.rgba(r * 0.60 + 0.12, g * 0.60 + 0.12, b * 0.60 + 0.12, (frostBase * 0.62 + hoverBoost * 0.5) * opacityMultiplier)
        }

        // Glassy: genuine translucent crystal glass (bright airy tactile panels in Light Glass)
        if (hostIsLightMode) {
            if (variant === "bubble_user") {
                return Qt.rgba(r, g, b, (0.52 + hoverBoost * 0.4) * opacityMultiplier)
            }
            if (variant === "bubble_ai") {
                return Qt.rgba(0.92, 0.90, 0.99, (0.56 + hoverBoost * 0.4) * opacityMultiplier)
            }
            if (variant === "input") {
                return Qt.rgba(0.80, 0.84, 0.90, (active ? 0.44 : 0.34) * opacityMultiplier)
            }
            if (variant === "card") {
                var lightCardA = (neuroAmount > 0.05) ? (0.24 + hoverBoost * 0.45) : (0.28 + hoverBoost * 0.5)
                return Qt.rgba(0.985, 0.992, 1.0, Math.min(0.75, lightCardA * opacityMultiplier))
            }
            var lightBtnA = (neuroAmount > 0.05) ? (0.36 + hoverBoost * 0.85) : (0.42 + hoverBoost * 0.95)
            return Qt.rgba(0.995, 0.998, 1.0, Math.min(0.88, lightBtnA * opacityMultiplier))
        }
        if (variant === "bubble_user") {
            return Qt.rgba(r * 0.35 + 0.05, g * 0.35 + 0.05, b * 0.35 + 0.05, (0.34 + hoverBoost * 0.4) * opacityMultiplier)
        }
        if (variant === "bubble_ai") {
            return Qt.rgba(0.18, 0.11, 0.32, (0.34 + hoverBoost * 0.4) * opacityMultiplier)
        }
        if (variant === "input") {
            return Qt.rgba(0.04, 0.06, 0.11, (active ? 0.34 : 0.24) * opacityMultiplier)
        }
        if (variant === "card") {
            var cardA = (neuroAmount > 0.05) ? (0.032 + hoverBoost * 0.35) : (0.045 + hoverBoost * 0.45)
            return Qt.rgba(1.0, 1.0, 1.0, Math.max(0.02, cardA * opacityMultiplier))
        }
        // button / pill / chip
        var btnA = (neuroAmount > 0.05)
                   ? (0.055 + hoverBoost * 0.7)
                   : (0.075 + hoverBoost * 0.85)
        return Qt.rgba(1.0, 1.0, 1.0, Math.max(0.02, btnA * opacityMultiplier))
    }

    // Accent / status tint mixed softly into the surface without turning buttons into muddy flat boxes
    readonly property color computedTint: {
        if (!isTintedVariant) return Qt.rgba(0, 0, 0, 0)
        var tr = effectiveTint.r
        var tg = effectiveTint.g
        var tb = effectiveTint.b
        var ts = Math.max(0.0, Math.min(2.5, tintStrength))
        if (uiStyle === "tactile_soft") {
            if (variant === "bubble_user" || variant === "bubble_ai") return Qt.rgba(tr, tg, tb, Math.min(0.54, 0.26 * ts))
            if (variant === "pill" && active) return Qt.rgba(tr, tg, tb, Math.min(0.54, (hovered ? 0.34 : 0.24) * ts))
            if (variant === "button" && active) return Qt.rgba(tr, tg, tb, Math.min(0.54, (hovered ? 0.32 : 0.22) * ts))
            return Qt.rgba(tr, tg, tb, Math.min(0.54, (active ? 0.24 : 0.16) * ts))
        }
        if (variant === "bubble_user") return Qt.rgba(tr, tg, tb, Math.min(0.76, 0.48 * ts))
        if (variant === "bubble_ai") return Qt.rgba(0.52, 0.46, 0.94, Math.min(0.76, 0.38 * ts))
        if (active) return Qt.rgba(tr, tg, tb, Math.min(0.72, (hovered ? 0.40 : 0.28) * ts))
        return Qt.rgba(tr, tg, tb, Math.min(0.72, (hovered ? 0.28 : 0.18) * ts))
    }

    // Borders fade out cleanly in Neumorphism (Tactile Soft & soft-edge Glassy),
    // while crisp square/terminal rounding (sharpnessFactor -> 1) sharpens hairline edge definition.
    readonly property color computedBorderColor: {
        var sharp = sharpnessFactor
        var inkR = hostIsLightMode ? 0.06 : 1.0
        var inkG = hostIsLightMode ? 0.09 : 1.0
        var inkB = hostIsLightMode ? 0.16 : 1.0
        if (uiStyle === "tactile_soft") {
            // Pure Soft UI: zero hard borders when rounded; delicate structural bevel only at razor-sharp 0%
            if (sharp > 0.55) {
                return Qt.rgba(inkR, inkG, inkB, (hostIsLightMode ? 0.14 : 0.10) * ((sharp - 0.55) / 0.45))
            }
            return Qt.rgba(0, 0, 0, 0)
        }
        var neuroFade = Math.max(sharp * 0.65, 1.0 - 0.92 * neuroAmount)
        if (neuroFade <= 0.04) {
            return Qt.rgba(0, 0, 0, 0)
        }
        var sharpBoost = 0.08 * sharp
        if (borderColorOverride.a > 0.005) {
            return Qt.rgba(borderColorOverride.r, borderColorOverride.g, borderColorOverride.b, Math.min(1.0, (borderColorOverride.a + sharpBoost) * neuroFade))
        }
        if (uiStyle === "obsidian_flat") {
            if (isTintedVariant) return Qt.rgba(effectiveTint.r, effectiveTint.g, effectiveTint.b, Math.min(1.0, (active ? 0.72 : 0.42) + sharpBoost))
            return Qt.rgba(inkR, inkG, inkB, Math.min(1.0, (hovered ? 0.24 : 0.13) + sharpBoost))
        }
        if (variant === "bubble_user") return Qt.rgba(accentColor.r, accentColor.g, accentColor.b, Math.min(1.0, (0.62 + sharpBoost) * neuroFade))
        if (variant === "bubble_ai") return Qt.rgba(0.66, 0.64, 0.96, Math.min(1.0, (0.56 + sharpBoost) * neuroFade))
        if (isTintedVariant) return Qt.rgba(effectiveTint.r, effectiveTint.g, effectiveTint.b, Math.min(1.0, ((active ? 0.66 : 0.42) + sharpBoost) * neuroFade))
        return Qt.rgba(inkR, inkG, inkB, Math.min(1.0, ((hovered ? 0.26 : 0.15) + sharpBoost) * neuroFade))
    }

    readonly property real computedBorderWidth: {
        var sharp = sharpnessFactor
        if (uiStyle === "tactile_soft") return (sharp > 0.55) ? 1.0 : 0.0
        if (neuroAmount > 0.65 && sharp <= 0.35) return 0.0
        if (borderWidthOverride >= 0) return Math.max(sharp > 0.35 ? 1.0 : 0.0, borderWidthOverride * (1.0 - neuroAmount))
        return (variant === "bubble_user" || variant === "bubble_ai") ? 1.1 : 1.0
    }

    readonly property real computedElevScale: {
        if (variant === "card") return 0.62
        if (variant === "chip") return 0.72
        return 1.0
    }

    // Shadow bleed margin outside the element bounds (never alters layout width/height).
    // Cards keep a tight pad so stacked list rows never overlap; interactive pills/buttons get generous soft bloom.
    readonly property real shadowPad: {
        if (neuroAmount <= 0.01 || variant === "input") return 2
        if (variant === "card") return Math.round(5 + 4 * neuroAmount)
        return Math.round(7 + 9 * neuroAmount)
    }

    // Smoothly animate between extruded (0.0) and recessed/pressed (1.0)
    readonly property real targetRecessed: (recessed || pressed) ? 1.0 : 0.0
    property real animRecessed: targetRecessed
    Behavior on animRecessed {
        NumberAnimation { duration: 130; easing.type: Easing.OutCubic }
    }

    property real animHovered: hovered ? 1.0 : 0.0
    Behavior on animHovered {
        NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
    }

    ShaderEffect {
        id: surfaceShader
        z: -1
        x: -surfaceRoot.shadowPad
        y: -surfaceRoot.shadowPad
        width: surfaceRoot.width + surfaceRoot.shadowPad * 2
        height: surfaceRoot.height + surfaceRoot.shadowPad * 2
        visible: surfaceRoot.width > 1 && surfaceRoot.height > 1 && surfaceRoot.opacityMultiplier > 0.005

        property vector2d u_size: Qt.vector2d(Math.max(1.0, width), Math.max(1.0, height))
        property real u_pad: surfaceRoot.shadowPad
        property real u_radius: surfaceRoot.effectiveRadius
        property color u_fillColor: surfaceRoot.computedFill
        property color u_tintColor: surfaceRoot.computedTint
        property color u_borderColor: surfaceRoot.computedBorderColor
        property real u_borderWidth: surfaceRoot.computedBorderWidth
        property real u_styleMode: surfaceRoot.styleModeInt
        property real u_neuro: surfaceRoot.neuroAmount
        property real u_recessed: surfaceRoot.animRecessed
        property real u_hovered: surfaceRoot.animHovered
        property real u_active: surfaceRoot.active ? 1.0 : 0.0
        property real u_elevScale: surfaceRoot.computedElevScale
        property real u_panelTone: surfaceRoot.hostNeuroPanelTone
        property real u_shadowStrength: surfaceRoot.hostNeuroShadowStrength
        property real u_lightMode: surfaceRoot.hostIsLightMode ? 1.0 : 0.0

        Behavior on u_radius { NumberAnimation { duration: 130; easing.type: Easing.OutCubic } }
        Behavior on u_lightMode { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        Behavior on u_fillColor { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }
        Behavior on u_tintColor { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }
        Behavior on u_borderColor { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }

        fragmentShader: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.customSurfaceShaderUrl && String(WidgetHost.customSurfaceShaderUrl).length > 0)
                        ? String(WidgetHost.customSurfaceShaderUrl)
                        : ((typeof AppPaths !== "undefined" && AppPaths)
                           ? ("file://" + AppPaths.shadersDir + "/glass_surface.frag.qsb")
                           : Qt.resolvedUrl("../shaders/glass_surface.frag.qsb"))
    }

    // Optional Tier B custom theme chrome decorator overlay
    Loader {
        id: customSurfaceChrome
        anchors.fill: parent
        z: 10
        active: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.customSurfaceChromeUrl && String(WidgetHost.customSurfaceChromeUrl).length > 0)
        source: active ? String(WidgetHost.customSurfaceChromeUrl) : ""
        asynchronous: true
        onLoaded: {
            if (item && item.hasOwnProperty("cornerRadius")) item.cornerRadius = Qt.binding(function() { return surfaceRoot.effectiveRadius })
            if (item && item.hasOwnProperty("accentColor")) item.accentColor = Qt.binding(function() { return surfaceRoot.accentColor })
        }
    }
}
