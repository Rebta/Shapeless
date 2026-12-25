// Widget 06 - Music Player (W1 520x240, W1c 368x112, Right Mitosis W2 340x240)
// Pure Vector SVG icons only - zero special Unicode icon glyphs.
import QtQuick
import QtQuick.Effects
import QtQuick.Window
import "../../core/ui"

Item {
    id: root

    width: 876
    height: 240
    implicitWidth: 876
    implicitHeight: 240

    readonly property var svc: (typeof MusicService !== "undefined" && MusicService) ? MusicService : null
    readonly property color kdeAccentColor: (typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#E8C02E"
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#FFFFFF"
    readonly property color textSecondary: isLightMode ? "#141C2B" : Qt.rgba(1, 1, 1, 0.78)
    readonly property color textMuted: isLightMode ? "#263245" : Qt.rgba(1, 1, 1, 0.58)
    readonly property real innerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                             ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                             : 1.0
    readonly property bool useAlbumColors: svc ? Boolean(svc.useAlbumColors) : false
    readonly property real mediaTintIntensity: svc ? Math.max(0.0, Math.min(1.0, Number(svc.mediaTintIntensity))) : 0.42
    readonly property string albumAccentMode: svc ? String(svc.albumAccentMode) : "mono"
    readonly property var albumAccents: svc ? svc.albumAccents : []
    readonly property color rawTargetAccentColor: (useAlbumColors && svc) ? svc.albumAccentColor : kdeAccentColor
    readonly property color targetAccentColor: (isLightMode && typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptColorForLightMode)
                                               ? WidgetHost.adaptColorForLightMode(rawTargetAccentColor)
                                               : rawTargetAccentColor
    // Scaled smoothly by Settings -> Appearance -> Glassy -> Media Tint Intensity (0%..100%)
    readonly property color targetGlassTint: (useAlbumColors && svc && mediaTintIntensity > 0.005)
                                             ? Qt.rgba(
                                                   svc.albumBgTint.r,
                                                   svc.albumBgTint.g,
                                                   svc.albumBgTint.b,
                                                   Math.min(
                                                       0.76,
                                                       svc.albumBgTint.a * mediaTintIntensity * (albumAccentMode === "mono" ? 1.35 : 0.95)
                                                   )
                                               )
                                             : (isLightMode ? Qt.rgba(0.96, 0.98, 1.0, 0.08) : Qt.rgba(0.08, 0.09, 0.14, 0.22))

    property color accentColor: targetAccentColor
    property color panelGlassTint: targetGlassTint
    readonly property color accentIconTint: (0.299 * accentColor.r + 0.587 * accentColor.g + 0.114 * accentColor.b) > 0.55
                                            ? "#11131A"
                                            : "#FFFFFF"

    Behavior on accentColor {
        ColorAnimation { duration: 380; easing.type: Easing.OutCubic }
    }
    Behavior on panelGlassTint {
        ColorAnimation { duration: 420; easing.type: Easing.OutCubic }
    }

    function cavaBarColor(barIndex) {
        if (!root.isPlaying) {
            return Qt.rgba(1, 1, 1, 0.25)
        }
        if (root.useAlbumColors && root.albumAccents && root.albumAccents.length >= 2) {
            var count = root.albumAccents.length
            var t = barIndex / 15.0
            var scaled = t * (count - 1)
            var i0 = Math.floor(scaled)
            var i1 = Math.min(count - 1, i0 + 1)
            var frac = scaled - i0
            var c0 = Qt.color(root.albumAccents[i0].color)
            var c1 = Qt.color(root.albumAccents[i1].color)
            return Qt.rgba(
                c0.r + (c1.r - c0.r) * frac,
                c0.g + (c1.g - c0.g) * frac,
                c0.b + (c1.b - c0.b) * frac,
                1.0
            )
        }
        return root.accentColor
    }

    // Reusable rounded-clipped album color backdrop:
    // - 1 accent  ("mono"):   subtle mono glow
    // - 2 accents ("linear"): vertical linear gradient (top -> bottom matching album)
    // - 3+ accents ("mesh"):  multi-point radial gradient anchored at each accent's (x, y) album position
    component AlbumGradientBackdrop: Canvas {
        id: gradCanvas
        property real cornerRadius: 25
        property bool active: root.useAlbumColors && root.mediaTintIntensity > 0.005 && root.albumAccents && root.albumAccents.length > 0
        property string mode: root.albumAccentMode
        property var accents: root.albumAccents

        visible: opacity > 0.01
        opacity: active ? Math.max(0.0, Math.min(1.0, root.mediaTintIntensity * 1.15)) : 0.0
        Behavior on opacity {
            NumberAnimation { duration: 360; easing.type: Easing.OutCubic }
        }

        onModeChanged: requestPaint()
        onAccentsChanged: requestPaint()
        onActiveChanged: if (active) requestPaint()
        onCornerRadiusChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()

        onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            if (!active || !accents || accents.length === 0 || width <= 2 || height <= 2) {
                return
            }

            // Clip strictly inside the panel's rounded (or 0px square) glass silhouette
            var r = Math.max(0.0, Math.min(cornerRadius, width * 0.5, height * 0.5))
            ctx.beginPath()
            if (r <= 0.1) {
                ctx.rect(0, 0, width, height)
            } else {
                ctx.moveTo(r, 0)
                ctx.lineTo(width - r, 0)
                ctx.arcTo(width, 0, width, r, r)
                ctx.lineTo(width, height - r)
                ctx.arcTo(width, height, width - r, height, r)
                ctx.lineTo(r, height)
                ctx.arcTo(0, height, 0, height - r, r)
                ctx.lineTo(0, r)
                ctx.arcTo(0, 0, r, 0, r)
            }
            ctx.closePath()
            ctx.clip()

            if (mode === "linear" && accents.length >= 2) {
                var cTop = Qt.color(accents[0].color || accents[0].tint)
                var cBot = Qt.color(accents[1].color || accents[1].tint)
                var lg = ctx.createLinearGradient(0, 0, 0, height)
                lg.addColorStop(0.0, Qt.rgba(cTop.r, cTop.g, cTop.b, 0.56).toString())
                lg.addColorStop(0.5, Qt.rgba((cTop.r + cBot.r) * 0.5, (cTop.g + cBot.g) * 0.5, (cTop.b + cBot.b) * 0.5, 0.36).toString())
                lg.addColorStop(1.0, Qt.rgba(cBot.r, cBot.g, cBot.b, 0.58).toString())
                ctx.fillStyle = lg
                ctx.fillRect(0, 0, width, height)
            } else if (mode === "mesh" && accents.length >= 3) {
                // Soft dark contrast anchor + bold spatially-anchored radial pools matching album geometry
                ctx.fillStyle = "rgba(6, 8, 16, 0.18)"
                ctx.fillRect(0, 0, width, height)
                ctx.globalCompositeOperation = "screen"
                var maxDim = Math.max(width, height)
                for (var i = 0; i < accents.length; i++) {
                    var pt = accents[i]
                    var col = Qt.color(pt.color || pt.tint)
                    var px = Math.max(0.05, Math.min(0.95, Number(pt.x))) * width
                    var py = Math.max(0.05, Math.min(0.95, Number(pt.y))) * height
                    var weight = Number(pt.weight || 0.25)
                    var rad = maxDim * (0.62 + 0.26 * Math.min(1.0, weight))
                    var rg = ctx.createRadialGradient(px, py, 0, px, py, rad)
                    rg.addColorStop(0.0, Qt.rgba(col.r, col.g, col.b, 0.58).toString())
                    rg.addColorStop(0.55, Qt.rgba(col.r, col.g, col.b, 0.28).toString())
                    rg.addColorStop(1.0, Qt.rgba(col.r, col.g, col.b, 0.0).toString())
                    ctx.fillStyle = rg
                    ctx.fillRect(0, 0, width, height)
                }
                ctx.globalCompositeOperation = "source-over"
            } else {
                // Single mono accent: rich luminous color bloom complementing jewel glassTint
                var cMono = Qt.color(accents[0].color || accents[0].tint)
                var mg = ctx.createRadialGradient(width * 0.22, height * 0.45, 0, width * 0.35, height * 0.5, Math.max(width, height) * 0.90)
                mg.addColorStop(0.0, Qt.rgba(cMono.r, cMono.g, cMono.b, 0.44).toString())
                mg.addColorStop(0.6, Qt.rgba(cMono.r, cMono.g, cMono.b, 0.18).toString())
                mg.addColorStop(1.0, Qt.rgba(cMono.r, cMono.g, cMono.b, 0.0).toString())
                ctx.fillStyle = mg
                ctx.fillRect(0, 0, width, height)
            }
        }
    }

    readonly property bool isCompact: svc ? svc.isCompact : false
    property real compactProgress: isCompact ? 1.0 : 0.0
    Behavior on compactProgress {
        // Snap immediately while hidden/faded out so track-change peeks fade in already compact
        enabled: Boolean(root.Window.window && root.Window.window.visible && root.opacity > 0.05)
        NumberAnimation { duration: 280; easing.type: Easing.OutCubic }
    }
    readonly property bool isForcedTucked: svc ? svc.isForcedTucked : false
    readonly property bool lyricsOpen: svc ? svc.lyricsOpen : false
    readonly property bool isPlaying: svc ? svc.isPlaying : false
    readonly property bool hasPlayer: svc ? svc.hasPlayer : false
    readonly property string playerName: svc ? svc.playerName : "No Player"
    readonly property string trackTitle: svc ? svc.title : "Nothing Playing"
    readonly property string trackArtist: svc ? svc.artist : "No media playing"
    readonly property string artUrl: svc ? svc.artUrl : ""
    readonly property string codecInfo: svc ? svc.codecInfo : "IDLE"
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
    readonly property bool shuffleActive: svc ? svc.shuffleEnabled : false
    readonly property string loopStatus: svc ? svc.loopStatus : "None"
    readonly property bool liked: svc ? svc.isLiked : false
    readonly property string likeStatusMessage: svc ? svc.likeStatusMessage : ""
    readonly property real volume: svc ? svc.volume : 1.0
    readonly property bool isDucked: svc ? svc.isDucked : false
    readonly property string activeSinkName: svc ? svc.activeSinkName : "Audio Output"
    readonly property var cavaBars: svc ? svc.cavaBars : [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    readonly property var lyricsLines: svc ? svc.lyricsLines : []
    readonly property bool lyricsSynced: svc ? svc.lyricsSynced : false
    readonly property bool lyricsLoading: svc ? svc.lyricsLoading : false
    readonly property string lyricsSource: svc ? svc.lyricsSource : ""
    readonly property int activeLyricIndex: svc ? svc.activeLyricIndex : -1
    readonly property string plainLyrics: svc ? svc.plainLyrics : ""

    function lyricsSourceLabel(src) {
        if (src === "musixmatch") return "MUSIXMATCH"
        if (src === "lrclib") return "LRCLIB"
        if (src === "youtube_captions") return "YT SUBS"
        if (src === "youtube_auto") return "YT AUTO"
        return ""
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "bottom_left"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1X: alignRight ? 356 : (alignCenterX ? Math.round(178 * (1.0 - glass.mitosisProgress)) : 0)
    readonly property int w1cX: alignRight ? 508 : (alignCenterX ? 254 : 0)
    readonly property int w1cY: alignBottom ? 128 : (alignCenterY ? 64 : 0)
    readonly property int w2X: alignRight ? 0 : (w1X + 536)

    RefractivePanel {
        id: glass
        anchors.fill: parent
        isCompact: root.isCompact
        glassTint: root.panelGlassTint
        primaryRect: Qt.rect(
            root.w1X + (root.w1cX - root.w1X) * root.compactProgress,
            root.w1cY * root.compactProgress,
            520 - 152 * root.compactProgress,
            240 - 128 * root.compactProgress
        )
        childRect2: (!root.isCompact && root.lyricsOpen) ? Qt.rect(root.w2X, 0, 340, 240) : Qt.rect(0, 0, 0, 0)
        mitosisProgress: (!root.isCompact && root.lyricsOpen) ? 1.0 : 0.0

        // Unified album gradient backdrop following the animated W1 <-> W1c glass morph smoothly
        AlbumGradientBackdrop {
            x: glass.primaryRect.x
            y: glass.primaryRect.y
            width: glass.primaryRect.width
            height: glass.primaryRect.height
            z: -1
            cornerRadius: glass.cornerRadius
        }

        // ==============================================================
        // W1 - Expanded Wallpaper Mode (520x240, R=25px)
        // ==============================================================
        Item {
            id: expandedPanel
            x: root.w1X
            y: 0
            width: 520
            height: 240
            visible: root.compactProgress < 0.99
            enabled: !root.isCompact
            opacity: Math.max(0.0, Math.min(1.0, 1.0 - root.compactProgress * 1.75))
            scale: 1.0 - 0.05 * root.compactProgress
            transformOrigin: Item.BottomLeft

            // Z1: 148x148 Album Cover Art (scales cleanly with innerRadiusScale)
            Rectangle {
                id: artBox
                x: 16
                y: 16
                width: 148
                height: 148
                radius: Math.min(18 * root.innerRadiusScale, 36)
                color: Qt.rgba(0.06, 0.08, 0.13, 0.72)
                border.width: 1
                border.color: root.useAlbumColors
                              ? Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.36)
                              : Qt.rgba(1, 1, 1, 0.14)

                Rectangle {
                    id: artMask
                    anchors.fill: parent
                    radius: artBox.radius
                    visible: false
                    layer.enabled: true
                }

                Image {
                    id: artImage
                    anchors.fill: parent
                    source: root.artUrl
                    fillMode: Image.PreserveAspectCrop
                    visible: false
                    asynchronous: true
                    cache: true
                }

                MultiEffect {
                    anchors.fill: parent
                    source: artImage
                    maskEnabled: true
                    maskSource: artMask
                    visible: root.artUrl !== "" && artImage.status === Image.Ready
                }

                SvgIcon {
                    anchors.centerIn: parent
                    name: "headphones"
                    size: 42
                    tint: Qt.rgba(1, 1, 1, 0.45)
                    visible: root.artUrl === "" || artImage.status !== Image.Ready
                }

                // Bottom-left corner hotspot on album cover -> reduce to compact mode
                Item {
                    id: reduceCornerZone
                    anchors.left: parent.left
                    anchors.bottom: parent.bottom
                    width: 62
                    height: 62

                    GlassSurface {
                        anchors.left: parent.left
                        anchors.bottom: parent.bottom
                        anchors.margins: 8
                        width: 24
                        height: 24
                        radius: 12
                        variant: "button"
                        active: reduceCornerMouse.containsMouse
                        tintColor: reduceCornerMouse.containsMouse ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: reduceCornerMouse.containsMouse
                        pressed: reduceCornerMouse.pressed
                        opacity: reduceCornerMouse.containsMouse ? 1.0 : 0.62

                        Behavior on opacity { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "chevron_down"
                            size: 13
                            tint: reduceCornerMouse.containsMouse ? root.accentColor : "#FFFFFF"
                        }
                    }

                    MouseArea {
                        id: reduceCornerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svc) {
                                root.svc.toggleCompact()
                            }
                        }
                    }

                    GlassTooltip {
                        text: "Reduce to compact player"
                        hovered: reduceCornerMouse.containsMouse && !reduceCornerMouse.pressed
                    }
                }

                // Top-right corner hotspot on album cover -> morph-grow to fullscreen visualizer
                Item {
                    id: fullscreenCornerZone
                    anchors.right: parent.right
                    anchors.top: parent.top
                    width: 62
                    height: 62

                    GlassSurface {
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 8
                        width: 24
                        height: 24
                        radius: 12
                        variant: "button"
                        active: fullscreenCornerMouse.containsMouse
                        tintColor: fullscreenCornerMouse.containsMouse ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: fullscreenCornerMouse.containsMouse
                        pressed: fullscreenCornerMouse.pressed
                        opacity: fullscreenCornerMouse.containsMouse ? 1.0 : 0.62

                        Behavior on opacity { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "expand"
                            size: 12
                            tint: fullscreenCornerMouse.containsMouse ? root.accentColor : "#FFFFFF"
                        }
                    }

                    MouseArea {
                        id: fullscreenCornerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svc) {
                                root.svc.setFullscreen(true)
                            }
                        }
                    }

                    GlassTooltip {
                        text: "Fullscreen visualizer & lyrics"
                        hovered: fullscreenCornerMouse.containsMouse && !fullscreenCornerMouse.pressed
                        preferBelow: true
                    }
                }
            }

            // Z2: Metadata Zone (316x76 at right of Z1)
            Item {
                id: metadataZone
                x: 180
                y: 16
                width: 324
                height: 76

                Row {
                    id: badgeRow
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: likeStatusPill.visible ? likeStatusPill.left : parent.right
                    anchors.rightMargin: likeStatusPill.visible ? 6 : 0
                    spacing: 6

                    TopLeftSlotPager {
                        anchors.verticalCenter: parent.verticalCenter
                        slots: []
                        accentColor: root.accentColor
                    }

                    GlassSurface {
                        visible: root.hasPlayer
                        height: 20
                        width: Math.min(parent.width, playerLabel.implicitWidth + 14)
                        radius: 10
                        variant: "pill"

                        Text {
                            id: playerLabel
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.leftMargin: 7
                            anchors.rightMargin: 7
                            horizontalAlignment: Text.AlignHCenter
                            text: root.playerName
                            color: root.textSecondary
                            font.pixelSize: 10
                            font.bold: true
                            elide: Text.ElideRight
                        }
                    }

                    GlassSurface {
                        id: storyboardBtnPill
                        visible: Boolean(root.svc && root.svc.hasStoryboardAddon)
                        height: 20
                        width: sbPillRow.implicitWidth + 14
                        radius: 10
                        variant: "button"
                        active: Boolean(root.svc && root.svc.storyboardActive)
                        tintColor: active ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: sbPillMouse.containsMouse
                        pressed: sbPillMouse.pressed

                        Row {
                            id: sbPillRow
                            anchors.centerIn: parent
                            spacing: 4

                            SvgIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                name: "image"
                                size: 11
                                tint: storyboardBtnPill.active ? root.accentColor : root.textSecondary
                            }

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Storyboard"
                                color: storyboardBtnPill.active ? root.accentColor : root.textSecondary
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }

                        MouseArea {
                            id: sbPillMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.toggleStoryboardWidget() }
                        }

                        GlassTooltip {
                            text: "Open osu! Storyboard Wallpaper (Demo, osu!lazer Sync, Folder)"
                            hovered: sbPillMouse.containsMouse && !sbPillMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                GlassSurface {
                    id: likeStatusPill
                    anchors.top: parent.top
                    anchors.right: parent.right
                    height: 20
                    width: Math.min(165, likeStatusLabel.implicitWidth + 12)
                    radius: 10
                    visible: root.likeStatusMessage !== ""
                    variant: "pill"
                    active: root.liked
                    tintColor: root.liked ? "#FB7185" : Qt.rgba(0, 0, 0, 0)

                    Text {
                        id: likeStatusLabel
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.leftMargin: 6
                        anchors.rightMargin: 6
                        text: root.likeStatusMessage
                        color: root.liked ? "#FDA4AF" : Qt.rgba(1, 1, 1, 0.72)
                        font.pixelSize: 9
                        elide: Text.ElideRight
                        horizontalAlignment: Text.AlignHCenter
                    }
                }

                Text {
                    id: titleText
                    anchors.top: badgeRow.bottom
                    anchors.topMargin: 6
                    anchors.left: parent.left
                    anchors.right: parent.right
                    text: root.trackTitle
                    color: root.textPrimary
                    font.pixelSize: 20
                    font.bold: true
                    elide: Text.ElideRight
                }

                Text {
                    id: artistText
                    anchors.top: titleText.bottom
                    anchors.topMargin: 2
                    anchors.left: parent.left
                    anchors.right: parent.right
                    text: root.trackArtist
                    color: root.textSecondary
                    font.pixelSize: 13
                    elide: Text.ElideRight
                }
            }

            // Z3: 16-Bar CAVA Spectrum + Progress Scrubber (316x60)
            Item {
                id: spectrumZone
                x: 180
                y: 100
                width: 324
                height: 64

                Row {
                    id: cavaRow
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    height: 36
                    spacing: 4

                    Repeater {
                        model: 16
                        delegate: Item {
                            required property int index
                            width: (cavaRow.width - 15 * 4) / 16
                            height: 36

                            readonly property int level: (root.cavaBars && index < root.cavaBars.length)
                                                         ? root.cavaBars[index]
                                                         : 0

                            Rectangle {
                                anchors.bottom: parent.bottom
                                anchors.left: parent.left
                                anchors.right: parent.right
                                height: Math.max(3, (parent.level / 100.0) * 34)
                                radius: 2
                                color: root.cavaBarColor(index)
                                opacity: root.isPlaying ? (0.45 + 0.55 * (parent.level / 100.0)) : 0.4

                                Behavior on height {
                                    NumberAnimation { duration: 45; easing.type: Easing.OutQuad }
                                }
                            }
                        }
                    }
                }

                // Progress bar + timestamps (draggable preview, seeks on release)
                Item {
                    id: progressRow
                    anchors.bottom: parent.bottom
                    anchors.left: parent.left
                    anchors.right: parent.right
                    height: 22

                    Text {
                        id: elapsedLabel
                        anchors.left: parent.left
                        anchors.verticalCenter: parent.verticalCenter
                        text: seekTrackArea.isSeeking
                              ? root.formatMs(seekTrackArea.dragRatio * root.durationMs)
                              : root.elapsedText
                        color: seekTrackArea.isSeeking ? root.accentColor : Qt.rgba(1, 1, 1, 0.72)
                        font.pixelSize: 11
                        font.family: "monospace"
                        font.weight: seekTrackArea.isSeeking ? Font.Bold : Font.Normal
                    }

                    Item {
                        id: seekTrackArea
                        property bool isSeeking: false
                        property real dragRatio: 0.0
                        readonly property real displayRatio: isSeeking ? dragRatio : root.progress
                        readonly property bool activeVisual: isSeeking || seekMouse.containsMouse

                        anchors.left: elapsedLabel.right
                        anchors.leftMargin: 8
                        anchors.right: totalLabel.left
                        anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        height: 18

                        GlassSurface {
                            id: seekRail
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width
                            height: seekTrackArea.activeVisual ? 7 : 5
                            radius: height * 0.5
                            variant: "input"
                            recessed: true
                            Behavior on height { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                            Rectangle {
                                x: (seekRail.neuroAmount > 0.05) ? 1.5 : 0
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(0, Math.min(parent.width - x * 2, (parent.width - x * 2) * seekTrackArea.displayRatio))
                                height: Math.max(3, parent.height - ((seekRail.neuroAmount > 0.05) ? 2.5 : 0))
                                radius: Math.min((height * 0.5) * root.innerRadiusScale, height * 0.5)
                                color: root.accentColor
                            }
                        }

                        // Draggable seek handle thumb (visible on hover and while dragging)
                        GlassSurface {
                            id: seekThumb
                            width: seekTrackArea.isSeeking ? 14 : (seekMouse.containsMouse ? 12 : 0)
                            height: width
                            radius: width * 0.5
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.max(0, Math.min(parent.width - width, parent.width * seekTrackArea.displayRatio - width * 0.5))
                            variant: "button"
                            hovered: seekMouse.containsMouse
                            pressed: seekTrackArea.isSeeking
                            visible: width > 0.5
                            Behavior on width { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                            Rectangle {
                                anchors.centerIn: parent
                                width: (seekThumb.neuroAmount > 0.05) ? 5 : Math.max(4, parent.width - 4)
                                height: width
                                radius: Math.min((width * 0.5) * root.innerRadiusScale, width * 0.5)
                                color: (seekThumb.neuroAmount > 0.05) ? root.accentColor : "#FFFFFF"
                            }
                        }

                        MouseArea {
                            id: seekMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            onPressed: function(mouse) {
                                if (width <= 0) return
                                seekTrackArea.isSeeking = true
                                seekTrackArea.dragRatio = Math.max(0.0, Math.min(1.0, mouse.x / width))
                            }
                            onPositionChanged: function(mouse) {
                                if (pressed && seekTrackArea.isSeeking && width > 0) {
                                    seekTrackArea.dragRatio = Math.max(0.0, Math.min(1.0, mouse.x / width))
                                }
                            }
                            onReleased: function(mouse) {
                                if (!seekTrackArea.isSeeking) return
                                var ratio = width > 0
                                    ? Math.max(0.0, Math.min(1.0, mouse.x / width))
                                    : seekTrackArea.dragRatio
                                seekTrackArea.dragRatio = ratio
                                seekTrackArea.isSeeking = false
                                if (root.svc) {
                                    root.svc.seekToProgress(ratio)
                                }
                            }
                            onCanceled: {
                                seekTrackArea.isSeeking = false
                            }
                        }
                    }

                    Text {
                        id: totalLabel
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        text: root.totalText
                        color: root.textMuted
                        font.pixelSize: 11
                        font.family: "monospace"
                    }
                }
            }

            // Z4: Transport & PipeWire Audio Controls (488x48)
            Item {
                id: transportZone
                x: 16
                y: 176
                width: 488
                height: 48

                Row {
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8

                    // Shuffle
                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.shuffleActive
                        tintColor: root.shuffleActive ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: shuffleMouse.containsMouse
                        pressed: shuffleMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "shuffle"
                            size: 16
                            tint: root.shuffleActive ? root.accentColor : Qt.rgba(1, 1, 1, 0.72)
                        }
                        MouseArea {
                            id: shuffleMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.toggleShuffle() }
                        }
                        GlassTooltip {
                            text: root.shuffleActive ? "Shuffle: On" : "Shuffle: Off"
                            hovered: shuffleMouse.containsMouse && !shuffleMouse.pressed
                        }
                    }

                    // Prev
                    GlassSurface {
                        width: 32
                        height: 32
                        radius: 16
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: prevMouse.containsMouse
                        pressed: prevMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "skip_prev"
                            size: 16
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: prevMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.prevTrack() }
                        }
                        GlassTooltip {
                            text: "Previous track"
                            hovered: prevMouse.containsMouse && !prevMouse.pressed
                        }
                    }

                    // Play / Pause
                    GlassSurface {
                        width: 38
                        height: 38
                        radius: 19
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: true
                        tintColor: root.accentColor
                        hovered: playPauseMouse.containsMouse
                        pressed: playPauseMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.isPlaying ? "pause" : "play"
                            size: 18
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: playPauseMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.playPause() }
                        }
                        GlassTooltip {
                            text: root.isPlaying ? "Pause" : "Play"
                            hovered: playPauseMouse.containsMouse && !playPauseMouse.pressed
                        }
                    }

                    // Next
                    GlassSurface {
                        width: 32
                        height: 32
                        radius: 16
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: nextMouse.containsMouse
                        pressed: nextMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "skip_next"
                            size: 16
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: nextMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.nextTrack() }
                        }
                        GlassTooltip {
                            text: "Next track"
                            hovered: nextMouse.containsMouse && !nextMouse.pressed
                        }
                    }

                    // Loop
                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.loopStatus !== "None"
                        tintColor: root.loopStatus !== "None" ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: loopMouse.containsMouse
                        pressed: loopMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "loop"
                            size: 16
                            tint: root.loopStatus !== "None" ? root.accentColor : Qt.rgba(1, 1, 1, 0.65)
                        }
                        Text {
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.margins: 2
                            text: "1"
                            color: root.accentColor
                            font.pixelSize: 8
                            font.bold: true
                            visible: root.loopStatus === "Track"
                        }
                        MouseArea {
                            id: loopMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.cycleLoop() }
                        }
                        GlassTooltip {
                            text: "Repeat: " + root.loopStatus
                            hovered: loopMouse.containsMouse && !loopMouse.pressed
                        }
                    }

                    // Heart / Like
                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.liked
                        tintColor: root.liked ? "#FB7185" : Qt.rgba(0, 0, 0, 0)
                        hovered: likeMouse.containsMouse
                        pressed: likeMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "heart"
                            size: 16
                            tint: root.liked ? "#FB7185" : Qt.rgba(1, 1, 1, 0.65)
                        }
                        MouseArea {
                            id: likeMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.toggleLike() }
                        }
                        GlassTooltip {
                            text: root.liked ? "Remove Like" : "Like track"
                            hovered: likeMouse.containsMouse && !likeMouse.pressed
                        }
                    }
                }

                // Right side: Sink selector, Volume slider, Lyrics Mitosis toggle
                Row {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8

                    // PipeWire Sink Switcher
                    GlassSurface {
                        height: 28
                        width: Math.min(116, sinkRow.implicitWidth + 16)
                        radius: 14
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "pill"
                        hovered: sinkMouse.containsMouse
                        pressed: sinkMouse.pressed

                        Row {
                            id: sinkRow
                            anchors.centerIn: parent
                            spacing: 5

                            SvgIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                name: "headphones"
                                size: 14
                                tint: Qt.rgba(1, 1, 1, 0.85)
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.min(76, implicitWidth)
                                text: root.activeSinkName
                                color: root.textSecondary
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                        }

                        MouseArea {
                            id: sinkMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.cycleOutputSink() }
                        }
                        GlassTooltip {
                            text: "Switch audio output (" + root.activeSinkName + ")"
                            hovered: sinkMouse.containsMouse && !sinkMouse.pressed
                        }
                    }

                    // Volume icon + slider
                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 6

                        SvgIcon {
                            anchors.verticalCenter: parent.verticalCenter
                            name: "volume"
                            size: 15
                            tint: Qt.rgba(1, 1, 1, 0.80)
                        }

                        Item {
                            id: musicVolTrack
                            width: 70
                            height: 22
                            anchors.verticalCenter: parent.verticalCenter

                            // Direct 1:1 mapping with the player's own volume scale (YouTube/YTM/Spotify/MPRIS
                            // already apply their perceptual loudness curves internally - avoid double-logging).
                            property bool isDragging: false
                            property real dragPos: Math.max(0.0, Math.min(1.0, root.volume))
                            property real lastSentMs: 0
                            readonly property real visualPos: isDragging
                                                              ? dragPos
                                                              : Math.max(0.0, Math.min(1.0, root.volume))

                            GlassSurface {
                                id: musicVolRail
                                anchors.verticalCenter: parent.verticalCenter
                                width: parent.width
                                height: (musicVolRail.neuroAmount > 0.05) ? 6 : 4
                                radius: height * 0.5
                                variant: "input"
                                recessed: true

                                Rectangle {
                                    x: (musicVolRail.neuroAmount > 0.05) ? 1.5 : 0
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.max(0, Math.min(parent.width - x * 2, (parent.width - x * 2) * musicVolTrack.visualPos))
                                    height: Math.max(3, parent.height - ((musicVolRail.neuroAmount > 0.05) ? 2.5 : 0))
                                    radius: Math.min((height * 0.5) * root.innerRadiusScale, height * 0.5)
                                    color: root.isDucked ? "#F59E0B" : "#FFFFFF"
                                }
                            }

                            GlassSurface {
                                id: musicVolKnob
                                width: musicVolMouse.pressed ? 14 : (musicVolMouse.containsMouse ? 12 : 10)
                                height: width
                                radius: width / 2
                                anchors.verticalCenter: parent.verticalCenter
                                x: Math.max(0, Math.min(parent.width - width, parent.width * musicVolTrack.visualPos - width / 2))
                                variant: "button"
                                hovered: musicVolMouse.containsMouse
                                pressed: musicVolMouse.pressed
                                Behavior on width { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                                Rectangle {
                                    anchors.centerIn: parent
                                    width: (musicVolKnob.neuroAmount > 0.05) ? 4 : Math.max(4, parent.width - 3)
                                    height: width
                                    radius: Math.min((width / 2) * root.innerRadiusScale, width / 2)
                                    color: root.isDucked ? "#F59E0B" : ((musicVolKnob.neuroAmount > 0.05) ? root.accentColor : "#FFFFFF")
                                }
                            }

                            MouseArea {
                                id: musicVolMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                preventStealing: true
                                cursorShape: Qt.PointingHandCursor
                                function applyAt(mx, forceSend) {
                                    if (!root.svc || width <= 0) return
                                    var pos = Math.max(0.0, Math.min(1.0, mx / width))
                                    musicVolTrack.dragPos = pos
                                    var now = Date.now()
                                    if (forceSend || (now - musicVolTrack.lastSentMs) >= 32) {
                                        musicVolTrack.lastSentMs = now
                                        root.svc.setVolume(Math.round(pos * 100) / 100.0)
                                    }
                                }
                                onPressed: function(mouse) {
                                    musicVolTrack.isDragging = true
                                    applyAt(mouse.x, true)
                                }
                                onPositionChanged: function(mouse) {
                                    if (pressed) applyAt(mouse.x, false)
                                }
                                onReleased: function(mouse) {
                                    applyAt(mouse.x, true)
                                    musicVolTrack.isDragging = false
                                }
                                onCanceled: {
                                    musicVolTrack.isDragging = false
                                }
                            }
                            GlassTooltip {
                                text: "Volume: " + Math.round(musicVolTrack.visualPos * 100) + "%"
                                hovered: musicVolMouse.containsMouse
                            }
                        }
                    }

                    // Lyrics W2 Mitosis Trigger
                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.lyricsOpen
                        tintColor: root.lyricsOpen ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: lyricsToggleMouse.containsMouse
                        pressed: lyricsToggleMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "lyrics"
                            size: 15
                            tint: root.lyricsOpen ? root.accentColor : "#FFFFFF"
                        }
                        MouseArea {
                            id: lyricsToggleMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.toggleLyrics() }
                        }
                        GlassTooltip {
                            text: root.lyricsOpen ? "Hide lyrics drawer" : "Show synced lyrics drawer"
                            hovered: lyricsToggleMouse.containsMouse && !lyricsToggleMouse.pressed
                        }
                    }
                }
            }
        }

        // ==============================================================
        // W1c - Compact Over-Window Mini Mode (368x112, R=15px, Pad=16px)
        // ==============================================================
        Item {
            id: compactPanel
            x: root.w1cX
            y: root.w1cY
            width: 368
            height: 112
            visible: root.compactProgress > 0.01
            enabled: root.isCompact
            opacity: Math.max(0.0, Math.min(1.0, (root.compactProgress - 0.35) / 0.65))
            scale: 0.94 + 0.06 * root.compactProgress
            transformOrigin: root.alignRight ? Item.BottomRight : Item.BottomLeft

            Rectangle {
                id: compactArtBox
                x: 16
                y: 16
                width: 80
                height: 80
                radius: Math.min(12 * root.innerRadiusScale, 24)
                color: Qt.rgba(0.06, 0.08, 0.13, 0.72)
                border.width: 1
                border.color: root.useAlbumColors
                              ? Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.36)
                              : Qt.rgba(1, 1, 1, 0.14)

                Rectangle {
                    id: compactArtMask
                    anchors.fill: parent
                    radius: compactArtBox.radius
                    visible: false
                    layer.enabled: true
                }

                Image {
                    id: compactArtImage
                    anchors.fill: parent
                    source: root.artUrl
                    fillMode: Image.PreserveAspectCrop
                    visible: false
                    asynchronous: true
                    cache: true
                }

                MultiEffect {
                    anchors.fill: parent
                    source: compactArtImage
                    maskEnabled: true
                    maskSource: compactArtMask
                    visible: root.artUrl !== "" && compactArtImage.status === Image.Ready
                }

                SvgIcon {
                    anchors.centerIn: parent
                    name: "headphones"
                    size: 28
                    tint: Qt.rgba(1, 1, 1, 0.45)
                    visible: root.artUrl === "" || compactArtImage.status !== Image.Ready
                }

                MouseArea {
                    id: compactArtExpandMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (root.svc && !root.isForcedTucked) {
                            root.svc.toggleCompact()
                        }
                    }
                }
                GlassTooltip {
                    text: root.isForcedTucked ? "Compact player mode" : "Expand full music player"
                    hovered: compactArtExpandMouse.containsMouse && !compactArtExpandMouse.pressed
                }
            }

            Item {
                x: 108
                y: 16
                width: 244
                height: 80

                Text {
                    id: compactTitle
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    text: root.trackTitle
                    color: root.textPrimary
                    font.pixelSize: 14
                    font.bold: true
                    elide: Text.ElideRight
                }

                Text {
                    id: compactArtist
                    anchors.top: compactTitle.bottom
                    anchors.topMargin: 2
                    anchors.left: parent.left
                    anchors.right: parent.right
                    text: root.trackArtist + " - " + root.elapsedText + "/" + root.totalText
                    color: root.textMuted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }

                Row {
                    anchors.bottom: parent.bottom
                    anchors.left: parent.left
                    spacing: 10

                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 14
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: cPrevMouse.containsMouse
                        pressed: cPrevMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "skip_prev"
                            size: 14
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: cPrevMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.prevTrack() }
                        }
                        GlassTooltip {
                            text: "Previous track"
                            hovered: cPrevMouse.containsMouse && !cPrevMouse.pressed
                        }
                    }

                    GlassSurface {
                        width: 32
                        height: 32
                        radius: 16
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: true
                        tintColor: root.accentColor
                        hovered: cPlayMouse.containsMouse
                        pressed: cPlayMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.isPlaying ? "pause" : "play"
                            size: 16
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: cPlayMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.playPause() }
                        }
                        GlassTooltip {
                            text: root.isPlaying ? "Pause" : "Play"
                            hovered: cPlayMouse.containsMouse && !cPlayMouse.pressed
                        }
                    }

                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 14
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: cNextMouse.containsMouse
                        pressed: cNextMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "skip_next"
                            size: 14
                            tint: "#FFFFFF"
                        }
                        MouseArea {
                            id: cNextMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.nextTrack() }
                        }
                        GlassTooltip {
                            text: "Next track"
                            hovered: cNextMouse.containsMouse && !cNextMouse.pressed
                        }
                    }

                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 14
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.liked
                        tintColor: root.liked ? "#FB7185" : Qt.rgba(0, 0, 0, 0)
                        hovered: cLikeMouse.containsMouse
                        pressed: cLikeMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "heart"
                            size: 14
                            tint: root.liked ? "#FB7185" : Qt.rgba(1, 1, 1, 0.65)
                        }
                        MouseArea {
                            id: cLikeMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { if (root.svc) root.svc.toggleLike() }
                        }
                        GlassTooltip {
                            text: root.liked ? "Remove Like" : "Like track"
                            hovered: cLikeMouse.containsMouse && !cLikeMouse.pressed
                        }
                    }
                }
            }
        }

        // ==============================================================
        // W2 - Dynamic Left/Right Mitosis Synced Lyrics Drawer (340x240)
        // ==============================================================
        Item {
            id: lyricsDrawerClip
            x: glass.effectiveRect2.x
            y: glass.effectiveRect2.y
            width: glass.effectiveRect2.width
            height: glass.effectiveRect2.height
            clip: glass.effectiveChild2Progress < 0.995
            visible: !root.isCompact && glass.effectiveChild2Progress > 0.01

            AlbumGradientBackdrop {
                anchors.fill: parent
                z: -1
                opacity: glass.effectiveChild2Progress
                cornerRadius: glass.cornerRadius
            }

            Item {
                id: lyricsDrawer
                x: root.alignRight ? 0 : (parent.width - 340)
                y: 0
                width: 340
                height: 240
                opacity: glass.child2ContentOpacity

            Item {
                id: lyricsHeader
                x: 16
                y: 14
                width: 308
                height: 26

                Row {
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6

                    SvgIcon {
                        anchors.verticalCenter: parent.verticalCenter
                        name: "lyrics"
                        size: 15
                        tint: root.accentColor
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Synced Lyrics"
                        color: root.textPrimary
                        font.pixelSize: 13
                        font.bold: true
                    }
                    GlassSurface {
                        anchors.verticalCenter: parent.verticalCenter
                        height: 16
                        width: lyricsSourceBadge.implicitWidth + 10
                        radius: 8
                        variant: "pill"
                        visible: !root.lyricsLoading && root.lyricsSourceLabel(root.lyricsSource) !== ""

                        Text {
                            id: lyricsSourceBadge
                            anchors.centerIn: parent
                            text: root.lyricsSourceLabel(root.lyricsSource)
                            color: root.accentColor
                            font.pixelSize: 8
                            font.bold: true
                        }
                    }
                }

                GlassSurface {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 24
                    height: 24
                    radius: 12
                    variant: "button"
                    hovered: lyricsCloseMouse.containsMouse
                    pressed: lyricsCloseMouse.pressed

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "close"
                        size: 13
                        tint: Qt.rgba(1, 1, 1, 0.80)
                    }
                    MouseArea {
                        id: lyricsCloseMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { if (root.svc) root.svc.setLyricsOpen(false) }
                    }
                    GlassTooltip {
                        text: "Close lyrics drawer"
                        hovered: lyricsCloseMouse.containsMouse && !lyricsCloseMouse.pressed
                        preferBelow: true
                    }
                }
            }

            ListView {
                id: lyricsList
                x: 16
                y: 48
                width: 308
                height: 176
                clip: true
                spacing: 8
                visible: root.lyricsSynced && root.lyricsLines.length > 0
                model: root.lyricsLines
                currentIndex: root.activeLyricIndex

                onCurrentIndexChanged: {
                    if (currentIndex >= 0 && currentIndex < count) {
                        positionViewAtIndex(currentIndex, ListView.Center)
                    }
                }

                delegate: Item {
                    required property int index
                    required property var modelData
                    readonly property bool isCurrent: index === root.activeLyricIndex

                    width: lyricsList.width
                    height: lyricLineText.implicitHeight + 4

                    Text {
                        id: lyricLineText
                        width: Math.min(280, parent.width - 16)
                        rightPadding: 16
                        text: modelData.text
                        wrapMode: Text.WordWrap
                        color: isCurrent ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.45)
                        font.pixelSize: isCurrent ? 14 : 12
                        font.bold: isCurrent
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svc && modelData.timestampMs !== undefined) {
                                root.svc.seekMs(modelData.timestampMs)
                            }
                        }
                    }
                }
            }

            Flickable {
                x: 16
                y: 48
                width: 308
                height: 176
                clip: true
                contentHeight: plainText.implicitHeight
                visible: !root.lyricsLoading && !root.lyricsSynced && root.lyricsLines.length === 0 && root.plainLyrics.trim() !== ""

                Text {
                    id: plainText
                    width: 280
                    rightPadding: 16
                    text: root.plainLyrics
                    wrapMode: Text.WordWrap
                    color: root.textSecondary
                    font.pixelSize: 12
                }
            }

            Item {
                x: 16
                y: 48
                width: 308
                height: 176
                visible: root.lyricsLoading || (root.lyricsLines.length === 0 && root.plainLyrics.trim() === "")

                Column {
                    anchors.centerIn: parent
                    width: 240
                    spacing: 6

                    SvgIcon {
                        anchors.horizontalCenter: parent.horizontalCenter
                        name: "lyrics"
                        size: 20
                        tint: Qt.rgba(1, 1, 1, 0.35)
                        visible: !root.lyricsLoading
                    }

                    Text {
                        id: lyricsEmptyText
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: root.lyricsLoading ? "Loading lyrics..." : "No lyrics"
                        color: root.textMuted
                        font.pixelSize: 13
                        font.bold: !root.lyricsLoading
                    }
                }
            }
            }
        }
    }
}
