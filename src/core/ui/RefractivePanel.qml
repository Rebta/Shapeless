// Reusable DaVinci Fusion Optical Glass & Single-Surface Mitosis Container
// Supports Wallpaper GLSL Mode (W1, R=25px) <-> dynamic frosted glass (W1c / over-app / shader off)
// + animated W2/W3 Mitosis.
//
// Shadow bleed margin: when hosted by LayerShellWindow (WidgetHost) with shadowPad > 0, the
// window is 2*pad larger than this panel and the panel sits at (pad, pad). The wallpaper
// texture and the glass ShaderEffect extend pad px beyond the panel on every side so the
// Gaussian rim feather and drop shadow are never clipped, while every widget coordinate
// (primaryRect, childRect2/3, content) stays in the unpadded logical surface space.
import QtQuick
import QtQuick.Window

Item {
    id: root

    // Global multi-monitor scale guardrail: clamp(min(W/2560, H/1440), 0.75, 1.25)
    readonly property real scaleFactor: {
        var sw = (Screen.width > 0) ? Screen.width : 2560
        var sh = (Screen.height > 0) ? Screen.height : 1440
        var ratio = Math.min(sw / 2560.0, sh / 1440.0)
        return Math.max(0.75, Math.min(1.25, ratio))
    }

    // Host bridge (LayerShellWindow) - absent in plain QQmlEngine unit tests
    readonly property bool hasHost: typeof WidgetHost !== "undefined" && WidgetHost !== null && WidgetHost !== undefined
    function hostReal(name, fallback) {
        if (!root.hasHost) {
            return fallback
        }
        var v = WidgetHost[name]
        return (v === undefined || v === null || isNaN(v)) ? fallback : Number(v)
    }

    readonly property real shadowPad: Math.max(0, hostReal("shadowPad", 0))

    property string widgetId: (typeof WidgetId !== "undefined") ? WidgetId : "default"
    property bool isCompact: false
    property real cornerRadius: isCompact ? hostReal("compactRadiusPx", 15.0) : hostReal("wallpaperRadiusPx", 25.0)
    property real mitosisProgress: 0.0   // 0.0 = merged, 1.0 = split across 16px gap
    readonly property bool isLightMode: root.hasHost && WidgetHost.isLightMode === true
    property color glassTint: isLightMode ? Qt.rgba(0.96, 0.98, 1.0, 0.08) : Qt.rgba(0.08, 0.09, 0.14, 0.22)

    // Panel geometry in surface-local pixels (rect2/rect3 width <= 0 disables child)
    property rect primaryRect: Qt.rect(0, 0, width, height)
    property rect childRect2: Qt.rect(0, 0, 0, 0)
    property rect childRect3: Qt.rect(0, 0, 0, 0)

    // Relative anchor specs for closing Mitosis so children stay tethered even if primaryRect moves/resizes
    property var _child2Spec: null
    property var _child3Spec: null

    // Reference Fusion optical & multi-style tokens, live from WidgetHost
    readonly property string uiStyle: (root.hasHost && WidgetHost.uiStyle !== undefined)
                                      ? String(WidgetHost.uiStyle)
                                      : "glassy"
    readonly property int styleMode: (root.hasHost && WidgetHost.styleMode !== undefined)
                                     ? Number(WidgetHost.styleMode)
                                     : 0
    readonly property bool neuroEdgeEnabled: root.hasHost && WidgetHost.neuroEdgeEnabled === true
    readonly property real neuroIntensity: hostReal("effectiveNeuroIntensity", 0.0)
    readonly property real neuroPanelTone: hostReal("neuroPanelTone", 0.0)
    readonly property real neuroShadowStrength: hostReal("neuroShadowStrength", 1.0)
    readonly property color surfaceColor: (root.hasHost && WidgetHost.surfaceColor !== undefined)
                                          ? WidgetHost.surfaceColor
                                          : Qt.rgba(0.078, 0.110, 0.157, 0.22)
    readonly property real grainStrength: hostReal("grainStrength", 0.0)
    property real bgBlur: hostReal("bgBlur", 0.120)
    property real edgeBlur: hostReal("edgeBlur", 0.215)
    property real saturation: hostReal("saturation", 1.40)
    property real contrast: hostReal("contrast", 1.15)
    property real gain: hostReal("glassGain", 0.65)
    property real lightPower: 3.0
    property vector2d refraction: Qt.vector2d(0.005, -0.005)

    // Native KWin 6 C++ glass plugin pass-through (0.00-frame latency at locked 144Hz).
    // When active, KWin renders the Dual-Kawase + Snell + DaVinci + Mitosis + RimGlow glass
    // directly inside its GPU pass, so client-side blur FBOs and ShaderEffect turn off cleanly.
    // Automatically hands back to client-side ShaderEffect when a Tier B custom GLSL theme shader is active.
    readonly property string customPanelShaderUrl: (root.hasHost && WidgetHost.customPanelShaderUrl !== undefined)
                                                   ? String(WidgetHost.customPanelShaderUrl)
                                                   : ""
    readonly property string customPanelChromeUrl: (root.hasHost && WidgetHost.customPanelChromeUrl !== undefined)
                                                   ? String(WidgetHost.customPanelChromeUrl)
                                                   : ""
    readonly property string customOverlayImageUrl: (root.hasHost && WidgetHost.customOverlayImageUrl !== undefined)
                                                    ? String(WidgetHost.customOverlayImageUrl)
                                                    : ""
    readonly property real customOverlayOpacity: hostReal("customOverlayOpacity", 0.0)
    readonly property bool compositorGlassActive: root.hasHost && WidgetHost.compositorGlassActive === true && customPanelShaderUrl.length === 0

    // Dynamic over-app shading: frosted translucent glass (KWin blur-behind) instead of the
    // frozen wallpaper whenever compact, summoned over an app, or Wallpaper GLSL mode is off.
    readonly property bool dynamicGlassMode: root.isCompact
        || (root.hasHost && (WidgetHost.overApp === true || WidgetHost.wallpaperShaderEnabled === false))

    // GPU sub-rect UV panning uniform: (0, 0, 1, 1) for local area captures;
    // (u0, v0, uw, vh) while dragging over a cached whole-monitor texture (zero uploads!).
    readonly property vector4d backdropUvRect: (root.hasHost && WidgetHost.backdropUvRect !== undefined)
                                               ? WidgetHost.backdropUvRect
                                               : Qt.vector4d(0.0, 0.0, 1.0, 1.0)
    readonly property bool uvPanActive: backdropUvRect.z < 0.999 || backdropUvRect.w < 0.999
                                        || Math.abs(backdropUvRect.x) > 0.0005
                                        || Math.abs(backdropUvRect.y) > 0.0005

    // Lean 3-FBO Dual-Kawase blur pyramid (1/2x -> 1/4x -> 1/2x -> hardware bilinear in glass):
    // Eliminates BOTH full-res (1x) intermediate FBO passes, cutting iGPU fillrate and
    // texture bandwidth by >4x while preserving identical creamy Kawase blur quality.
    // During GPU UV panning, wallpaperSource holds the cached monitor texture once (no re-render)
    // and kawaseDown2 samples only the moving u_uvRect sub-region in ~0.35 ms.
    readonly property bool blurActive: root.bgBlur > 0.0005
    readonly property real kawaseOffset: Math.max(0.0, Math.min(2.2, Math.pow(Math.max(0.0, root.bgBlur), 0.72) * 3.0))
    readonly property real paddedWidth: Math.max(1, root.width + 2 * root.shadowPad)
    readonly property real paddedHeight: Math.max(1, root.height + 2 * root.shadowPad)
    readonly property int halfTexWidth: Math.max(2, Math.round(paddedWidth * 0.5))
    readonly property int halfTexHeight: Math.max(2, Math.round(paddedHeight * 0.5))
    readonly property int quarterTexWidth: Math.max(2, Math.round(paddedWidth * 0.25))
    readonly property int quarterTexHeight: Math.max(2, Math.round(paddedHeight * 0.25))
    readonly property int srcTexWidth: root.uvPanActive
                                       ? Math.max(2, wallpaperImage.implicitWidth > 1 ? wallpaperImage.implicitWidth : root.halfTexWidth)
                                       : (root.blurActive ? root.halfTexWidth : Math.max(2, Math.round(paddedWidth)))
    readonly property int srcTexHeight: root.uvPanActive
                                        ? Math.max(2, wallpaperImage.implicitHeight > 1 ? wallpaperImage.implicitHeight : root.halfTexHeight)
                                        : (root.blurActive ? root.halfTexHeight : Math.max(2, Math.round(paddedHeight)))
    readonly property int blurTexWidth: root.blurActive ? root.halfTexWidth : Math.max(2, Math.round(paddedWidth))
    readonly property int blurTexHeight: root.blurActive ? root.halfTexHeight : Math.max(2, Math.round(paddedHeight))
    readonly property string kawaseVertShader: (typeof AppPaths !== "undefined" && AppPaths)
                                               ? ("file://" + AppPaths.shadersDir + "/kawase_blur.vert.qsb")
                                               : "../shaders/kawase_blur.vert.qsb"
    readonly property string kawaseFragShader: (typeof AppPaths !== "undefined" && AppPaths)
                                               ? ("file://" + AppPaths.shadersDir + "/kawase_blur.frag.qsb")
                                               : "../shaders/kawase_blur.frag.qsb"

    // Default content goes inside the overlay container above the glass shader
    default property alias content: contentLayer.data

    Behavior on cornerRadius {
        enabled: Boolean(root.Window.window && root.Window.window.visible)
        NumberAnimation { duration: 260; easing.type: Easing.OutCubic }
    }
    Behavior on mitosisProgress {
        NumberAnimation { duration: 320; easing.type: Easing.OutCubic }
    }

    function lerp(a, b, t) {
        return a + (b - a) * t
    }

    function smoothstep(edge0, edge1, x) {
        var u = Math.max(0.0, Math.min(1.0, (x - edge0) / Math.max(0.0001, edge1 - edge0)))
        return u * u * (3.0 - 2.0 * u)
    }

    function detectChildSide(r, p) {
        var rightGap = r.x - (p.x + p.width)
        var leftGap = p.x - (r.x + r.width)
        var bottomGap = r.y - (p.y + p.height)
        var topGap = p.y - (r.y + r.height)
        var bestSide = "right"
        var bestGap = rightGap
        if (leftGap > bestGap) { bestGap = leftGap; bestSide = "left" }
        if (bottomGap > bestGap) { bestGap = bottomGap; bestSide = "bottom" }
        if (topGap > bestGap) { bestGap = topGap; bestSide = "top" }
        if (bestGap >= -4) {
            return { side: bestSide, gap: Math.max(0, bestGap) }
        }
        var dx = (r.x + r.width * 0.5) - (p.x + p.width * 0.5)
        var dy = (r.y + r.height * 0.5) - (p.y + p.height * 0.5)
        if (Math.abs(dx) >= Math.abs(dy)) {
            return { side: dx >= 0 ? "right" : "left", gap: 16 }
        }
        return { side: dy >= 0 ? "bottom" : "top", gap: 16 }
    }

    function captureChildSpec(r, p) {
        if (r.width <= 1 || r.height <= 1) {
            return null
        }
        var info = detectChildSide(r, p)
        var perpAlign = "start"
        var perpOffset = 0
        if (info.side === "right" || info.side === "left") {
            if (Math.abs((r.y + r.height) - (p.y + p.height)) <= 3) {
                perpAlign = "end"
            } else if (Math.abs((r.y + r.height * 0.5) - (p.y + p.height * 0.5)) <= 3) {
                perpAlign = "center"
            } else {
                perpAlign = "start"
                perpOffset = r.y - p.y
            }
        } else {
            if (Math.abs((r.x + r.width) - (p.x + p.width)) <= 3) {
                perpAlign = "end"
            } else if (Math.abs((r.x + r.width * 0.5) - (p.x + p.width * 0.5)) <= 3) {
                perpAlign = "center"
            } else {
                perpAlign = "start"
                perpOffset = r.x - p.x
            }
        }
        return {
            side: info.side,
            gap: info.gap,
            w: r.width,
            h: r.height,
            perpAlign: perpAlign,
            perpOffset: perpOffset
        }
    }

    function resolveChildTarget(targetRect, spec, p) {
        if (targetRect.width > 1 && targetRect.height > 1) {
            var liveInfo = detectChildSide(targetRect, p)
            return { rect: targetRect, side: liveInfo.side }
        }
        if (!spec || spec.w <= 1 || spec.h <= 1) {
            return null
        }
        var rx = p.x
        var ry = p.y
        if (spec.side === "right") {
            rx = p.x + p.width + spec.gap
            ry = (spec.perpAlign === "end")
                 ? (p.y + p.height - spec.h)
                 : ((spec.perpAlign === "center") ? (p.y + (p.height - spec.h) * 0.5) : (p.y + spec.perpOffset))
        } else if (spec.side === "left") {
            rx = p.x - spec.gap - spec.w
            ry = (spec.perpAlign === "end")
                 ? (p.y + p.height - spec.h)
                 : ((spec.perpAlign === "center") ? (p.y + (p.height - spec.h) * 0.5) : (p.y + spec.perpOffset))
        } else if (spec.side === "bottom") {
            ry = p.y + p.height + spec.gap
            rx = (spec.perpAlign === "end")
                 ? (p.x + p.width - spec.w)
                 : ((spec.perpAlign === "center") ? (p.x + (p.width - spec.w) * 0.5) : (p.x + spec.perpOffset))
        } else {
            ry = p.y - spec.gap - spec.h
            rx = (spec.perpAlign === "end")
                 ? (p.x + p.width - spec.w)
                 : ((spec.perpAlign === "center") ? (p.x + (p.width - spec.w) * 0.5) : (p.x + spec.perpOffset))
        }
        return { rect: Qt.rect(rx, ry, spec.w, spec.h), side: spec.side }
    }

    // Smoothly emerge a Mitosis child strictly FROM INSIDE primaryRect (startRect subset of p)
    // and absorb strictly BACK INSIDE primaryRect so there is zero pop and zero reverse-bounce.
    function animatedChildRect(targetRect, spec, progress) {
        if (progress <= 0.004) {
            return Qt.rect(0, 0, 0, 0)
        }
        var p = effectivePrimaryRect
        if (p.width <= 1 || p.height <= 1) {
            return Qt.rect(0, 0, 0, 0)
        }
        var resolved = resolveChildTarget(targetRect, spec, p)
        if (!resolved) {
            return Qt.rect(0, 0, 0, 0)
        }
        var r = resolved.rect
        var side = resolved.side
        var t = Math.max(0.0, Math.min(1.0, progress))
        var inset = Math.min(8.0, p.width * 0.12, p.height * 0.12)
        var maxInW = Math.max(8.0, p.width - inset * 2.0)
        var maxInH = Math.max(8.0, p.height - inset * 2.0)

        var startX = p.x + inset
        var startY = p.y + inset
        var startW = Math.min(r.width, maxInW)
        var startH = Math.min(r.height, maxInH)

        if (side === "right") {
            startW = Math.max(16.0, Math.min(r.width * 0.32, maxInW))
            startH = Math.max(16.0, Math.min(r.height, maxInH))
            startX = p.x + p.width - inset - startW
            startY = Math.max(p.y + inset, Math.min(p.y + p.height - inset - startH, r.y + (r.height - startH) * 0.5))
        } else if (side === "left") {
            startW = Math.max(16.0, Math.min(r.width * 0.32, maxInW))
            startH = Math.max(16.0, Math.min(r.height, maxInH))
            startX = p.x + inset
            startY = Math.max(p.y + inset, Math.min(p.y + p.height - inset - startH, r.y + (r.height - startH) * 0.5))
        } else if (side === "bottom") {
            startH = Math.max(16.0, Math.min(r.height * 0.32, maxInH))
            startW = Math.max(16.0, Math.min(r.width, maxInW))
            startY = p.y + p.height - inset - startH
            startX = Math.max(p.x + inset, Math.min(p.x + p.width - inset - startW, r.x + (r.width - startW) * 0.5))
        } else {
            // top
            startH = Math.max(16.0, Math.min(r.height * 0.32, maxInH))
            startW = Math.max(16.0, Math.min(r.width, maxInW))
            startY = p.y + inset
            startX = Math.max(p.x + inset, Math.min(p.x + p.width - inset - startW, r.x + (r.width - startW) * 0.5))
        }

        return Qt.rect(
            lerp(startX, r.x, t),
            lerp(startY, r.y, t),
            lerp(startW, r.width, t),
            lerp(startH, r.height, t)
        )
    }

    // Liquid bridge smoothness k: strictly 0 when tucked inside W1 (p<=0.08 -> zero outward bulge!)
    // and strictly 0 at rest (p>=0.995 -> unwarped crisp edges), peaking smoothly across the 16px gap.
    function bridgeKForProgress(p) {
        if (p <= 0.08 || p >= 0.995) {
            return 0.0
        }
        var rise = smoothstep(0.08, 0.42, p)
        var fall = 1.0 - smoothstep(0.58, 0.995, p)
        return 24.0 * rise * fall
    }

    // Cluster liquid-glass morph state driven by WidgetHost when switching widgets in a slot group
    readonly property bool morphActive: root.hasHost && WidgetHost.morphActive === true
    readonly property rect morphRect: (root.hasHost && WidgetHost.morphRect !== undefined)
        ? WidgetHost.morphRect
        : Qt.rect(0, 0, 0, 0)
    readonly property real morphContentOpacity: root.hasHost ? hostReal("morphContentOpacity", 1.0) : 1.0
    readonly property real morphContentOffsetX: root.hasHost ? hostReal("morphContentOffsetX", 0.0) : 0.0
    readonly property real morphMitosisScale: root.hasHost ? hostReal("morphMitosisScale", 1.0) : 1.0

    // Independent child mitosis animators so opening W2 never re-shows a cached W3 (and vice versa)
    readonly property bool _hasChild2: childRect2.width > 1 && childRect2.height > 1
    readonly property bool _hasChild3: childRect3.width > 1 && childRect3.height > 1
    property real _child2Anim: _hasChild2 ? 1.0 : 0.0
    property real _child3Anim: _hasChild3 ? 1.0 : 0.0
    Behavior on _child2Anim {
        NumberAnimation { duration: 320; easing.type: Easing.OutCubic }
    }
    Behavior on _child3Anim {
        NumberAnimation { duration: 320; easing.type: Easing.OutCubic }
    }

    readonly property rect effectivePrimaryRect: (root.morphActive && root.morphRect.width > 1 && root.morphRect.height > 1)
        ? root.morphRect
        : root.primaryRect
    readonly property real effectiveMitosisProgress: root.mitosisProgress * root.morphMitosisScale
    readonly property real effectiveChild2Progress: Math.min(effectiveMitosisProgress, _child2Anim * root.morphMitosisScale)
    readonly property real effectiveChild3Progress: Math.min(effectiveMitosisProgress, _child3Anim * root.morphMitosisScale)
    readonly property real child2ContentOpacity: Math.max(0.0, Math.min(1.0, (effectiveChild2Progress - 0.18) / 0.62))
    readonly property real child3ContentOpacity: Math.max(0.0, Math.min(1.0, (effectiveChild3Progress - 0.18) / 0.62))
    readonly property rect effectiveRect2: animatedChildRect(childRect2, _child2Spec, effectiveChild2Progress)
    readonly property rect effectiveRect3: animatedChildRect(childRect3, _child3Spec, effectiveChild3Progress)
    readonly property real effectiveMitosisK: Math.max(
        bridgeKForProgress(effectiveChild2Progress),
        bridgeKForProgress(effectiveChild3Progress)
    )

    // Logical rect -> padded shader-space vec4
    function shaderRect(r) {
        if (r.width <= 0 || r.height <= 0) {
            return Qt.vector4d(0, 0, 0, 0)
        }
        return Qt.vector4d(r.x + root.shadowPad, r.y + root.shadowPad, r.width, r.height)
    }

    function shaderRectArray(r) {
        if (r.width <= 0 || r.height <= 0) {
            return [0.0, 0.0, 0.0, 0.0]
        }
        return [r.x + root.shadowPad, r.y + root.shadowPad, r.width, r.height]
    }

    function pushCompositorGlass() {
        if (!root.hasHost || !root.compositorGlassActive || typeof WidgetHost.syncCompositorGlass !== "function") {
            return
        }
        WidgetHost.syncCompositorGlass({
            "visible": root.visible,
            "opacity": root.opacity,
            "cornerRadius": root.cornerRadius,
            "mitosisK": root.effectiveMitosisK,
            "shadowPad": root.shadowPad,
            "bgBlur": root.bgBlur,
            "edgeBlur": root.edgeBlur,
            "saturation": root.saturation,
            "contrast": root.contrast,
            "gain": root.gain,
            "lightPower": root.lightPower,
            "styleMode": root.styleMode,
            "neuroIntensity": root.neuroIntensity,
            "neuroPanelTone": root.neuroPanelTone,
            "neuroShadowStrength": root.neuroShadowStrength,
            "surfaceRgba": [root.surfaceColor.r, root.surfaceColor.g, root.surfaceColor.b, root.surfaceColor.a],
            "grainStrength": root.grainStrength,
            "rect1": root.shaderRectArray(root.effectivePrimaryRect),
            "rect2": root.shaderRectArray(root.effectiveRect2),
            "rect3": root.shaderRectArray(root.effectiveRect3),
            "tintRgba": [root.glassTint.r, root.glassTint.g, root.glassTint.b, root.glassTint.a]
        })
    }

    function reportRestPrimaryRect() {
        if (root.hasHost && typeof WidgetHost.setRestPrimaryRect === "function"
                && primaryRect.width > 0 && primaryRect.height > 0) {
            WidgetHost.setRestPrimaryRect(primaryRect.x, primaryRect.y, primaryRect.width, primaryRect.height)
        }
    }

    function reportInputRegions() {
        if (!root.hasHost) {
            return
        }
        var regions = []
        var activePrimary = (root.morphActive && root.morphRect.width > 1 && root.morphRect.height > 1)
            ? root.morphRect
            : root.primaryRect
        if (activePrimary.width > 0 && activePrimary.height > 0) {
            regions.push({ x: activePrimary.x, y: activePrimary.y, width: activePrimary.width, height: activePrimary.height })
        }
        if (!root.morphActive) {
            if (childRect2.width > 0 && childRect2.height > 0) {
                regions.push({ x: childRect2.x, y: childRect2.y, width: childRect2.width, height: childRect2.height })
            }
            if (childRect3.width > 0 && childRect3.height > 0) {
                regions.push({ x: childRect3.x, y: childRect3.y, width: childRect3.width, height: childRect3.height })
            }
        }
        WidgetHost.updateInputRects(regions)
    }

    onPrimaryRectChanged: {
        if (effectiveChild2Progress <= 0.005 && childRect2.width <= 1) _child2Spec = null
        if (effectiveChild3Progress <= 0.005 && childRect3.width <= 1) _child3Spec = null
        reportRestPrimaryRect()
        reportInputRegions()
        pushCompositorGlass()
    }
    onEffectivePrimaryRectChanged: {
        reportInputRegions()
        pushCompositorGlass()
    }
    onEffectiveRect2Changed: pushCompositorGlass()
    onEffectiveRect3Changed: pushCompositorGlass()
    onEffectiveMitosisKChanged: pushCompositorGlass()
    onCornerRadiusChanged: pushCompositorGlass()
    onGlassTintChanged: pushCompositorGlass()
    onBgBlurChanged: pushCompositorGlass()
    onEdgeBlurChanged: pushCompositorGlass()
    onSaturationChanged: pushCompositorGlass()
    onContrastChanged: pushCompositorGlass()
    onGainChanged: pushCompositorGlass()
    onLightPowerChanged: pushCompositorGlass()
    onStyleModeChanged: pushCompositorGlass()
    onNeuroIntensityChanged: pushCompositorGlass()
    onNeuroPanelToneChanged: pushCompositorGlass()
    onNeuroShadowStrengthChanged: pushCompositorGlass()
    onSurfaceColorChanged: pushCompositorGlass()
    onGrainStrengthChanged: pushCompositorGlass()
    onOpacityChanged: pushCompositorGlass()
    onVisibleChanged: pushCompositorGlass()
    onWidthChanged: pushCompositorGlass()
    onHeightChanged: pushCompositorGlass()
    onCompositorGlassActiveChanged: pushCompositorGlass()
    onMorphActiveChanged: {
        reportInputRegions()
        pushCompositorGlass()
    }
    onChildRect2Changed: {
        if (childRect2.width > 1 && childRect2.height > 1) {
            _child2Spec = captureChildSpec(childRect2, effectivePrimaryRect)
        }
        reportInputRegions()
        pushCompositorGlass()
    }
    onChildRect3Changed: {
        if (childRect3.width > 1 && childRect3.height > 1) {
            _child3Spec = captureChildSpec(childRect3, effectivePrimaryRect)
        }
        reportInputRegions()
        pushCompositorGlass()
    }
    onIsCompactChanged: {
        if (root.hasHost) {
            WidgetHost.setCompactMode(isCompact)
        }
        reportRestPrimaryRect()
        reportInputRegions()
        pushCompositorGlass()
    }
    Component.onCompleted: {
        if (childRect2.width > 1 && childRect2.height > 1) {
            _child2Spec = captureChildSpec(childRect2, effectivePrimaryRect)
        }
        if (childRect3.width > 1 && childRect3.height > 1) {
            _child3Spec = captureChildSpec(childRect3, effectivePrimaryRect)
        }
        reportRestPrimaryRect()
        reportInputRegions()
        pushCompositorGlass()
    }

    // Automatically raise hovered widget above all apps and other widgets via LayerOverlay
    HoverHandler {
        id: rootHover
        onHoveredChanged: {
            if (root.hasHost) {
                WidgetHost.setHovered(hovered)
            }
        }
    }

    // Cached live/wallpaper backdrop texture (covers the padded area; inactive when KWin plugin handles glass).
    Image {
        id: wallpaperImage
        x: -root.shadowPad
        y: -root.shadowPad
        width: root.paddedWidth
        height: root.paddedHeight
        visible: !root.compositorGlassActive
        source: root.compositorGlassActive
                ? ""
                : ("image://wallpaper/" + root.widgetId + (root.hasHost ? ("?rev=" + WidgetHost.backdropRevision) : ""))
        fillMode: Image.Stretch
        smooth: true
        mipmap: false
        cache: false
    }

    ShaderEffectSource {
        id: wallpaperSource
        x: -root.shadowPad
        y: -root.shadowPad
        width: root.paddedWidth
        height: root.paddedHeight
        sourceItem: wallpaperImage
        hideSource: true
        live: !root.compositorGlassActive
        smooth: true
        textureSize: Qt.size(root.srcTexWidth, root.srcTexHeight)
        wrapMode: ShaderEffectSource.ClampToEdge
        visible: false
    }

    // Dual-Kawase Pass 1: Downsample 1/2x -> 1/4x (also crops u_uvRect directly on GPU during drag!)
    ShaderEffect {
        id: kawaseDown2
        width: root.blurActive ? root.quarterTexWidth : root.blurTexWidth
        height: root.blurActive ? root.quarterTexHeight : root.blurTexHeight
        blending: false
        visible: !root.compositorGlassActive
        property variant srcTex: wallpaperSource
        property vector2d u_halfpixel: Qt.vector2d(0.5 / root.srcTexWidth, 0.5 / root.srcTexHeight)
        property real u_offset: root.blurActive ? (root.kawaseOffset * 1.15) : 0.0
        property real u_satComp: 1.0
        property vector4d u_uvRect: root.backdropUvRect
        vertexShader: root.kawaseVertShader
        fragmentShader: root.kawaseFragShader
    }
    ShaderEffectSource {
        id: kawaseDown2Src
        sourceItem: kawaseDown2
        hideSource: true
        live: !root.compositorGlassActive && (root.blurActive || root.uvPanActive)
        smooth: true
        textureSize: Qt.size(root.blurActive ? root.quarterTexWidth : root.blurTexWidth,
                             root.blurActive ? root.quarterTexHeight : root.blurTexHeight)
        wrapMode: ShaderEffectSource.ClampToEdge
        visible: false
    }

    // Dual-Kawase Pass 2: Upsample 1/4x -> 1/2x (sampled cleanly via hardware bilinear in glassShader)
    ShaderEffect {
        id: kawaseUp1
        width: root.halfTexWidth
        height: root.halfTexHeight
        blending: false
        visible: !root.compositorGlassActive
        property variant srcTex: kawaseDown2Src
        property vector2d u_halfpixel: Qt.vector2d(0.5 / root.quarterTexWidth, 0.5 / root.quarterTexHeight)
        property real u_offset: root.kawaseOffset * 1.25
        property real u_satComp: 1.06
        property vector4d u_uvRect: Qt.vector4d(0.0, 0.0, 1.0, 1.0)
        vertexShader: root.kawaseVertShader
        fragmentShader: root.kawaseFragShader
    }
    ShaderEffectSource {
        id: kawaseUp1Src
        sourceItem: kawaseUp1
        hideSource: true
        live: !root.compositorGlassActive && root.blurActive
        smooth: true
        textureSize: Qt.size(root.halfTexWidth, root.halfTexHeight)
        wrapMode: ShaderEffectSource.ClampToEdge
        visible: false
    }

    ShaderEffect {
        id: glassShader
        x: -root.shadowPad
        y: -root.shadowPad
        width: root.paddedWidth
        height: root.paddedHeight
        blending: true
        visible: !root.compositorGlassActive

        property variant wallpaperTex: root.blurActive
                                       ? kawaseUp1Src
                                       : (root.uvPanActive ? kawaseDown2Src : wallpaperSource)
        // Always use full opaque refracted glass (u_mode=0.0) when a live screen capture is loaded
        // so raw un-blurred text behind the widget never bleeds through crisply.
        property real u_mode: (root.hasHost && WidgetHost.hasLiveBackdrop === true)
                              ? 0.0
                              : (root.dynamicGlassMode ? 1.0 : 0.0)
        property real u_cornerRadius: root.cornerRadius
        // Peak liquid metaball bridge smoothness occurs mid-mitosis and eases cleanly at rest
        property real u_mitosisK: root.effectiveMitosisK
        property vector2d u_resolution: Qt.vector2d(Math.max(1.0, width), Math.max(1.0, height))
        property vector2d u_refraction: root.refraction
        property vector4d u_rect1: root.shaderRect(root.effectivePrimaryRect)
        property vector4d u_rect2: root.shaderRect(root.effectiveRect2)
        property vector4d u_rect3: root.shaderRect(root.effectiveRect3)
        property color u_tintColor: root.glassTint
        property real u_bgBlur: root.bgBlur
        property real u_edgeBlur: root.edgeBlur
        property real u_saturation: root.saturation
        property real u_contrast: root.contrast
        property real u_gain: root.gain
        property real u_lightPower: root.lightPower
        property vector2d u_blurTexel: Qt.vector2d(1.0 / root.blurTexWidth, 1.0 / root.blurTexHeight)
        property real u_blurSigma: root.neuroIntensity
        property real u_shadowPad: root.shadowPad
        property real u_styleMode: root.styleMode
        property real u_grainStrength: root.grainStrength
        property color u_surfaceColor: root.surfaceColor
        property real u_neuroPanelTone: root.neuroPanelTone
        property real u_neuroShadowStrength: root.neuroShadowStrength

        vertexShader: (typeof AppPaths !== "undefined" && AppPaths)
                      ? ("file://" + AppPaths.shadersDir + "/glass_mitosis.vert.qsb")
                      : "../shaders/glass_mitosis.vert.qsb"
        fragmentShader: root.customPanelShaderUrl.length > 0
                        ? root.customPanelShaderUrl
                        : ((typeof AppPaths !== "undefined" && AppPaths)
                           ? ("file://" + AppPaths.shadersDir + "/glass_mitosis.frag.qsb")
                           : "../shaders/glass_mitosis.frag.qsb")
    }

    // Optional Tier A custom resource overlay texture (e.g. subtle grain/paper/pattern PNG/SVG)
    Image {
        id: customOverlayImg
        x: root.effectivePrimaryRect.x
        y: root.effectivePrimaryRect.y
        width: root.effectivePrimaryRect.width
        height: root.effectivePrimaryRect.height
        source: root.customOverlayImageUrl
        fillMode: Image.Tile
        opacity: root.customOverlayOpacity
        visible: root.customOverlayImageUrl.length > 0 && root.customOverlayOpacity > 0.005
        smooth: true
    }

    // Optional Tier B custom code theme PanelChrome.qml overlay
    Loader {
        id: customPanelChromeLoader
        anchors.fill: parent
        z: 5
        active: root.customPanelChromeUrl.length > 0
        source: active ? root.customPanelChromeUrl : ""
        asynchronous: true
        onLoaded: {
            if (item && item.hasOwnProperty("primaryRect")) item.primaryRect = Qt.binding(function() { return root.effectivePrimaryRect })
            if (item && item.hasOwnProperty("cornerRadius")) item.cornerRadius = Qt.binding(function() { return root.cornerRadius })
            if (item && item.hasOwnProperty("accentColor")) {
                item.accentColor = Qt.binding(function() {
                    if (root.hasHost && WidgetHost.adaptiveAccent !== undefined) return WidgetHost.adaptiveAccent
                    return (typeof ThemeTokens !== "undefined" && ThemeTokens) ? ThemeTokens.accentColor : "#e8c02e"
                })
            }
        }
    }

    Item {
        id: morphClip
        x: root.morphActive ? root.effectivePrimaryRect.x : 0
        y: root.morphActive ? root.effectivePrimaryRect.y : 0
        width: root.morphActive ? root.effectivePrimaryRect.width : root.width
        height: root.morphActive ? root.effectivePrimaryRect.height : root.height
        clip: root.morphActive

        Item {
            id: contentLayer
            x: -morphClip.x
            y: -morphClip.y
            width: root.width
            height: root.height
            opacity: root.morphActive ? root.morphContentOpacity : 1.0
            transform: Translate {
                x: root.morphActive ? root.morphContentOffsetX : 0.0
            }
        }
    }
}
