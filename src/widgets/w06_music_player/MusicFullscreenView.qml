// Widget 06 - Fullscreen Immersive Music Visualizer & Synced Lyrics Stage
// Morph-grows from the bottom-left W1 widget rectangle to full screen size (borderless overlay)
// and morph-shrinks cleanly back on exit. Pure ASCII, pure SVG icons, GPU-friendly particles.
import QtQuick
import QtQuick.Effects
import "../../core/ui"

Item {
    id: fsRoot
    width: 1920
    height: 1080
    focus: true

    signal morphClosed()

    // Morph geometry supplied by shell host from the live W1 music widget coordinates
    property real originX: 32
    property real originY: Math.max(0, height - 32 - 240)
    property real originW: 520
    property real originH: 240
    property real originCoverX: 48
    property real originCoverY: Math.max(0, height - 32 - 240 + 16)
    property real originCoverSize: 148

    property real morphProgress: 0.0
    property bool _closing: false
    readonly property real innerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                             ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                             : 1.0

    NumberAnimation {
        id: morphAnim
        target: fsRoot
        property: "morphProgress"
        onStopped: {
            if (fsRoot._closing && fsRoot.morphProgress <= 0.005) {
                fsRoot._closing = false
                fsRoot.morphClosed()
            }
        }
    }

    function beginMorphOpen(ox, oy, ow, oh, cx, cy, cs) {
        if (ow > 10 && oh > 10) {
            originX = ox
            originY = oy
            originW = ow
            originH = oh
        }
        if (cs > 10) {
            originCoverX = cx
            originCoverY = cy
            originCoverSize = cs
        }
        _closing = false
        morphAnim.stop()
        morphProgress = 0.0
        morphAnim.from = 0.0
        morphAnim.to = 1.0
        morphAnim.duration = 360
        morphAnim.easing.type = Easing.OutQuart
        morphAnim.start()
        forceActiveFocus()
    }

    function beginMorphClose() {
        if (_closing) return
        _closing = true
        morphAnim.stop()
        morphAnim.from = morphProgress
        morphAnim.to = 0.0
        morphAnim.duration = 260
        morphAnim.easing.type = Easing.InOutCubic
        morphAnim.start()
    }

    readonly property var svc: (typeof MusicService !== "undefined" && MusicService) ? MusicService : null
    readonly property color kdeAccentColor: (typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#E8C02E"
    readonly property bool useAlbumColors: svc ? Boolean(svc.useAlbumColors) : false
    readonly property var albumAccents: svc ? svc.albumAccents : []
    readonly property color targetAccentColor: (useAlbumColors && svc) ? svc.albumAccentColor : kdeAccentColor
    property color accentColor: targetAccentColor
    Behavior on accentColor { ColorAnimation { duration: 420; easing.type: Easing.OutCubic } }

    readonly property color accentIconTint: (0.299 * accentColor.r + 0.587 * accentColor.g + 0.114 * accentColor.b) > 0.55
                                            ? "#11131A"
                                            : "#FFFFFF"

    readonly property bool isPlaying: svc ? svc.isPlaying : false
    readonly property string trackTitle: svc ? svc.title : "Nothing Playing"
    readonly property string trackArtist: svc ? svc.artist : ""
    readonly property string artUrl: svc ? svc.artUrl : ""
    readonly property string highResArtUrl: svc ? (svc.highResArtUrl || svc.artUrl) : ""
    readonly property real volume: svc ? svc.volume : 1.0
    readonly property bool isDucked: svc ? svc.isDucked : false
    readonly property real progress: svc ? svc.progress : 0.0
    readonly property int durationMs: svc ? svc.durationMs : 0
    readonly property string elapsedText: svc ? svc.elapsedText : "00:00"
    readonly property string totalText: svc ? svc.totalText : "00:00"

    function formatMs(ms) {
        var totalSec = Math.max(0, Math.floor((ms || 0) / 1000))
        var mins = Math.floor(totalSec / 60)
        var secs = totalSec % 60
        return (mins < 10 ? "0" : "") + mins + ":" + (secs < 10 ? "0" : "") + secs
    }
    readonly property bool liked: svc ? svc.isLiked : false
    readonly property var cavaBars: svc ? svc.cavaBars : [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    readonly property var lyricsLines: svc ? svc.lyricsLines : []
    readonly property bool lyricsSynced: svc ? svc.lyricsSynced : false
    readonly property bool lyricsLoading: svc ? svc.lyricsLoading : false
    readonly property int activeLyricIndex: svc ? svc.activeLyricIndex : -1
    readonly property string plainLyrics: svc ? svc.plainLyrics : ""

    // Cleanly show lyrics ONLY when available; show nothing at all when unavailable
    readonly property bool hasSyncedLyrics: lyricsSynced && lyricsLines && lyricsLines.length > 0
    readonly property bool hasPlainLyrics: !hasSyncedLyrics && !lyricsLoading && plainLyrics && plainLyrics.trim().length > 0
    readonly property bool hasLyrics: hasSyncedLyrics || hasPlainLyrics

    readonly property real stageContentOpacity: Math.max(0.0, Math.min(1.0, (morphProgress - 0.32) / 0.68))

    // Target cover geometry in full-screen cinema layout
    readonly property real targetCoverSize: Math.max(220, Math.min(360, Math.min(fsRoot.width * 0.24, fsRoot.height * 0.38)))
    readonly property real targetCoverCenterX: hasLyrics ? (fsRoot.width * 0.29) : (fsRoot.width * 0.5)
    readonly property real targetCoverCenterY: fsRoot.height * 0.44
    readonly property real targetCoverX: targetCoverCenterX - targetCoverSize * 0.5
    readonly property real targetCoverY: targetCoverCenterY - targetCoverSize * 0.5

    // Live morphed cover geometry (glides directly from W1 album cover into cinema stage)
    readonly property real liveCoverSize: originCoverSize + (targetCoverSize - originCoverSize) * morphProgress
    readonly property real liveCoverX: originCoverX + (targetCoverX - originCoverX) * morphProgress
    readonly property real liveCoverY: originCoverY + (targetCoverY - originCoverY) * morphProgress
    readonly property real liveCoverCenterX: liveCoverX + liveCoverSize * 0.5
    readonly property real liveCoverCenterY: liveCoverY + liveCoverSize * 0.5

    // Smoothed audio-band energies [0..1] updated on each animation tick
    property real smoothBass: 0.0
    property real smoothMid: 0.0
    property real smoothTreble: 0.0
    property real beatPulse: 0.0

    function exitFullscreen() {
        if (fsRoot.svc) {
            fsRoot.svc.setFullscreen(false)
        }
    }

    Keys.onEscapePressed: function(event) {
        event.accepted = true
        fsRoot.exitFullscreen()
    }

    onVisibleChanged: {
        if (visible) {
            fsRoot.forceActiveFocus()
        }
    }

    // =========================================================================
    // Expanding / Shrinking Rounded Morph Shell (Origin W1 Rect <-> Screen)
    // =========================================================================
    Rectangle {
        id: morphShell
        x: fsRoot.originX * (1.0 - fsRoot.morphProgress)
        y: fsRoot.originY * (1.0 - fsRoot.morphProgress)
        width: fsRoot.originW + (fsRoot.width - fsRoot.originW) * fsRoot.morphProgress
        height: fsRoot.originH + (fsRoot.height - fsRoot.originH) * fsRoot.morphProgress
        radius: 25.0 * (1.0 - fsRoot.morphProgress)
        clip: true
        color: "#070912"
        border.width: fsRoot.morphProgress < 0.98 ? 1 : 0
        border.color: Qt.rgba(1, 1, 1, 0.16 * (1.0 - fsRoot.morphProgress))

        // Screen-space locked interior container so content never jumps while morphShell expands
        Item {
            id: screenStage
            x: -morphShell.x
            y: -morphShell.y
            width: fsRoot.width
            height: fsRoot.height

            Image {
                id: bgArtSource
                anchors.fill: parent
                source: fsRoot.highResArtUrl
                sourceSize: Qt.size(256, 256)
                fillMode: Image.PreserveAspectCrop
                smooth: true
                asynchronous: true
                cache: true
                visible: false
            }

            MultiEffect {
                anchors.fill: parent
                source: bgArtSource
                blurEnabled: true
                blur: 1.0
                blurMax: 64
                saturation: 0.35
                brightness: -0.35
                opacity: (fsRoot.highResArtUrl !== "" && bgArtSource.status === Image.Ready)
                         ? ((0.32 + 0.16 * fsRoot.smoothBass) * Math.max(0.25, fsRoot.morphProgress))
                         : 0.0
            }

            // Soft dark vignette so particles, cover art, and lyrics pop cleanly
            Rectangle {
                anchors.fill: parent
                gradient: Gradient {
                    GradientStop { position: 0.0; color: Qt.rgba(0.03, 0.04, 0.08, 0.58) }
                    GradientStop { position: 0.5; color: Qt.rgba(0.03, 0.04, 0.09, 0.42) }
                    GradientStop { position: 1.0; color: Qt.rgba(0.02, 0.03, 0.06, 0.78) }
                }
            }

            // =================================================================
            // Audio-Reactive Particle Show Canvas (Orbs, Beat Rings, Sparks, Halo)
            // =================================================================
            Canvas {
                id: particleCanvas
                anchors.fill: parent
                opacity: Math.max(0.0, Math.min(1.0, (fsRoot.morphProgress - 0.12) / 0.88))
                renderTarget: Canvas.FramebufferObject
                renderStrategy: Canvas.Cooperative

                property var orbs: []
                property var sparks: []
                property var rings: []
                property real phase: 0.0
                property real prevBass: 0.0
                property real lastBeatMs: 0
                property bool initialized: false

                function paletteColor(idx) {
                    if (fsRoot.useAlbumColors && fsRoot.albumAccents && fsRoot.albumAccents.length > 0) {
                        var entry = fsRoot.albumAccents[idx % fsRoot.albumAccents.length]
                        return Qt.color(entry.color || fsRoot.accentColor)
                    }
                    var base = fsRoot.accentColor
                    if (idx % 3 === 1) {
                        return Qt.rgba(Math.min(1, base.r + 0.22), Math.min(1, base.g + 0.18), Math.min(1, base.b + 0.28), 1.0)
                    }
                    if (idx % 3 === 2) {
                        return Qt.rgba(Math.max(0.15, base.r * 0.75), Math.min(1, base.g * 0.9 + 0.15), Math.min(1, base.b + 0.35), 1.0)
                    }
                    return base
                }

                function coverCenter() {
                    return { x: fsRoot.liveCoverCenterX, y: fsRoot.liveCoverCenterY }
                }

                function initParticles() {
                    if (width <= 10 || height <= 10) return
                    var list = []
                    for (var i = 0; i < 62; i++) {
                        list.push({
                            x: Math.random() * width,
                            y: Math.random() * height,
                            vx: (Math.random() - 0.5) * 0.55,
                            vy: -0.25 - Math.random() * 0.65,
                            r: 2.0 + Math.random() * 6.5,
                            alpha: 0.16 + Math.random() * 0.42,
                            seed: Math.random() * Math.PI * 2,
                            band: i % 16,
                            colorIdx: i % 4
                        })
                    }
                    orbs = list
                    sparks = []
                    rings = []
                    initialized = true
                }

                function spawnBeatBurst(strength) {
                    var c = coverCenter()
                    var baseRadius = fsRoot.liveCoverSize * 0.62
                    rings.push({
                        x: c.x,
                        y: c.y,
                        r: baseRadius * 0.85,
                        vr: 3.4 + strength * 5.2,
                        alpha: 0.36 + strength * 0.32,
                        lineWidth: 2.0 + strength * 3.0,
                        colorIdx: Math.floor(Math.random() * 4)
                    })
                    if (rings.length > 10) {
                        rings.shift()
                    }

                    var burstCount = Math.min(14, Math.floor(6 + strength * 10))
                    for (var i = 0; i < burstCount; i++) {
                        var ang = Math.random() * Math.PI * 2
                        var spd = 2.0 + Math.random() * (3.2 + strength * 4.5)
                        sparks.push({
                            x: c.x + Math.cos(ang) * baseRadius * 0.72,
                            y: c.y + Math.sin(ang) * baseRadius * 0.72,
                            vx: Math.cos(ang) * spd,
                            vy: Math.sin(ang) * spd,
                            life: 1.0,
                            decay: 0.014 + Math.random() * 0.016,
                            r: 1.8 + Math.random() * 3.4,
                            colorIdx: i % 4
                        })
                    }
                    if (sparks.length > 140) {
                        sparks.splice(0, sparks.length - 140)
                    }
                }

                function stepSimulation() {
                    if (!initialized) {
                        initParticles()
                    }
                    if (!initialized || width <= 10 || height <= 10) return

                    var bars = fsRoot.cavaBars || []
                    var bSum = 0.0
                    var mSum = 0.0
                    var tSum = 0.0
                    for (var i = 0; i < 16; i++) {
                        var v = (i < bars.length ? Number(bars[i]) : 0.0) / 100.0
                        if (i < 4) bSum += v
                        else if (i < 10) mSum += v
                        else tSum += v
                    }
                    var rawBass = fsRoot.isPlaying ? (bSum / 4.0) : 0.0
                    var rawMid = fsRoot.isPlaying ? (mSum / 6.0) : 0.0
                    var rawTreble = fsRoot.isPlaying ? (tSum / 6.0) : 0.0

                    fsRoot.smoothBass = fsRoot.smoothBass * 0.76 + rawBass * 0.24
                    fsRoot.smoothMid = fsRoot.smoothMid * 0.80 + rawMid * 0.20
                    fsRoot.smoothTreble = fsRoot.smoothTreble * 0.80 + rawTreble * 0.20

                    var nowMs = Date.now()
                    var bassJump = rawBass - prevBass
                    if (fsRoot.isPlaying && ((bassJump > 0.16 && rawBass > 0.34) || (rawBass > 0.72 && (nowMs - lastBeatMs) > 360)) && (nowMs - lastBeatMs) > 210) {
                        lastBeatMs = nowMs
                        fsRoot.beatPulse = Math.min(1.0, 0.55 + rawBass * 0.55)
                        spawnBeatBurst(fsRoot.beatPulse)
                    } else {
                        fsRoot.beatPulse = Math.max(0.0, fsRoot.beatPulse * 0.90)
                    }
                    prevBass = rawBass
                    phase += 0.025 + fsRoot.smoothMid * 0.045

                    var speedBoost = 1.0 + fsRoot.smoothBass * 2.4 + fsRoot.smoothTreble * 1.4
                    for (var k = 0; k < orbs.length; k++) {
                        var p = orbs[k]
                        p.x += (p.vx + Math.sin(phase + p.seed) * 0.45) * speedBoost
                        p.y += p.vy * speedBoost
                        if (p.y < -24) {
                            p.y = height + 20
                            p.x = Math.random() * width
                        }
                        if (p.x < -24) p.x = width + 20
                        if (p.x > width + 24) p.x = -20
                    }

                    for (var rIdx = rings.length - 1; rIdx >= 0; rIdx--) {
                        var rg = rings[rIdx]
                        rg.r += rg.vr
                        rg.vr *= 0.988
                        rg.alpha *= 0.955
                        if (rg.alpha < 0.015) {
                            rings.splice(rIdx, 1)
                        }
                    }

                    for (var sIdx = sparks.length - 1; sIdx >= 0; sIdx--) {
                        var sp = sparks[sIdx]
                        sp.x += sp.vx
                        sp.y += sp.vy
                        sp.vx *= 0.975
                        sp.vy *= 0.975
                        sp.life -= sp.decay
                        if (sp.life <= 0.01) {
                            sparks.splice(sIdx, 1)
                        }
                    }

                    requestPaint()
                }

                onWidthChanged: initParticles()
                onHeightChanged: initParticles()

                onPaint: {
                    var ctx = getContext("2d")
                    ctx.reset()
                    if (width <= 10 || height <= 10) return

                    var c = coverCenter()
                    var bars = fsRoot.cavaBars || []

                    var glowRadius = Math.min(width, height) * (0.34 + 0.14 * fsRoot.smoothBass + 0.06 * fsRoot.beatPulse)
                    var c0 = paletteColor(0)
                    var c1 = paletteColor(1)
                    var bgGrad = ctx.createRadialGradient(c.x, c.y, 12, c.x, c.y, glowRadius)
                    bgGrad.addColorStop(0.0, Qt.rgba(c0.r, c0.g, c0.b, 0.28 + 0.22 * fsRoot.smoothBass).toString())
                    bgGrad.addColorStop(0.5, Qt.rgba(c1.r, c1.g, c1.b, 0.12 + 0.10 * fsRoot.smoothMid).toString())
                    bgGrad.addColorStop(1.0, "rgba(0, 0, 0, 0)")
                    ctx.fillStyle = bgGrad
                    ctx.fillRect(0, 0, width, height)

                    var baseHaloR = fsRoot.liveCoverSize * 0.56
                    ctx.save()
                    ctx.lineCap = "round"
                    var rayCount = 48
                    for (var ri = 0; ri < rayCount; ri++) {
                        var bandIdx = ri % 16
                        var lvl = (bandIdx < bars.length ? Number(bars[bandIdx]) : 0.0) / 100.0
                        if (!fsRoot.isPlaying) lvl = 0.05 + 0.04 * Math.sin(phase + ri * 0.4)
                        var angle = (ri / rayCount) * Math.PI * 2 + phase * 0.12
                        var innerR = baseHaloR * (0.98 + 0.04 * fsRoot.smoothBass)
                        var rayLen = (8 + lvl * (52 + 28 * fsRoot.smoothBass)) * fsRoot.morphProgress
                        var col = paletteColor(bandIdx % 4)
                        ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, 0.20 + 0.55 * lvl).toString()
                        ctx.lineWidth = 2.6
                        ctx.beginPath()
                        ctx.moveTo(c.x + Math.cos(angle) * innerR, c.y + Math.sin(angle) * innerR)
                        ctx.lineTo(c.x + Math.cos(angle) * (innerR + rayLen), c.y + Math.sin(angle) * (innerR + rayLen))
                        ctx.stroke()
                    }
                    ctx.restore()

                    for (var rIdx = 0; rIdx < rings.length; rIdx++) {
                        var rg = rings[rIdx]
                        var rc = paletteColor(rg.colorIdx)
                        ctx.strokeStyle = Qt.rgba(rc.r, rc.g, rc.b, rg.alpha).toString()
                        ctx.lineWidth = rg.lineWidth
                        ctx.beginPath()
                        ctx.arc(rg.x, rg.y, rg.r, 0, Math.PI * 2)
                        ctx.stroke()
                    }

                    for (var oi = 0; oi < orbs.length; oi++) {
                        var p = orbs[oi]
                        var pLvl = (p.band < bars.length ? Number(bars[p.band]) : 0.0) / 100.0
                        if (!fsRoot.isPlaying) pLvl = 0.12
                        var rad = p.r * (0.85 + pLvl * 1.35 + fsRoot.beatPulse * 0.35)
                        var oc = paletteColor(p.colorIdx)
                        var alpha = Math.min(0.88, p.alpha * (0.65 + pLvl * 1.15))

                        var og = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, rad * 2.4)
                        og.addColorStop(0.0, Qt.rgba(oc.r, oc.g, oc.b, alpha).toString())
                        og.addColorStop(0.45, Qt.rgba(oc.r, oc.g, oc.b, alpha * 0.35).toString())
                        og.addColorStop(1.0, "rgba(0, 0, 0, 0)")
                        ctx.fillStyle = og
                        ctx.beginPath()
                        ctx.arc(p.x, p.y, rad * 2.4, 0, Math.PI * 2)
                        ctx.fill()
                    }

                    for (var si = 0; si < sparks.length; si++) {
                        var sp = sparks[si]
                        var sc = paletteColor(sp.colorIdx)
                        ctx.fillStyle = Qt.rgba(
                            Math.min(1, sc.r + 0.25),
                            Math.min(1, sc.g + 0.25),
                            Math.min(1, sc.b + 0.25),
                            Math.max(0, sp.life * 0.92)
                        ).toString()
                        ctx.beginPath()
                        ctx.arc(sp.x, sp.y, sp.r * (0.5 + 0.6 * sp.life), 0, Math.PI * 2)
                        ctx.fill()
                    }
                }
            }

            Timer {
                id: particleTimer
                interval: 22  // ~45 FPS smooth particle animation, 0 CPU when hidden
                repeat: true
                running: fsRoot.visible
                onTriggered: particleCanvas.stepSimulation()
            }

            // =================================================================
            // Morphing Rounded Album Cover (Click anywhere on cover -> morph-shrink!)
            // =================================================================
            Rectangle {
                id: fsCoverCard
                x: fsRoot.liveCoverX
                y: fsRoot.liveCoverY
                width: fsRoot.liveCoverSize
                height: fsRoot.liveCoverSize
                radius: Math.min((18 + 8 * fsRoot.morphProgress) * fsRoot.innerRadiusScale, fsRoot.liveCoverSize * 0.5)
                color: Qt.rgba(0.06, 0.08, 0.14, 0.82)
                border.width: fsCoverMouse.containsMouse ? 2 : 1.5
                border.color: fsCoverMouse.containsMouse
                              ? fsRoot.accentColor
                              : Qt.rgba(fsRoot.accentColor.r, fsRoot.accentColor.g, fsRoot.accentColor.b, 0.45)
                scale: (fsCoverMouse.containsMouse ? 0.985 : 1.0) + fsRoot.smoothBass * 0.042 * fsRoot.morphProgress

                Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutQuad } }
                Behavior on border.color { ColorAnimation { duration: 160 } }

                Rectangle {
                    id: fsCoverMask
                    anchors.fill: parent
                    radius: parent.radius
                    visible: false
                    layer.enabled: true
                }

                Image {
                    id: fsCoverImg
                    anchors.fill: parent
                    source: fsRoot.highResArtUrl
                    sourceSize: Qt.size(Math.round(Math.max(768, fsRoot.targetCoverSize * 2)), Math.round(Math.max(768, fsRoot.targetCoverSize * 2)))
                    fillMode: Image.PreserveAspectCrop
                    smooth: true
                    mipmap: true
                    visible: false
                    asynchronous: true
                    cache: true
                }

                MultiEffect {
                    anchors.fill: parent
                    source: fsCoverImg
                    maskEnabled: true
                    maskSource: fsCoverMask
                    visible: fsRoot.highResArtUrl !== "" && fsCoverImg.status === Image.Ready
                }

                SvgIcon {
                    anchors.centerIn: parent
                    name: "headphones"
                    size: Math.round(fsCoverCard.width * 0.24)
                    tint: Qt.rgba(1, 1, 1, 0.42)
                    visible: fsRoot.highResArtUrl === "" || fsCoverImg.status !== Image.Ready
                }

                GlassSurface {
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 14
                    height: 26
                    width: exitHintLabel.implicitWidth + 22
                    radius: 13
                    variant: "pill"
                    opacity: (fsCoverMouse.containsMouse && fsRoot.morphProgress > 0.85) ? 1.0 : 0.0
                    Behavior on opacity { NumberAnimation { duration: 160 } }

                    Text {
                        id: exitHintLabel
                        anchors.centerIn: parent
                        text: "Click cover or press Esc to reduce"
                        color: "#F8FAFC"
                        font.pixelSize: 11
                        font.bold: true
                    }
                }

                MouseArea {
                    id: fsCoverMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: fsRoot.exitFullscreen()
                }
            }

            // Track Title, Artist, Progress & Transport below Cover
            Column {
                id: fsMetaControls
                x: fsRoot.targetCoverCenterX - width * 0.5
                y: fsRoot.targetCoverY + fsRoot.targetCoverSize + 26 + 18 * (1.0 - fsRoot.morphProgress)
                width: Math.min(520, fsRoot.width * 0.42)
                spacing: 6
                opacity: fsRoot.stageContentOpacity
                visible: opacity > 0.01

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    text: fsRoot.trackTitle
                    color: "#FFFFFF"
                    font.pixelSize: 28
                    font.bold: true
                    elide: Text.ElideRight
                }

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    text: fsRoot.trackArtist
                    color: Qt.rgba(1, 1, 1, 0.72)
                    font.pixelSize: 16
                    elide: Text.ElideRight
                }

                Item {
                    width: Math.min(parent.width, 380)
                    height: 24
                    anchors.horizontalCenter: parent.horizontalCenter

                    Text {
                        id: fsElapsed
                        anchors.left: parent.left
                        anchors.verticalCenter: parent.verticalCenter
                        text: fsSeekTrackArea.isSeeking
                              ? fsRoot.formatMs(fsSeekTrackArea.dragRatio * fsRoot.durationMs)
                              : fsRoot.elapsedText
                        color: fsSeekTrackArea.isSeeking ? fsRoot.accentColor : Qt.rgba(1, 1, 1, 0.68)
                        font.pixelSize: 11
                        font.family: "monospace"
                        font.weight: fsSeekTrackArea.isSeeking ? Font.Bold : Font.Normal
                    }

                    Item {
                        id: fsSeekTrackArea
                        property bool isSeeking: false
                        property real dragRatio: 0.0
                        readonly property real displayRatio: isSeeking ? dragRatio : fsRoot.progress
                        readonly property bool activeVisual: isSeeking || fsSeekMouse.containsMouse

                        anchors.left: fsElapsed.right
                        anchors.leftMargin: 10
                        anchors.right: fsTotal.left
                        anchors.rightMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        height: 20

                        GlassSurface {
                            id: fsSeekRail
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width
                            height: fsSeekTrackArea.activeVisual ? 7 : 5
                            radius: height * 0.5
                            variant: "input"
                            recessed: true
                            Behavior on height { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                            Rectangle {
                                x: (fsSeekRail.neuroAmount > 0.05) ? 1.5 : 0
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(0, Math.min(parent.width - x * 2, (parent.width - x * 2) * fsSeekTrackArea.displayRatio))
                                height: Math.max(3, parent.height - ((fsSeekRail.neuroAmount > 0.05) ? 2.5 : 0))
                                radius: height * 0.5
                                color: fsRoot.accentColor
                            }
                        }

                        // Draggable seek handle thumb (visible on hover and while dragging)
                        GlassSurface {
                            id: fsSeekKnob
                            width: fsSeekTrackArea.isSeeking ? 15 : (fsSeekMouse.containsMouse ? 12 : 0)
                            height: width
                            radius: width * 0.5
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.max(0, Math.min(parent.width - width, parent.width * fsSeekTrackArea.displayRatio - width * 0.5))
                            variant: "button"
                            hovered: fsSeekMouse.containsMouse
                            pressed: fsSeekTrackArea.isSeeking
                            visible: width > 0.5
                            Behavior on width { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                            Rectangle {
                                anchors.centerIn: parent
                                width: (fsSeekKnob.neuroAmount > 0.05) ? 5 : Math.max(4, parent.width - 4)
                                height: width
                                radius: width * 0.5
                                color: (fsSeekKnob.neuroAmount > 0.05) ? fsRoot.accentColor : "#FFFFFF"
                            }
                        }

                        MouseArea {
                            id: fsSeekMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            onPressed: function(mouse) {
                                if (width <= 0) return
                                fsSeekTrackArea.isSeeking = true
                                fsSeekTrackArea.dragRatio = Math.max(0.0, Math.min(1.0, mouse.x / width))
                            }
                            onPositionChanged: function(mouse) {
                                if (pressed && fsSeekTrackArea.isSeeking && width > 0) {
                                    fsSeekTrackArea.dragRatio = Math.max(0.0, Math.min(1.0, mouse.x / width))
                                }
                            }
                            onReleased: function(mouse) {
                                if (!fsSeekTrackArea.isSeeking) return
                                var ratio = width > 0
                                    ? Math.max(0.0, Math.min(1.0, mouse.x / width))
                                    : fsSeekTrackArea.dragRatio
                                fsSeekTrackArea.dragRatio = ratio
                                fsSeekTrackArea.isSeeking = false
                                if (fsRoot.svc) {
                                    fsRoot.svc.seekToProgress(ratio)
                                }
                            }
                            onCanceled: {
                                fsSeekTrackArea.isSeeking = false
                            }
                        }
                    }

                    Text {
                        id: fsTotal
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        text: fsRoot.totalText
                        color: Qt.rgba(1, 1, 1, 0.56)
                        font.pixelSize: 11
                        font.family: "monospace"
                    }
                }

                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 14

                    GlassSurface {
                        width: 38; height: 38; radius: 19
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: fsPrevMouse.containsMouse
                        pressed: fsPrevMouse.pressed
                        SvgIcon { anchors.centerIn: parent; name: "skip_prev"; size: 17; tint: "#FFFFFF" }
                        MouseArea { id: fsPrevMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (fsRoot.svc) fsRoot.svc.prevTrack() }
                        GlassTooltip { text: "Previous track"; hovered: fsPrevMouse.containsMouse && !fsPrevMouse.pressed }
                    }

                    GlassSurface {
                        width: 48; height: 48; radius: 24
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: true
                        tintColor: fsRoot.accentColor
                        hovered: fsPlayMouse.containsMouse
                        pressed: fsPlayMouse.pressed
                        SvgIcon { anchors.centerIn: parent; name: fsRoot.isPlaying ? "pause" : "play"; size: 22; tint: "#FFFFFF" }
                        MouseArea { id: fsPlayMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (fsRoot.svc) fsRoot.svc.playPause() }
                        GlassTooltip { text: fsRoot.isPlaying ? "Pause" : "Play"; hovered: fsPlayMouse.containsMouse && !fsPlayMouse.pressed }
                    }

                    GlassSurface {
                        width: 38; height: 38; radius: 19
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: fsNextMouse.containsMouse
                        pressed: fsNextMouse.pressed
                        SvgIcon { anchors.centerIn: parent; name: "skip_next"; size: 17; tint: "#FFFFFF" }
                        MouseArea { id: fsNextMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (fsRoot.svc) fsRoot.svc.nextTrack() }
                        GlassTooltip { text: "Next track"; hovered: fsNextMouse.containsMouse && !fsNextMouse.pressed }
                    }

                    GlassSurface {
                        width: 38; height: 38; radius: 19
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: fsRoot.liked
                        tintColor: fsRoot.liked ? "#FB7185" : Qt.rgba(0, 0, 0, 0)
                        hovered: fsLikeMouse.containsMouse
                        pressed: fsLikeMouse.pressed
                        SvgIcon { anchors.centerIn: parent; name: "heart"; size: 17; tint: fsRoot.liked ? "#FB7185" : "#FFFFFF" }
                        MouseArea { id: fsLikeMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (fsRoot.svc) fsRoot.svc.toggleLike() }
                        GlassTooltip { text: fsRoot.liked ? "Remove Like" : "Like track"; hovered: fsLikeMouse.containsMouse && !fsLikeMouse.pressed }
                    }
                }
            }

            // =================================================================
            // Right Column: Clean Frameless Lyrics Stage (Rendered ONLY if Lyrics Exist)
            // =================================================================
            Item {
                id: fsLyricsStage
                visible: fsRoot.hasLyrics && fsRoot.stageContentOpacity > 0.01
                opacity: fsRoot.stageContentOpacity
                x: fsRoot.width * 0.51 + 24 * (1.0 - fsRoot.morphProgress)
                y: fsRoot.height * 0.14
                width: fsRoot.width * 0.42
                height: fsRoot.height * 0.72

                ListView {
                    id: fsSyncedLyricsList
                    anchors.fill: parent
                    clip: true
                    spacing: 20
                    visible: fsRoot.hasSyncedLyrics
                    model: fsRoot.lyricsLines
                    currentIndex: fsRoot.activeLyricIndex
                    highlightMoveDuration: 360
                    preferredHighlightBegin: height * 0.36
                    preferredHighlightEnd: height * 0.54
                    highlightRangeMode: ListView.ApplyRange

                    onCurrentIndexChanged: {
                        if (currentIndex >= 0 && currentIndex < count) {
                            positionViewAtIndex(currentIndex, ListView.Center)
                        }
                    }

                    delegate: Item {
                        required property int index
                        required property var modelData
                        readonly property bool isCurrent: index === fsRoot.activeLyricIndex
                        readonly property int dist: Math.abs(index - fsRoot.activeLyricIndex)

                        width: fsSyncedLyricsList.width
                        height: fsLyricLine.implicitHeight + 8

                        Text {
                            id: fsLyricLine
                            width: parent.width - 12
                            text: modelData.text
                            wrapMode: Text.WordWrap
                            color: isCurrent
                                   ? "#FFFFFF"
                                   : (dist === 1 ? Qt.rgba(1, 1, 1, 0.56) : Qt.rgba(1, 1, 1, 0.28))
                            font.pixelSize: isCurrent ? 30 : 21
                            font.bold: isCurrent
                            Behavior on font.pixelSize { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                            Behavior on color { ColorAnimation { duration: 220 } }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (fsRoot.svc && modelData.timestampMs !== undefined) {
                                    fsRoot.svc.seekMs(modelData.timestampMs)
                                }
                            }
                        }
                    }
                }

                Flickable {
                    anchors.fill: parent
                    clip: true
                    visible: fsRoot.hasPlainLyrics
                    contentHeight: fsPlainLyricsText.implicitHeight + 40

                    Text {
                        id: fsPlainLyricsText
                        width: parent.width - 12
                        text: fsRoot.plainLyrics
                        wrapMode: Text.WordWrap
                        color: Qt.rgba(1, 1, 1, 0.82)
                        font.pixelSize: 21
                        lineHeight: 1.45
                    }
                }
            }

            // Discreet top-right Escape / Exit pill
            GlassSurface {
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.margins: 28
                height: 32
                width: escRow.implicitWidth + 20
                radius: 16
                variant: "pill"
                hovered: escBtnMouse.containsMouse
                pressed: escBtnMouse.pressed
                opacity: (escBtnMouse.containsMouse ? 1.0 : 0.72) * fsRoot.stageContentOpacity
                visible: opacity > 0.01

                Row {
                    id: escRow
                    anchors.centerIn: parent
                    spacing: 6

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "ESC"
                        color: "#E2E8F0"
                        font.pixelSize: 10
                        font.bold: true
                    }

                    SvgIcon {
                        anchors.verticalCenter: parent.verticalCenter
                        name: "close"
                        size: 13
                        tint: "#FFFFFF"
                    }
                }

                MouseArea {
                    id: escBtnMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: fsRoot.exitFullscreen()
                }
            }

            // Bottom-right Volume Slider Glass Pill (drag, click, scroll wheel, click icon to mute)
            GlassSurface {
                id: fsVolumePill
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.margins: 28
                height: 38
                width: fsVolRow.implicitWidth + 26
                radius: 19
                variant: "pill"
                active: fsVolTrack.isDragging
                hovered: fsVolMouse.containsMouse || fsVolTrack.isDragging || fsVolIconMouse.containsMouse
                opacity: ((fsVolMouse.containsMouse || fsVolTrack.isDragging || fsVolIconMouse.containsMouse) ? 1.0 : 0.84) * fsRoot.stageContentOpacity
                visible: opacity > 0.01

                property real preMuteVolume: 0.65

                Row {
                    id: fsVolRow
                    anchors.centerIn: parent
                    spacing: 10

                    Item {
                        width: 20
                        height: 20
                        anchors.verticalCenter: parent.verticalCenter

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "volume"
                            size: 16
                            tint: fsVolTrack.visualPos <= 0.005
                                  ? Qt.rgba(1, 1, 1, 0.35)
                                  : (fsRoot.isDucked ? "#F59E0B" : "#FFFFFF")
                        }

                        MouseArea {
                            id: fsVolIconMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (!fsRoot.svc) return
                                if (fsVolTrack.visualPos > 0.005) {
                                    fsVolumePill.preMuteVolume = Math.max(0.15, fsVolTrack.visualPos)
                                    fsRoot.svc.setVolume(0.0)
                                } else {
                                    fsRoot.svc.setVolume(Math.round(fsVolumePill.preMuteVolume * 100) / 100.0)
                                }
                            }
                        }
                    }

                    Item {
                        id: fsVolTrack
                        width: 124
                        height: 24
                        anchors.verticalCenter: parent.verticalCenter

                        property bool isDragging: false
                        property real dragPos: Math.max(0.0, Math.min(1.0, fsRoot.volume))
                        property real lastSentMs: 0
                        readonly property real visualPos: isDragging
                                                          ? dragPos
                                                          : Math.max(0.0, Math.min(1.0, fsRoot.volume))

                        GlassSurface {
                            id: fsVolRail
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width
                            height: (fsVolRail.neuroAmount > 0.05) ? 6 : 4
                            radius: height * 0.5
                            variant: "input"
                            recessed: true

                            Rectangle {
                                x: (fsVolRail.neuroAmount > 0.05) ? 1.5 : 0
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(0, Math.min(parent.width - x * 2, (parent.width - x * 2) * fsVolTrack.visualPos))
                                height: Math.max(3, parent.height - ((fsVolRail.neuroAmount > 0.05) ? 2.5 : 0))
                                radius: height * 0.5
                                color: fsRoot.isDucked ? "#F59E0B" : fsRoot.accentColor
                            }
                        }

                        GlassSurface {
                            id: fsVolKnob
                            width: fsVolMouse.pressed ? 15 : (fsVolMouse.containsMouse ? 13 : 10)
                            height: width
                            radius: width / 2
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.max(0, Math.min(parent.width - width, parent.width * fsVolTrack.visualPos - width / 2))
                            variant: "button"
                            hovered: fsVolMouse.containsMouse
                            pressed: fsVolMouse.pressed
                            Behavior on width { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                            Rectangle {
                                anchors.centerIn: parent
                                width: (fsVolKnob.neuroAmount > 0.05) ? 4 : Math.max(4, parent.width - 3)
                                height: width
                                radius: width / 2
                                color: fsRoot.isDucked ? "#F59E0B" : ((fsVolKnob.neuroAmount > 0.05) ? fsRoot.accentColor : "#FFFFFF")
                            }
                        }

                        MouseArea {
                            id: fsVolMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor

                            function applyAt(mx, forceSend) {
                                if (!fsRoot.svc || width <= 0) return
                                var pos = Math.max(0.0, Math.min(1.0, mx / width))
                                fsVolTrack.dragPos = pos
                                var now = Date.now()
                                if (forceSend || (now - fsVolTrack.lastSentMs) >= 32) {
                                    fsVolTrack.lastSentMs = now
                                    fsRoot.svc.setVolume(Math.round(pos * 100) / 100.0)
                                }
                            }

                            onPressed: function(mouse) {
                                fsVolTrack.isDragging = true
                                applyAt(mouse.x, true)
                            }
                            onPositionChanged: function(mouse) {
                                if (pressed) applyAt(mouse.x, false)
                            }
                            onReleased: function(mouse) {
                                applyAt(mouse.x, true)
                                fsVolTrack.isDragging = false
                            }
                            onCanceled: {
                                fsVolTrack.isDragging = false
                            }
                            onWheel: function(wheel) {
                                if (!fsRoot.svc) return
                                var delta = wheel.angleDelta.y > 0 ? 0.05 : -0.05
                                var nextVol = Math.max(0.0, Math.min(1.0, fsVolTrack.visualPos + delta))
                                fsRoot.svc.setVolume(Math.round(nextVol * 100) / 100.0)
                                wheel.accepted = true
                            }
                        }
                    }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 34
                        horizontalAlignment: Text.AlignRight
                        text: Math.round(fsVolTrack.visualPos * 100) + "%"
                        color: Qt.rgba(1, 1, 1, 0.78)
                        font.pixelSize: 11
                        font.family: "monospace"
                        font.bold: true
                    }
                }
            }
        }
    }
}
