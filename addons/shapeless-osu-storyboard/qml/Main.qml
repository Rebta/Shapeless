// Shapeless External Addon: osu! Storyboard Wallpaper (480x440)
// Pure ASCII QML, pure SVG icons, inherits all 4 Shapeless styles & adaptive themes.
import QtQuick
import QtQuick.Effects
import QtQuick.Layouts
import QtQuick.Window
import "file:///home/rebta/.gemini/antigravity/scratch/smart-widget-project/src/core/ui"

Item {
    id: root
    width: 480
    height: 468
    implicitWidth: 480
    implicitHeight: 468

    readonly property var svc: (typeof StoryboardService !== "undefined" && StoryboardService) ? StoryboardService : null
    readonly property bool hasHost: (typeof WidgetHost !== "undefined" && WidgetHost)
    readonly property bool isLightMode: hasHost && WidgetHost.isLightMode === true
    readonly property color accentColor: (hasHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens) ? ThemeTokens.accentColor : "#e8c02e")
    readonly property color textPrimary: (hasHost && WidgetHost.textPrimary !== undefined)
                                         ? WidgetHost.textPrimary
                                         : (isLightMode ? "#090E1A" : "#F8FAFC")
    readonly property color textSecondary: (hasHost && WidgetHost.textSecondary !== undefined)
                                           ? WidgetHost.textSecondary
                                           : (isLightMode ? "#141C2B" : "#CBD5E1")
    readonly property color textMuted: (hasHost && WidgetHost.textMuted !== undefined)
                                       ? WidgetHost.textMuted
                                       : (isLightMode ? "#263245" : "#94A3B8")
    readonly property real innerScale: (hasHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                       ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                       : 1.0

    readonly property bool wallEnabled: svc ? Boolean(svc.enabled) : true
    readonly property string playbackMode: svc ? String(svc.playbackMode) : "intercept"
    readonly property bool allowYtm: svc ? Boolean(svc.allowYoutubeMusic) : true
    readonly property bool allowSpotify: svc ? Boolean(svc.allowSpotify) : true
    readonly property bool allowDeezer: svc ? Boolean(svc.allowDeezer) : true
    readonly property string layerMode: svc ? String(svc.layerMode) : "bottom"
    readonly property string screenLabel: svc ? String(svc.activeScreenLabel) : "Auto"
    readonly property string fpsLabel: svc ? String(svc.fpsLabel) : "1/2 (72fps)"
    readonly property int fpsDivisor: svc ? Number(svc.fpsDivisor) : 2
    readonly property string renderScaleLabel: svc ? String(svc.renderScaleLabel) : "100%"
    readonly property bool isScaledDown: svc ? (Number(svc.renderScale) < 0.99) : false
    readonly property bool useAtlas: svc ? Boolean(svc.useAtlas) : true
    readonly property bool useScissor: svc ? Boolean(svc.useScissor) : false
    readonly property bool pauseOnOccluded: svc ? Boolean(svc.pauseOnOccluded) : true
    readonly property real dimAmount: svc ? Number(svc.dimAmount) : 0.22
    readonly property bool videoEnabled: svc ? Boolean(svc.videoEnabled) : true
    readonly property bool ytmVideoWallpaper: svc ? Boolean(svc.ytmVideoWallpaper) : true
    readonly property string targetVideoResLabel: svc ? String(svc.targetVideoResolutionLabel) : "720p"
    readonly property int syncOffsetMs: svc ? Number(svc.syncOffsetMs) : 0

    readonly property bool isActive: svc ? Boolean(svc.isActive) : false
    readonly property bool isYtmVideoActive: svc ? Boolean(svc.isYtmVideoActive) : false
    readonly property bool isPlaying: svc ? Boolean(svc.isPlaying) : false
    readonly property bool isIntercepting: svc ? Boolean(svc.isIntercepting) : false
    readonly property string stateBadge: svc ? String(svc.activeStateBadge) : "STANDBY"
    readonly property string activeTitle: svc ? String(svc.activeTitle) : "No Storyboard Active"
    readonly property string activeArtist: svc ? String(svc.activeArtist) : "Play on YTM / Spotify / Deezer or pick below"
    readonly property string activeBgUrl: svc ? String(svc.activeBackgroundUrl) : ""
    readonly property string activeEntryId: svc ? String(svc.activeEntryId) : ""
    readonly property int activeSpriteCount: svc ? Number(svc.activeSpriteCount) : 0
    readonly property string detectedSummary: svc ? String(svc.detectedMediaSummary) : "Listening for YTM / Spotify / Deezer"
    readonly property string statusMessage: svc ? String(svc.statusMessage) : "Ready"
    readonly property real progress: svc ? Number(svc.progress) : 0.0
    readonly property string elapsedText: svc ? String(svc.elapsedText) : "00:00"
    readonly property string totalText: svc ? String(svc.totalText) : "00:00"

    readonly property string customFolderPath: svc ? String(svc.customFolderPath) : ""
    readonly property string lazerStatus: svc ? String(svc.lazerStatus) : ""
    readonly property bool isScanning: svc ? Boolean(svc.isScanning) : false
    readonly property int storyboardCount: svc ? Number(svc.storyboardCount) : 0
    readonly property var beatmapsModel: svc ? svc.filteredBeatmaps : []

    readonly property bool canLinkCurrentMedia: svc ? Boolean(svc.canLinkCurrentMedia) : false
    readonly property string currentMediaLabel: svc ? String(svc.currentMediaLabel) : "No active media detected"
    readonly property string currentMediaLinkedEntryId: svc ? String(svc.currentMediaLinkedEntryId) : ""

    // Right-click Link & Retime overlay state
    property bool linkModalOpen: false
    property string linkEntryId: ""
    property string linkEntryTitle: ""
    property string linkEntryArtist: ""
    property bool linkIsLinkedToCurrent: false
    property int linkTracksCount: 0
    property string linkExistingLabel: ""
    property int linkOffsetMs: 0

    function formatSignedMs(ms) {
        var v = Math.round(Number(ms) || 0)
        return (v >= 0 ? "+" : "") + v + "ms"
    }

    function openLinkMenu(item) {
        if (!item) return
        var eid = String(item.entryId || "")
        if (!eid) return
        var info = (root.svc && root.svc.getEntryLinkInfo) ? root.svc.getEntryLinkInfo(eid) : null
        root.linkEntryId = eid
        root.linkEntryTitle = info && info.title ? String(info.title) : String(item.title || "Untitled")
        root.linkEntryArtist = info && info.artist ? String(info.artist) : String(item.artist || "")
        root.linkIsLinkedToCurrent = info ? Boolean(info.isLinkedToCurrent) : Boolean(item.isLinkedToCurrent)
        root.linkTracksCount = info ? Number(info.linkedTracksCount || 0) : (Boolean(item.hasAnyLink) ? 1 : 0)
        root.linkExistingLabel = info ? String(info.linkedTrackLabel || "") : String(item.linkedTrackLabel || "")
        root.linkOffsetMs = info ? Number(info.offsetMs || 0) : Number(item.savedOffsetMs || 0)
        offsetInput.text = String(root.linkOffsetMs)
        root.linkModalOpen = true
    }

    function closeLinkMenu() {
        offsetInput.focus = false
        root.linkModalOpen = false
    }

    function applyLinkOffset(newMs) {
        var clamped = Math.max(-60000, Math.min(60000, Math.round(Number(newMs) || 0)))
        root.linkOffsetMs = clamped
        offsetInput.text = String(clamped)
        if (root.svc && root.linkEntryId.length > 0 && root.svc.setEntrySyncOffset) {
            root.svc.setEntrySyncOffset(root.linkEntryId, clamped)
        }
    }

    function nudgeLinkOffset(deltaMs) {
        var parsed = parseInt(offsetInput.text, 10)
        var baseVal = isNaN(parsed) ? root.linkOffsetMs : parsed
        applyLinkOffset(baseVal + Number(deltaMs))
    }

    function commitOffsetInput() {
        var parsed = parseInt(offsetInput.text, 10)
        if (!isNaN(parsed)) {
            applyLinkOffset(parsed)
        } else {
            offsetInput.text = String(root.linkOffsetMs)
        }
    }

    function confirmLinkToCurrent() {
        if (!root.svc || !root.canLinkCurrentMedia || root.linkEntryId.length === 0) return
        var parsed = parseInt(offsetInput.text, 10)
        if (!isNaN(parsed)) {
            root.linkOffsetMs = Math.max(-60000, Math.min(60000, parsed))
            offsetInput.text = String(root.linkOffsetMs)
        }
        root.svc.linkEntryToCurrentMedia(root.linkEntryId, root.linkOffsetMs)
        root.linkIsLinkedToCurrent = true
        root.linkTracksCount = Math.max(1, root.linkTracksCount)
        root.linkExistingLabel = root.currentMediaLabel
    }

    Connections {
        target: root.Window.window
        ignoreUnknownSignals: true
        function onVisibleChanged() {
            if (root.Window.window && !root.Window.window.visible) {
                Qt.callLater(function() {
                    searchInput.focus = false
                    offsetInput.focus = false
                    root.linkModalOpen = false
                })
            }
        }
    }

    function sourceTag(src) {
        if (src === "lazer") return "LAZER"
        if (src === "osz") return "OSZ"
        if (src === "demo") return "DEMO"
        return "DIR"
    }

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "ext_osu_storyboard"
        primaryRect: Qt.rect(0, 0, parent.width, parent.height)

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 8

            // --------------------------------------------------------------
            // 1. Header Bar
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                TopLeftSlotPager {
                    slots: []
                    accentColor: root.accentColor
                }

                SvgIcon {
                    Layout.preferredWidth: 16
                    Layout.preferredHeight: 16
                    name: "image"
                    size: 16
                    tint: root.accentColor
                }

                Text {
                    text: "osu! Storyboard"
                    color: root.textPrimary
                    font.pixelSize: 14
                    font.bold: true
                }

                Item { Layout.fillWidth: true }

                GlassSurface {
                    Layout.preferredHeight: 20
                    Layout.preferredWidth: Math.min(138, Math.max(54, badgeText.implicitWidth + 14))
                    Layout.maximumWidth: 138
                    Layout.alignment: Qt.AlignVCenter
                    radius: Math.min(10, 10 * root.innerScale)
                    variant: "pill"
                    active: root.isActive && root.isPlaying
                    tintColor: (root.isActive && root.isPlaying) ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    clip: true

                    Text {
                        id: badgeText
                        anchors.centerIn: parent
                        width: Math.max(10, parent.width - 10)
                        horizontalAlignment: Text.AlignHCenter
                        text: root.stateBadge
                        color: (root.isActive && root.isPlaying) ? root.accentColor : root.textSecondary
                        font.pixelSize: 9
                        font.bold: true
                        elide: Text.ElideRight
                    }
                }

                GlassSurface {
                    Layout.preferredWidth: 42
                    Layout.minimumWidth: 42
                    Layout.preferredHeight: 22
                    Layout.alignment: Qt.AlignVCenter
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.wallEnabled
                    tintColor: root.wallEnabled ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: powerMouse.containsMouse
                    pressed: powerMouse.pressed

                    Text {
                        anchors.centerIn: parent
                        text: root.wallEnabled ? "ON" : "OFF"
                        color: root.wallEnabled ? root.accentColor : root.textMuted
                        font.pixelSize: 10
                        font.bold: true
                    }

                    MouseArea {
                        id: powerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setEnabled(!root.wallEnabled)
                    }

                    GlassTooltip {
                        text: root.wallEnabled ? "Disable storyboard wallpaper" : "Enable storyboard wallpaper"
                        hovered: powerMouse.containsMouse && !powerMouse.pressed
                        preferBelow: true
                    }
                }
            }

            // --------------------------------------------------------------
            // 2. Active Storyboard & Playback Card
            // --------------------------------------------------------------
            GlassSurface {
                Layout.fillWidth: true
                Layout.preferredHeight: 110
                radius: Math.min(14, 14 * root.innerScale)
                variant: "card"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        // Beatmap background thumbnail
                        Rectangle {
                            Layout.preferredWidth: 58
                            Layout.minimumWidth: 58
                            Layout.preferredHeight: 58
                            radius: Math.min(10, 10 * root.innerScale)
                            color: Qt.rgba(0.05, 0.07, 0.12, 0.72)
                            border.width: 1
                            border.color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, root.isActive ? 0.45 : 0.14)
                            clip: true

                            Image {
                                id: thumbImg
                                anchors.fill: parent
                                source: root.activeBgUrl
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true
                                cache: true
                                visible: root.activeBgUrl !== "" && status === Image.Ready
                            }

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "sparkle"
                                size: 22
                                tint: root.accentColor
                                visible: !thumbImg.visible
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2

                            Text {
                                Layout.fillWidth: true
                                text: root.activeTitle
                                color: root.textPrimary
                                font.pixelSize: 13
                                font.bold: true
                                elide: Text.ElideRight
                            }

                            Text {
                                Layout.fillWidth: true
                                text: (root.isActive && !root.isYtmVideoActive)
                                      ? (root.activeArtist + "  |  " + root.activeSpriteCount + " sprites")
                                      : root.activeArtist
                                color: root.textSecondary
                                font.pixelSize: 11
                                elide: Text.ElideRight
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.detectedSummary
                                color: root.textMuted
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                        }

                        // Compact transport buttons
                        Row {
                            spacing: 5

                            GlassSurface {
                                width: 30
                                height: 30
                                radius: 15
                                variant: "button"
                                active: root.isActive
                                tintColor: root.isActive ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                                hovered: ppMouse.containsMouse
                                pressed: ppMouse.pressed

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: root.isPlaying ? "pause" : "play"
                                    size: 14
                                    tint: root.isActive ? root.accentColor : root.textPrimary
                                }

                                MouseArea {
                                    id: ppMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (!root.svc) return
                                        if (root.isActive) root.svc.togglePlayPause()
                                        else root.svc.playDemo()
                                    }
                                }

                                GlassTooltip {
                                    text: root.isActive ? (root.isPlaying ? "Pause storyboard" : "Resume storyboard") : "Launch demo storyboard"
                                    hovered: ppMouse.containsMouse && !ppMouse.pressed
                                }
                            }

                            GlassSurface {
                                visible: root.isActive
                                width: 28
                                height: 28
                                radius: 14
                                anchors.verticalCenter: parent.verticalCenter
                                variant: "button"
                                hovered: stopMouse.containsMouse
                                pressed: stopMouse.pressed

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "stop"
                                    size: 13
                                    tint: root.textPrimary
                                }

                                MouseArea {
                                    id: stopMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.svc) root.svc.stopStoryboard()
                                }

                                GlassTooltip {
                                    text: "Stop wallpaper storyboard"
                                    hovered: stopMouse.containsMouse && !stopMouse.pressed
                                }
                            }

                            GlassSurface {
                                visible: root.isIntercepting
                                width: 28
                                height: 28
                                radius: 14
                                anchors.verticalCenter: parent.verticalCenter
                                variant: "button"
                                hovered: relMouse.containsMouse
                                pressed: relMouse.pressed

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "headphones"
                                    size: 13
                                    tint: root.accentColor
                                }

                                MouseArea {
                                    id: relMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.svc) root.svc.releaseToStream()
                                }

                                GlassTooltip {
                                    text: "Return audio to streaming app"
                                    hovered: relMouse.containsMouse && !relMouse.pressed
                                }
                            }
                        }
                    }

                    // Progress bar
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            text: root.elapsedText
                            color: root.textMuted
                            font.pixelSize: 10
                            font.family: "monospace"
                        }

                        Item {
                            id: seekBar
                            Layout.fillWidth: true
                            height: 14

                            GlassSurface {
                                anchors.verticalCenter: parent.verticalCenter
                                width: parent.width
                                height: seekArea.containsMouse ? 6 : 4
                                radius: height * 0.5
                                variant: "input"
                                recessed: true

                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.max(0, Math.min(parent.width, parent.width * root.progress))
                                    height: parent.height
                                    radius: height * 0.5
                                    color: root.accentColor
                                }
                            }

                            MouseArea {
                                id: seekArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: function(mouse) {
                                    if (root.svc && root.isActive && width > 0) {
                                        root.svc.seekToProgress(Math.max(0.0, Math.min(1.0, mouse.x / width)))
                                    }
                                }
                            }
                        }

                        Text {
                            text: root.totalText
                            color: root.textMuted
                            font.pixelSize: 10
                            font.family: "monospace"
                        }
                    }
                }
            }

            // --------------------------------------------------------------
            // 3. Mode + Allowed Sources Strip (YTM / Spotify / Deezer ONLY)
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                Repeater {
                    model: [
                        { id: "intercept", label: "Intercept", tip: "Pause YTM/Spotify/Deezer and play osu! audio + storyboard in exact sync" },
                        { id: "sync", label: "Sync", tip: "Keep streaming audio playing and sync storyboard to MPRIS clock" },
                        { id: "manual", label: "Manual", tip: "Disable auto-interception; pick storyboards manually" }
                    ]
                    delegate: GlassSurface {
                        required property var modelData
                        readonly property bool selected: root.playbackMode === modelData.id
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: modeTxt.implicitWidth + 14
                        radius: Math.min(12, 12 * root.innerScale)
                        variant: "button"
                        active: selected
                        tintColor: selected ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: mMouse.containsMouse
                        pressed: mMouse.pressed

                        Text {
                            id: modeTxt
                            anchors.centerIn: parent
                            text: modelData.label
                            color: selected ? root.accentColor : root.textSecondary
                            font.pixelSize: 10
                            font.bold: selected
                        }

                        MouseArea {
                            id: mMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.svc) root.svc.setPlaybackMode(modelData.id)
                        }

                        GlassTooltip {
                            text: modelData.tip
                            hovered: mMouse.containsMouse && !mMouse.pressed
                        }
                    }
                }

                Item { Layout.fillWidth: true }

                Repeater {
                    model: [
                        { id: "youtube_music", label: "YTM", enabledVal: root.allowYtm },
                        { id: "spotify", label: "Spotify", enabledVal: root.allowSpotify },
                        { id: "deezer", label: "Deezer", enabledVal: root.allowDeezer }
                    ]
                    delegate: GlassSurface {
                        required property var modelData
                        Layout.preferredHeight: 22
                        Layout.preferredWidth: sTxt.implicitWidth + 12
                        radius: Math.min(11, 11 * root.innerScale)
                        variant: "pill"
                        active: modelData.enabledVal
                        tintColor: modelData.enabledVal ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: sMouse.containsMouse
                        pressed: sMouse.pressed

                        Text {
                            id: sTxt
                            anchors.centerIn: parent
                            text: modelData.label
                            color: modelData.enabledVal ? root.accentColor : root.textMuted
                            font.pixelSize: 9
                            font.bold: modelData.enabledVal
                        }

                        MouseArea {
                            id: sMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.svc) root.svc.setSourceAllowed(modelData.id, !modelData.enabledVal)
                        }

                        GlassTooltip {
                            text: "Allow interception from " + modelData.label + " (videos always ignored)"
                            hovered: sMouse.containsMouse && !sMouse.pressed
                        }
                    }
                }
            }

            // --------------------------------------------------------------
            // 4A. Display & Performance Strip (Dim, Monitor, FPS Divisor, Render Scale)
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                Text {
                    text: "Dim " + Math.round(root.dimAmount * 100) + "%"
                    color: root.textMuted
                    font.pixelSize: 10
                }

                Item {
                    Layout.preferredWidth: 56
                    Layout.preferredHeight: 16

                    GlassSurface {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width
                        height: 5
                        radius: 2.5
                        variant: "input"
                        recessed: true

                        Rectangle {
                            anchors.left: parent.left
                            anchors.verticalCenter: parent.verticalCenter
                            width: Math.max(0, Math.min(parent.width, parent.width * (root.dimAmount / 0.85)))
                            height: parent.height
                            radius: 2.5
                            color: root.accentColor
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onPressed: function(mouse) {
                            if (root.svc && width > 0) root.svc.setDimAmount((mouse.x / width) * 0.85)
                        }
                        onPositionChanged: function(mouse) {
                            if (pressed && root.svc && width > 0) {
                                root.svc.setDimAmount(Math.max(0.0, Math.min(1.0, mouse.x / width)) * 0.85)
                            }
                        }
                    }
                }

                Item { Layout.fillWidth: true }

                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: Math.min(116, scrTxt.implicitWidth + 12)
                    Layout.maximumWidth: 116
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    hovered: scrMouse.containsMouse
                    pressed: scrMouse.pressed
                    clip: true

                    Text {
                        id: scrTxt
                        anchors.centerIn: parent
                        width: Math.max(10, parent.width - 8)
                        horizontalAlignment: Text.AlignHCenter
                        text: root.screenLabel
                        color: root.textSecondary
                        font.pixelSize: 9
                        font.bold: true
                        elide: Text.ElideRight
                    }

                    MouseArea {
                        id: scrMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.cycleScreenMode()
                    }

                    GlassTooltip {
                        text: "Wallpaper monitor (" + root.screenLabel + ") - click to cycle Auto / All / specific display"
                        hovered: scrMouse.containsMouse && !scrMouse.pressed
                    }
                }

                // Refresh-rate relative framerate divisor toggle: 1/4, 1/2, 1:1
                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: fpsTxt.implicitWidth + 12
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.fpsDivisor === 1
                    tintColor: root.fpsDivisor === 1 ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: fpsMouse.containsMouse
                    pressed: fpsMouse.pressed

                    Text {
                        id: fpsTxt
                        anchors.centerIn: parent
                        text: root.fpsLabel
                        color: root.fpsDivisor === 1 ? root.accentColor : root.textSecondary
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: fpsMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.cycleFpsDivisor()
                    }

                    GlassTooltip {
                        text: "Storyboard framerate relative to monitor Hz - click to cycle 1/4, 1/2, 1:1"
                        hovered: fpsMouse.containsMouse && !fpsMouse.pressed
                    }
                }

                // Tier 2: 4-step internal FBO render scale (100% / 75% / 66% / 50%)
                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: scaleTxt.implicitWidth + 12
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.isScaledDown
                    tintColor: root.isScaledDown ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: scaleMouse.containsMouse
                    pressed: scaleMouse.pressed

                    Text {
                        id: scaleTxt
                        anchors.centerIn: parent
                        text: "Res: " + root.renderScaleLabel
                        color: root.isScaledDown ? root.accentColor : root.textSecondary
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: scaleMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.cycleRenderScale()
                    }

                    GlassTooltip {
                        text: "Internal GPU render scale (100% / 75% / 66% / 50%) - also sets YouTube Music video target resolution (" + root.targetVideoResLabel + ")"
                        hovered: scaleMouse.containsMouse && !scaleMouse.pressed
                    }
                }
            }

            // --------------------------------------------------------------
            // 4B. Layer, Video, Occlusion, Tier 2 GPU Toggles & Sync Offset
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 4

                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: layerTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    hovered: layerMouse.containsMouse
                    pressed: layerMouse.pressed

                    Text {
                        id: layerTxt
                        anchors.centerIn: parent
                        text: root.layerMode === "bottom" ? "Layer: Bottom" : "Layer: BG"
                        color: root.textSecondary
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: layerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setLayerMode(root.layerMode === "bottom" ? "background" : "bottom")
                    }

                    GlassTooltip {
                        text: "Bottom = visible above KDE Plasma wallpaper; BG = wlroots background layer"
                        hovered: layerMouse.containsMouse && !layerMouse.pressed
                    }
                }

                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: vidTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.videoEnabled
                    tintColor: root.videoEnabled ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: vidMouse.containsMouse
                    pressed: vidMouse.pressed

                    Text {
                        id: vidTxt
                        anchors.centerIn: parent
                        text: "Video"
                        color: root.videoEnabled ? root.accentColor : root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: vidMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setVideoEnabled(!root.videoEnabled)
                    }

                    GlassTooltip {
                        text: root.videoEnabled ? "Beatmap background video enabled (click to disable)" : "Beatmap background video disabled (click to enable)"
                        hovered: vidMouse.containsMouse && !vidMouse.pressed
                    }
                }

                // YouTube Music video wallpaper fallback (targets storyboard resolution!)
                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: ytmVidTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.ytmVideoWallpaper
                    tintColor: root.ytmVideoWallpaper ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: ytmVidMouse.containsMouse
                    pressed: ytmVidMouse.pressed

                    Text {
                        id: ytmVidTxt
                        anchors.centerIn: parent
                        text: "YTM Vid"
                        color: root.ytmVideoWallpaper ? root.accentColor : root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: ytmVidMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setYtmVideoWallpaper(!root.ytmVideoWallpaper)
                    }

                    GlassTooltip {
                        text: root.ytmVideoWallpaper
                              ? ("YouTube Music video wallpaper ON (targets " + root.targetVideoResLabel + " when no osu! storyboard matches)")
                              : "YouTube Music video wallpaper OFF (click to play YTM music videos as wallpaper)"
                        hovered: ytmVidMouse.containsMouse && !ytmVidMouse.pressed
                    }
                }

                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: occTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.pauseOnOccluded
                    tintColor: root.pauseOnOccluded ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: occMouse.containsMouse
                    pressed: occMouse.pressed

                    Text {
                        id: occTxt
                        anchors.centerIn: parent
                        text: "Auto-Pause"
                        color: root.pauseOnOccluded ? root.accentColor : root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: occMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setPauseOnOccluded(!root.pauseOnOccluded)
                    }

                    GlassTooltip {
                        text: "Pause wallpaper GPU rendering when windows cover this monitor (other screens unaffected)"
                        hovered: occMouse.containsMouse && !occMouse.pressed
                    }
                }

                // Tier 2: 2048x2048 GPU Texture Atlas toggle
                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: atlasTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.useAtlas
                    tintColor: root.useAtlas ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: atlasMouse.containsMouse
                    pressed: atlasMouse.pressed

                    Text {
                        id: atlasTxt
                        anchors.centerIn: parent
                        text: "Atlas"
                        color: root.useAtlas ? root.accentColor : root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: atlasMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setUseAtlas(!root.useAtlas)
                    }

                    GlassTooltip {
                        text: "Tier 2 GPU Texture Atlas: pack sprites <= 256px into a 2048x2048 sheet to cut draw calls"
                        hovered: atlasMouse.containsMouse && !atlasMouse.pressed
                    }
                }

                // Tier 2: Live partial-occlusion glScissor toggle
                GlassSurface {
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: scisTxt.implicitWidth + 10
                    radius: Math.min(11, 11 * root.innerScale)
                    variant: "button"
                    active: root.useScissor
                    tintColor: root.useScissor ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: scisMouse.containsMouse
                    pressed: scisMouse.pressed

                    Text {
                        id: scisTxt
                        anchors.centerIn: parent
                        text: "Scissor"
                        color: root.useScissor ? root.accentColor : root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                    }

                    MouseArea {
                        id: scisMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.setUseScissor(!root.useScissor)
                    }

                    GlassTooltip {
                        text: "Tier 2 Partial Scissor: skip shading pixels hidden behind non-maximized windows on this monitor"
                        hovered: scisMouse.containsMouse && !scisMouse.pressed
                    }
                }

                Item { Layout.fillWidth: true }

                // Sync offset nudge (-50ms / 0ms / +50ms)
                Row {
                    visible: root.isActive
                    spacing: 3

                    GlassSurface {
                        width: 22; height: 22; radius: 11
                        variant: "button"
                        hovered: offMinusMouse.containsMouse
                        pressed: offMinusMouse.pressed
                        Text { anchors.centerIn: parent; text: "-"; color: root.textPrimary; font.pixelSize: 11; font.bold: true }
                        MouseArea {
                            id: offMinusMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.svc) root.svc.nudgeSyncOffset(-50)
                        }
                        GlassTooltip { text: "Shift storyboard -50ms"; hovered: offMinusMouse.containsMouse && !offMinusMouse.pressed }
                    }

                    GlassSurface {
                        height: 22
                        width: offLbl.implicitWidth + 10
                        radius: 11
                        variant: "pill"
                        hovered: offResetMouse.containsMouse
                        Text {
                            id: offLbl
                            anchors.centerIn: parent
                            text: (root.syncOffsetMs >= 0 ? "+" : "") + root.syncOffsetMs + "ms"
                            color: root.textSecondary
                            font.pixelSize: 9
                            font.family: "monospace"
                        }
                        MouseArea {
                            id: offResetMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.svc) root.svc.resetSyncOffset()
                        }
                        GlassTooltip { text: "Click to reset sync offset to 0ms"; hovered: offResetMouse.containsMouse }
                    }

                    GlassSurface {
                        width: 22; height: 22; radius: 11
                        variant: "button"
                        hovered: offPlusMouse.containsMouse
                        pressed: offPlusMouse.pressed
                        Text { anchors.centerIn: parent; text: "+"; color: root.textPrimary; font.pixelSize: 11; font.bold: true }
                        MouseArea {
                            id: offPlusMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.svc) root.svc.nudgeSyncOffset(50)
                        }
                        GlassTooltip { text: "Shift storyboard +50ms"; hovered: offPlusMouse.containsMouse && !offPlusMouse.pressed }
                    }
                }
            }

            // --------------------------------------------------------------
            // 5. Library Toolbar (Search + Open Folder + Sync osu!lazer + Demo)
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                GlassSurface {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 28
                    radius: Math.min(10, 10 * root.innerScale)
                    variant: "input"
                    recessed: true

                    TextInput {
                        id: searchInput
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        verticalAlignment: TextInput.AlignVCenter
                        color: root.textPrimary
                        font.pixelSize: 11
                        clip: true
                        selectByMouse: true
                        onTextChanged: if (root.svc) root.svc.setSearchQuery(text)
                        onActiveFocusChanged: {
                            if (root.hasHost && WidgetHost.setKeyboardInteractive) {
                                WidgetHost.setKeyboardInteractive(activeFocus || offsetInput.activeFocus)
                            }
                        }

                        Text {
                            anchors.fill: parent
                            verticalAlignment: Text.AlignVCenter
                            text: "Search " + root.storyboardCount + " storyboard(s)..."
                            color: root.textMuted
                            font.pixelSize: 11
                            visible: searchInput.text.length === 0
                        }
                    }
                }

                // Open Storyboards Folder button (as requested!)
                GlassSurface {
                    Layout.preferredHeight: 28
                    Layout.preferredWidth: folderRow.implicitWidth + 14
                    radius: Math.min(10, 10 * root.innerScale)
                    variant: "button"
                    hovered: folderMouse.containsMouse
                    pressed: folderMouse.pressed

                    Row {
                        id: folderRow
                        anchors.centerIn: parent
                        spacing: 4
                        SvgIcon { name: "external_link"; size: 12; tint: root.accentColor; anchors.verticalCenter: parent.verticalCenter }
                        Text { text: "Folder"; color: root.textPrimary; font.pixelSize: 10; font.bold: true; anchors.verticalCenter: parent.verticalCenter }
                    }

                    MouseArea {
                        id: folderMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.openStoryboardsFolder()
                    }

                    GlassTooltip {
                        text: "Open Storyboards folder (" + root.customFolderPath + ") - drop .osz or beatmap folders here"
                        hovered: folderMouse.containsMouse && !folderMouse.pressed
                    }
                }

                // Sync osu!lazer client.realm button
                GlassSurface {
                    Layout.preferredHeight: 28
                    Layout.preferredWidth: lazerRow.implicitWidth + 14
                    radius: Math.min(10, 10 * root.innerScale)
                    variant: "button"
                    active: root.isScanning
                    tintColor: root.isScanning ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                    hovered: lazerMouse.containsMouse
                    pressed: lazerMouse.pressed

                    Row {
                        id: lazerRow
                        anchors.centerIn: parent
                        spacing: 4
                        SvgIcon { name: "refresh"; size: 12; tint: root.accentColor; anchors.verticalCenter: parent.verticalCenter }
                        Text {
                            text: root.isScanning ? "Syncing..." : "Sync Lazer"
                            color: root.textPrimary
                            font.pixelSize: 10
                            font.bold: true
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: lazerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.syncOsuLazer()
                    }

                    GlassTooltip {
                        text: root.lazerStatus.length > 0 ? root.lazerStatus : "Read beatmaps & storyboards directly from osu!lazer client.realm"
                        hovered: lazerMouse.containsMouse && !lazerMouse.pressed
                    }
                }

                // Instant Demo preview button
                GlassSurface {
                    Layout.preferredHeight: 28
                    Layout.preferredWidth: demoTxt.implicitWidth + 12
                    radius: Math.min(10, 10 * root.innerScale)
                    variant: "button"
                    hovered: demoMouse.containsMouse
                    pressed: demoMouse.pressed

                    Text {
                        id: demoTxt
                        anchors.centerIn: parent
                        text: "Demo"
                        color: root.textSecondary
                        font.pixelSize: 10
                        font.bold: true
                    }

                    MouseArea {
                        id: demoMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.playDemo()
                    }

                    GlassTooltip {
                        text: "Preview built-in cosmic osu! storyboard on your wallpaper"
                        hovered: demoMouse.containsMouse && !demoMouse.pressed
                    }
                }
            }

            // --------------------------------------------------------------
            // 6. Scrollable Storyboard Library List
            // --------------------------------------------------------------
            GlassSurface {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: Math.min(12, 12 * root.innerScale)
                variant: "card"

                ListView {
                    id: beatmapList
                    anchors.fill: parent
                    anchors.margins: 6
                    spacing: 4
                    clip: true
                    model: root.beatmapsModel

                    delegate: GlassSurface {
                        required property var modelData
                        readonly property bool isCurrent: root.activeEntryId === String(modelData.entryId || "")
                        width: beatmapList.width
                        height: 44
                        radius: Math.min(9, 9 * root.innerScale)
                        variant: "button"
                        active: isCurrent
                        tintColor: isCurrent ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: rowMouse.containsMouse
                        pressed: rowMouse.pressed

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            spacing: 8

                            Rectangle {
                                Layout.preferredWidth: 32
                                Layout.minimumWidth: 32
                                Layout.preferredHeight: 32
                                radius: Math.min(6, 6 * root.innerScale)
                                color: Qt.rgba(0.06, 0.08, 0.14, 0.7)
                                clip: true

                                Image {
                                    id: rowImg
                                    anchors.fill: parent
                                    source: String(modelData.backgroundUrl || "")
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true
                                    cache: true
                                    visible: source !== "" && status === Image.Ready
                                }

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "sparkle"
                                    size: 14
                                    tint: root.accentColor
                                    visible: !rowImg.visible
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1

                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.title || "Untitled")
                                    color: isCurrent ? root.accentColor : root.textPrimary
                                    font.pixelSize: 11
                                    font.bold: true
                                    elide: Text.ElideRight
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.artist || "Unknown") + (modelData.creator ? ("  -  " + modelData.creator) : "")
                                    color: root.textMuted
                                    font.pixelSize: 9
                                    elide: Text.ElideRight
                                }
                            }

                            GlassSurface {
                                visible: Boolean(modelData.isLinkedToCurrent) || Boolean(modelData.hasAnyLink)
                                Layout.preferredHeight: 18
                                Layout.preferredWidth: linkBadgeTxt.implicitWidth + 10
                                radius: 9
                                variant: "pill"
                                active: Boolean(modelData.isLinkedToCurrent)
                                tintColor: Boolean(modelData.isLinkedToCurrent) ? root.accentColor : Qt.rgba(0, 0, 0, 0)

                                Text {
                                    id: linkBadgeTxt
                                    anchors.centerIn: parent
                                    text: Boolean(modelData.isLinkedToCurrent)
                                          ? (Number(modelData.savedOffsetMs || 0) !== 0
                                             ? ("LINKED " + root.formatSignedMs(modelData.savedOffsetMs))
                                             : "LINKED")
                                          : "LINK"
                                    color: Boolean(modelData.isLinkedToCurrent) ? root.accentColor : root.textMuted
                                    font.pixelSize: 8
                                    font.bold: true
                                }
                            }

                            GlassSurface {
                                Layout.preferredHeight: 18
                                Layout.preferredWidth: Math.max(36, srcPillTxt.implicitWidth + 10)
                                Layout.minimumWidth: 36
                                radius: 9
                                variant: "pill"

                                Text {
                                    id: srcPillTxt
                                    anchors.centerIn: parent
                                    text: root.sourceTag(String(modelData.source || "folder"))
                                    color: root.textSecondary
                                    font.pixelSize: 8
                                    font.bold: true
                                }
                            }
                        }

                        MouseArea {
                            id: rowMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            acceptedButtons: Qt.LeftButton | Qt.RightButton
                            cursorShape: Qt.PointingHandCursor
                            onClicked: function(mouse) {
                                if (mouse.button === Qt.RightButton) {
                                    root.openLinkMenu(modelData)
                                } else if (root.svc) {
                                    root.svc.playEntry(String(modelData.entryId || ""))
                                }
                            }
                        }
                    }
                }

                Column {
                    anchors.centerIn: parent
                    width: parent.width - 36
                    spacing: 4
                    visible: root.beatmapsModel.length === 0

                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: root.isScanning ? "Scanning beatmaps..." : "No storyboards indexed yet"
                        color: root.textSecondary
                        font.pixelSize: 12
                        font.bold: true
                    }

                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: "Click Sync Lazer to import from osu!lazer, click Folder to drop .osz / beatmap folders, or click Demo to preview."
                        color: root.textMuted
                        font.pixelSize: 10
                    }
                }
            }

            // --------------------------------------------------------------
            // 7. Compact Footer Status Line
            // --------------------------------------------------------------
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                Text {
                    Layout.fillWidth: true
                    text: root.statusMessage === "Ready" ? "Right-click any storyboard to link & retime" : root.statusMessage
                    color: root.textMuted
                    font.pixelSize: 9
                    elide: Text.ElideRight
                }

                Text {
                    text: root.lazerStatus
                    color: root.textMuted
                    font.pixelSize: 9
                    elide: Text.ElideRight
                    Layout.maximumWidth: 210
                }
            }
        }

        // ------------------------------------------------------------------
        // 8. In-Widget Right-Click Overlay: Manual Link & Retime to Current Media
        // ------------------------------------------------------------------
        Rectangle {
            id: linkBackdrop
            anchors.fill: parent
            z: 50
            visible: root.linkModalOpen
            radius: glassPanel.cornerRadius
            color: root.isLightMode ? Qt.rgba(0.92, 0.94, 0.98, 0.72) : Qt.rgba(0.03, 0.05, 0.09, 0.76)

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                onClicked: root.closeLinkMenu()
            }

            GlassSurface {
                id: linkCard
                anchors.centerIn: parent
                width: parent.width - 28
                height: linkCol.implicitHeight + 24
                radius: Math.min(16, 16 * root.innerScale)
                variant: "card"
                active: root.linkIsLinkedToCurrent
                tintColor: root.linkIsLinkedToCurrent ? root.accentColor : Qt.rgba(0, 0, 0, 0)

                // Absorb clicks inside the card so backdrop click-to-close only triggers outside
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    onClicked: {}
                }

                ColumnLayout {
                    id: linkCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 9

                    // Title bar
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        SvgIcon {
                            Layout.preferredWidth: 14
                            Layout.preferredHeight: 14
                            name: "clock_schedule"
                            size: 14
                            tint: root.accentColor
                        }

                        Text {
                            Layout.fillWidth: true
                            text: "Link & Retime to Current Media"
                            color: root.textPrimary
                            font.pixelSize: 12
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        GlassSurface {
                            Layout.preferredWidth: 22
                            Layout.preferredHeight: 22
                            radius: 11
                            variant: "button"
                            hovered: closeLinkMouse.containsMouse
                            pressed: closeLinkMouse.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "close"
                                size: 11
                                tint: root.textSecondary
                            }

                            MouseArea {
                                id: closeLinkMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.closeLinkMenu()
                            }
                        }
                    }

                    // Selected storyboard summary
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1

                        Text {
                            Layout.fillWidth: true
                            text: root.linkEntryTitle
                            color: root.accentColor
                            font.pixelSize: 12
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.linkEntryArtist
                            color: root.textSecondary
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                    }

                    // Current media target readout
                    GlassSurface {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 30
                        radius: Math.min(10, 10 * root.innerScale)
                        variant: "pill"
                        active: root.canLinkCurrentMedia
                        tintColor: root.linkIsLinkedToCurrent ? root.accentColor : Qt.rgba(0, 0, 0, 0)

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 6

                            SvgIcon {
                                Layout.preferredWidth: 12
                                Layout.preferredHeight: 12
                                name: root.linkIsLinkedToCurrent ? "check" : "headphones"
                                size: 12
                                tint: root.canLinkCurrentMedia ? root.accentColor : root.textMuted
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.canLinkCurrentMedia
                                      ? ((root.linkIsLinkedToCurrent ? "Linked: " : "Target: ") + root.currentMediaLabel)
                                      : "No active media detected (start a track first)"
                                color: root.canLinkCurrentMedia ? root.textPrimary : root.textMuted
                                font.pixelSize: 10
                                font.bold: root.linkIsLinkedToCurrent
                                elide: Text.ElideRight
                            }
                        }
                    }

                    // Timing offset controls (live preview when active!)
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Text {
                                text: "Sync Offset:"
                                color: root.textSecondary
                                font.pixelSize: 10
                                font.bold: true
                            }

                            GlassSurface {
                                Layout.preferredWidth: 92
                                Layout.preferredHeight: 24
                                radius: Math.min(8, 8 * root.innerScale)
                                variant: "input"
                                recessed: true

                                TextInput {
                                    id: offsetInput
                                    anchors.fill: parent
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    verticalAlignment: TextInput.AlignVCenter
                                    horizontalAlignment: TextInput.AlignHCenter
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                    font.family: "monospace"
                                    selectByMouse: true
                                    text: "0"
                                    onAccepted: root.commitOffsetInput()
                                    onEditingFinished: root.commitOffsetInput()
                                    onActiveFocusChanged: {
                                        if (root.hasHost && WidgetHost.setKeyboardInteractive) {
                                            WidgetHost.setKeyboardInteractive(activeFocus || searchInput.activeFocus)
                                        }
                                    }
                                }
                            }

                            Text {
                                text: "ms"
                                color: root.textMuted
                                font.pixelSize: 10
                                font.family: "monospace"
                            }

                            Item { Layout.fillWidth: true }

                            GlassSurface {
                                Layout.preferredHeight: 22
                                Layout.preferredWidth: resetOffRow.implicitWidth + 12
                                radius: 11
                                variant: "button"
                                hovered: resetOffMouse.containsMouse
                                pressed: resetOffMouse.pressed

                                Row {
                                    id: resetOffRow
                                    anchors.centerIn: parent
                                    spacing: 4
                                    SvgIcon { name: "reset"; size: 10; tint: root.textSecondary; anchors.verticalCenter: parent.verticalCenter }
                                    Text { text: "0ms"; color: root.textSecondary; font.pixelSize: 9; font.bold: true; anchors.verticalCenter: parent.verticalCenter }
                                }

                                MouseArea {
                                    id: resetOffMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.applyLinkOffset(0)
                                }
                            }
                        }

                        // Coarse & fine retime nudge strip
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            Repeater {
                                model: [
                                    { label: "-1s", delta: -1000 },
                                    { label: "-250", delta: -250 },
                                    { label: "-50", delta: -50 },
                                    { label: "-10", delta: -10 },
                                    { label: "+10", delta: 10 },
                                    { label: "+50", delta: 50 },
                                    { label: "+250", delta: 250 },
                                    { label: "+1s", delta: 1000 }
                                ]
                                delegate: GlassSurface {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 22
                                    radius: Math.min(8, 8 * root.innerScale)
                                    variant: "button"
                                    hovered: nudgeMouse.containsMouse
                                    pressed: nudgeMouse.pressed

                                    Text {
                                        anchors.centerIn: parent
                                        text: modelData.label
                                        color: modelData.delta < 0 ? root.textSecondary : root.textPrimary
                                        font.pixelSize: 9
                                        font.family: "monospace"
                                        font.bold: true
                                    }

                                    MouseArea {
                                        id: nudgeMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.nudgeLinkOffset(modelData.delta)
                                    }
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: "Tip: Link & Play first, then tap nudge buttons to align the storyboard live (+ advances storyboard, - delays it)."
                            color: root.textMuted
                            font.pixelSize: 9
                            wrapMode: Text.WordWrap
                        }
                    }

                    // Action buttons
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        GlassSurface {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 28
                            radius: Math.min(10, 10 * root.innerScale)
                            variant: "button"
                            active: root.canLinkCurrentMedia
                            tintColor: root.canLinkCurrentMedia ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                            opacity: root.canLinkCurrentMedia ? 1.0 : 0.45
                            hovered: linkConfirmMouse.containsMouse && root.canLinkCurrentMedia
                            pressed: linkConfirmMouse.pressed && root.canLinkCurrentMedia

                            Row {
                                anchors.centerIn: parent
                                spacing: 5
                                SvgIcon {
                                    name: root.linkIsLinkedToCurrent ? "check" : "play"
                                    size: 12
                                    tint: root.canLinkCurrentMedia ? root.accentColor : root.textMuted
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                                Text {
                                    text: root.linkIsLinkedToCurrent ? "Update Link & Sync" : "Link & Play Now"
                                    color: root.canLinkCurrentMedia ? root.accentColor : root.textMuted
                                    font.pixelSize: 10
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }

                            MouseArea {
                                id: linkConfirmMouse
                                anchors.fill: parent
                                enabled: root.canLinkCurrentMedia
                                hoverEnabled: true
                                cursorShape: root.canLinkCurrentMedia ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: root.confirmLinkToCurrent()
                            }
                        }

                        GlassSurface {
                            visible: root.linkIsLinkedToCurrent || root.linkTracksCount > 0
                            Layout.preferredHeight: 28
                            Layout.preferredWidth: unlinkRow.implicitWidth + 14
                            radius: Math.min(10, 10 * root.innerScale)
                            variant: "button"
                            hovered: unlinkMouse.containsMouse
                            pressed: unlinkMouse.pressed

                            Row {
                                id: unlinkRow
                                anchors.centerIn: parent
                                spacing: 4
                                SvgIcon { name: "trash"; size: 11; tint: "#F87171"; anchors.verticalCenter: parent.verticalCenter }
                                Text {
                                    text: "Unlink"
                                    color: "#F87171"
                                    font.pixelSize: 10
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }

                            MouseArea {
                                id: unlinkMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svc && root.linkEntryId.length > 0) {
                                        root.svc.unlinkEntry(root.linkEntryId, root.linkIsLinkedToCurrent)
                                        root.linkIsLinkedToCurrent = false
                                        root.linkTracksCount = Math.max(0, root.linkTracksCount - 1)
                                    }
                                }
                            }
                        }

                        GlassSurface {
                            Layout.preferredHeight: 28
                            Layout.preferredWidth: doneLinkTxt.implicitWidth + 16
                            radius: Math.min(10, 10 * root.innerScale)
                            variant: "button"
                            hovered: doneLinkMouse.containsMouse
                            pressed: doneLinkMouse.pressed

                            Text {
                                id: doneLinkTxt
                                anchors.centerIn: parent
                                text: "Done"
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                            }

                            MouseArea {
                                id: doneLinkMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.closeLinkMenu()
                            }
                        }
                    }
                }
            }
        }
    }
}
