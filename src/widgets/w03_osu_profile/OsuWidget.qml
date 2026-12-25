// Widget 03: Your osu! Profile (W1 620x360, W1c 418x116, Hover-Right Mitosis W2 360x360)
// Pure Vector SVG icons via SvgIcon + Argon SVG grade badges (zero special Unicode glyphs).
import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    implicitWidth: 996
    implicitHeight: 360
    width: 996
    height: 360

    readonly property bool svcAvailable: (typeof OsuService !== "undefined" && OsuService !== null)
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color rawAccentColor: svcAvailable
                                            ? OsuService.accentColor
                                            : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                               ? ThemeTokens.accentColor
                                               : "#ff66aa")
    readonly property color accentColor: (isLightMode && typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptColorForLightMode)
                                         ? WidgetHost.adaptColorForLightMode(rawAccentColor)
                                         : rawAccentColor
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property bool hasCustomHue: svcAvailable ? Boolean(OsuService.hasCustomHue) : false
    readonly property real innerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                             ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                             : 1.0

    readonly property bool isCompact: svcAvailable ? Boolean(OsuService.isCompact) : false
    readonly property bool w2Open: svcAvailable ? Boolean(OsuService.w2Open) : false
    readonly property bool setupRequired: svcAvailable ? Boolean(OsuService.setupRequired) : true
    readonly property string status: svcAvailable ? String(OsuService.status) : "SETUP_REQUIRED"
    readonly property string statusMessage: svcAvailable ? String(OsuService.statusMessage) : ""
    readonly property string playsTab: svcAvailable ? String(OsuService.playsTab) : "top"

    readonly property string username: svcAvailable ? String(OsuService.username) : "osu! Player"
    readonly property string avatarUrl: svcAvailable ? String(OsuService.avatarUrl) : ""
    readonly property string countryCode: svcAvailable ? String(OsuService.countryCode) : ""
    readonly property string countryName: svcAvailable ? String(OsuService.countryName) : ""
    readonly property string countryFlagUrl: svcAvailable ? String(OsuService.countryFlagUrl) : ""
    readonly property int teamId: svcAvailable ? Number(OsuService.teamId) : 0
    readonly property string teamName: svcAvailable ? String(OsuService.teamName) : ""
    readonly property string teamShortName: svcAvailable ? String(OsuService.teamShortName) : ""
    readonly property string teamFlagUrl: svcAvailable ? String(OsuService.teamFlagUrl) : ""

    readonly property string globalRankText: svcAvailable ? String(OsuService.globalRankText) : "#--"
    readonly property string countryRankText: svcAvailable ? String(OsuService.countryRankText) : "#--"
    readonly property string ppText: svcAvailable ? String(OsuService.ppText) : "0 pp"
    readonly property string accuracyText: svcAvailable ? String(OsuService.accuracyText) : "0.00%"
    readonly property string maxComboText: svcAvailable ? String(OsuService.maxComboText) : "0x"
    readonly property string playtimeText: svcAvailable ? String(OsuService.playtimeText) : "0h"
    readonly property int medalsCount: svcAvailable ? Number(OsuService.medalsCount) : 0
    readonly property int firstRanksCount: svcAvailable ? Number(OsuService.firstRanksCount) : 0
    readonly property string bestPlayPpText: svcAvailable ? String(OsuService.bestPlayPpText) : "0 pp"
    readonly property int levelCurrent: svcAvailable ? Number(OsuService.levelCurrent) : 0
    readonly property int levelProgress: svcAvailable ? Number(OsuService.levelProgress) : 0

    readonly property int gradeXH: svcAvailable ? Number(OsuService.gradeXH) : 0
    readonly property int gradeX: svcAvailable ? Number(OsuService.gradeX) : 0
    readonly property int gradeSH: svcAvailable ? Number(OsuService.gradeSH) : 0
    readonly property int gradeS: svcAvailable ? Number(OsuService.gradeS) : 0
    readonly property int gradeA: svcAvailable ? Number(OsuService.gradeA) : 0

    readonly property var rankHistory: svcAvailable ? OsuService.rankHistory : []
    readonly property var radarPoints: svcAvailable ? OsuService.radarPoints : []
    readonly property var archetypes: svcAvailable ? OsuService.archetypes : []
    readonly property var archetypePills: svcAvailable ? OsuService.archetypePills : []
    readonly property var topPlays: svcAvailable ? OsuService.topPlays : []
    readonly property var recentPlays: svcAvailable ? OsuService.recentPlays : []
    readonly property var activePlays: (playsTab === "recent") ? recentPlays : topPlays
    readonly property var selectedStatsPlay: svcAvailable ? OsuService.selectedStatsPlay : ({})
    readonly property int statsPlayIndex: svcAvailable ? Number(OsuService.statsPlayIndex) : 0
    readonly property int statsPlayCount: svcAvailable ? Number(OsuService.statsPlayCount) : 0

    function formatScoreNumber(val) {
        var n = Math.round(Number(val || 0))
        return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",")
    }

    readonly property int playingBeatmapsetId: svcAvailable ? Number(OsuService.playingBeatmapsetId) : 0
    readonly property bool isPlayingPreview: svcAvailable ? Boolean(OsuService.isPlayingPreview) : false

    readonly property string watermarkSource: (typeof AppPaths !== "undefined" && AppPaths)
                                            ? ("file://" + AppPaths.brandingDir + "/osu!std_logo.png")
                                            : "../../../assets/branding/osu!std_logo.png"

    readonly property var defaultPagerSlots: [
        { widget_id: "02_anime_planning", active: false, has_pulse: false, urgent: false },
        { widget_id: "03_osu_profile", active: true, has_pulse: false, urgent: false },
        { widget_id: "04_steam_releases", active: false, has_pulse: false, urgent: false },
        { widget_id: "08_mailbox_notifications", active: false, has_pulse: false, urgent: false }
    ]
    readonly property var pagerSlots: (svcAvailable && OsuService.pagerSlots && OsuService.pagerSlots.length > 0)
                                      ? OsuService.pagerSlots
                                      : defaultPagerSlots

    property bool _pinnedW2: false

    function gradeBadgeSource(grade) {
        var g = String(grade || "A").trim().toUpperCase()
        var mapped = "A"
        if (g === "XH" || g === "SSH") mapped = "XH"
        else if (g === "X" || g === "SS") mapped = "X"
        else if (g === "SH") mapped = "SH"
        else if (g === "S") mapped = "S"
        else if (g === "A") mapped = "A"
        else if (g === "B") mapped = "B"
        else if (g === "C") mapped = "C"
        else if (g === "D") mapped = "D"
        else if (g === "F") mapped = "F"
        return (typeof AppPaths !== "undefined" && AppPaths)
               ? ("file://" + AppPaths.iconsDir + "/osu_grades/" + mapped + ".svg")
               : ("../../../assets/icons/osu_grades/" + mapped + ".svg")
    }

    function formatGradeCount(count) {
        var n = Number(count || 0)
        if (n >= 10000) {
            return (n / 1000.0).toFixed(1) + "k"
        }
        return String(n)
    }

    function formatPlayMods(mods) {
        if (!mods || mods.length === 0) {
            return ""
        }
        return " +" + mods.join("")
    }

    function setMitosisOpen(openState) {
        if (root.isCompact) {
            openState = false
        }
        if (root.svcAvailable) {
            OsuService.setW2Open(openState)
        }
    }

    function updateHoverMitosis() {
        if (root.isCompact) {
            return
        }
        var hovering = w1Hover.hovered || gapHover.hovered || w2Hover.hovered
        if (hovering) {
            hoverCloseTimer.stop()
            if (!root.w2Open) {
                root.setMitosisOpen(true)
            }
        } else if (!root._pinnedW2 && root.w2Open) {
            hoverCloseTimer.restart()
        }
    }

    function repaintAllCanvases() {
        rankSparkline.requestPaint()
        levelHexCanvas.requestPaint()
        skillsRadarCanvas.requestPaint()
    }

    Timer {
        id: hoverCloseTimer
        interval: 150
        repeat: false
        onTriggered: {
            var hovering = w1Hover.hovered || gapHover.hovered || w2Hover.hovered
            if (!hovering && !root._pinnedW2 && root.w2Open) {
                root.setMitosisOpen(false)
            }
        }
    }

    onRankHistoryChanged: rankSparkline.requestPaint()
    onRadarPointsChanged: skillsRadarCanvas.requestPaint()
    onLevelCurrentChanged: levelHexCanvas.requestPaint()
    onIsLightModeChanged: repaintAllCanvases()
    onAccentColorChanged: repaintAllCanvases()
    onSetupRequiredChanged: {
        if (!setupRequired) {
            repaintAllCanvases()
        }
    }
    onIsCompactChanged: {
        if (isCompact) {
            root._pinnedW2 = false
            hoverCloseTimer.stop()
        } else {
            repaintAllCanvases()
        }
    }

    // Reusable GPU-masked rounded image (fixes sharp square corners over rounded borders)
    component RoundedAvatarImage: Item {
        id: rImg
        property string imageSource: ""
        property real cornerRadius: 14
        readonly property real effectiveCornerRadius: Math.max(0.0, Math.min(cornerRadius * root.innerRadiusScale, Math.min(width, height) * 0.5))
        property color frameColor: root.accentColor
        property real frameWidth: 2
        property string fallbackIcon: "star"
        property string fallbackText: ""

        Rectangle {
            anchors.fill: parent
            radius: rImg.effectiveCornerRadius
            color: Qt.rgba(0.08, 0.09, 0.14, 0.65)
        }

        Rectangle {
            id: imgMask
            anchors.fill: parent
            radius: rImg.effectiveCornerRadius
            visible: false
            layer.enabled: true
        }

        Image {
            id: rawImg
            anchors.fill: parent
            source: rImg.imageSource
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            smooth: true
            mipmap: true
            visible: false
        }

        MultiEffect {
            anchors.fill: parent
            source: rawImg
            maskEnabled: true
            maskSource: imgMask
            visible: rImg.imageSource.length > 0 && rawImg.status === Image.Ready
        }

        SvgIcon {
            anchors.centerIn: parent
            name: rImg.fallbackIcon
            size: Math.min(26, Math.round(Math.min(parent.width, parent.height) * 0.36))
            tint: root.accentColor
            visible: rImg.fallbackText.length === 0 && (rImg.imageSource.length === 0 || rawImg.status !== Image.Ready)
        }

        Text {
            anchors.centerIn: parent
            text: rImg.fallbackText
            color: root.textPrimary
            font.pixelSize: 8
            font.bold: true
            visible: rImg.fallbackText.length > 0 && (rImg.imageSource.length === 0 || rawImg.status !== Image.Ready)
        }

        // Crisp rounded border rendered cleanly above the masked image
        Rectangle {
            anchors.fill: parent
            radius: rImg.effectiveCornerRadius
            color: "transparent"
            border.width: rImg.frameWidth
            border.color: rImg.frameColor
        }
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_left"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1X: alignRight ? 376 : (alignCenterX ? Math.round(188 * (1.0 - glassPanel.mitosisProgress)) : 0)
    readonly property int w1cX: alignRight ? 578 : (alignCenterX ? 289 : 0)
    readonly property int w1cY: alignBottom ? 244 : (alignCenterY ? 122 : 0)
    readonly property int w2X: alignRight ? 0 : (w1X + 636)

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "03_osu_profile"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.w2Open) ? 1.0 : 0.0
        primaryRect: root.isCompact ? Qt.rect(root.w1cX, root.w1cY, 418, 116) : Qt.rect(root.w1X, 0, 620, 360)
        childRect2: (!root.isCompact && root.w2Open) ? Qt.rect(root.w2X, 0, 360, 360) : Qt.rect(0, 0, 0, 0)

        // =====================================================================
        // W1: Expanded Wallpaper Mode (620 x 360, R = 25px)
        // Exact pixel-locked zone geometry so no section ever collapses or clips
        // =====================================================================
        Item {
            id: w1Panel
            x: root.w1X
            y: 0
            width: 620
            height: 360
            visible: !root.isCompact

            HoverHandler {
                id: w1Hover
                onHoveredChanged: root.updateHoverMitosis()
            }

            // -----------------------------------------------------------------
            // Top Utility Strip (x=16, y=12, w=588, h=22)
            // -----------------------------------------------------------------
            Item {
                id: headerBar
                x: 16
                y: 12
                width: 588
                height: 22

                TopLeftSlotPager {
                    id: slotPager
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    slots: root.pagerSlots
                    accentColor: root.accentColor
                    onSlotSelected: function(widgetId) {
                        if (root.svcAvailable) {
                            OsuService.selectSlot(widgetId)
                        }
                    }
                    onCycleRequested: function(delta) {
                        if (root.svcAvailable) {
                            OsuService.cycleSlot(delta)
                        }
                    }
                }

                Row {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6

                    // Refresh button
                    GlassSurface {
                        width: 22
                        height: 22
                        radius: 11
                        variant: "button"
                        hovered: refreshArea.containsMouse
                        pressed: refreshArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 12
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: refreshArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    OsuService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh osu! profile & scores"
                            hovered: refreshArea.containsMouse && !refreshArea.pressed
                            preferBelow: true
                        }
                    }

                    // External profile button
                    GlassSurface {
                        width: 22
                        height: 22
                        radius: 11
                        variant: "button"
                        hovered: extProfileArea.containsMouse
                        pressed: extProfileArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "external_link"
                            size: 12
                            tint: "#E2E8F0"
                        }

                        GlassTooltip {
                            text: "Open osu! profile in browser"
                            hovered: extProfileArea.containsMouse && !extProfileArea.pressed
                            preferBelow: true
                        }

                        MouseArea {
                            id: extProfileArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    OsuService.openProfile()
                                }
                            }
                        }
                    }

                    // Toggle/Pin W2 Top & Recent Plays drawer
                    GlassSurface {
                        width: 42
                        height: 22
                        radius: 11
                        variant: "pill"
                        active: root.w2Open
                        hovered: osuExpandMouse.containsMouse
                        pressed: osuExpandMouse.pressed

                        Row {
                            anchors.centerIn: parent
                            spacing: 4

                            SvgIcon {
                                name: "headphones"
                                size: 11
                                tint: root.w2Open ? "#FFFFFF" : "#E2E8F0"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            SvgIcon {
                                name: "chevron_right"
                                size: 11
                                tint: root.w2Open ? "#FFFFFF" : "#CBD5E1"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        MouseArea {
                            id: osuExpandMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root._pinnedW2 = !root.w2Open
                                root.setMitosisOpen(!root.w2Open)
                            }
                        }
                        GlassTooltip {
                            text: root.w2Open ? "Collapse scores drawer" : "Expand top & recent scores drawer"
                            hovered: osuExpandMouse.containsMouse && !osuExpandMouse.pressed
                            preferBelow: true
                        }
                    }
                }
            }

            // -----------------------------------------------------------------
            // Setup Required state inside W1 (x=16, y=42, w=588, h=302)
            // -----------------------------------------------------------------
            GlassSurface {
                x: 16
                y: 42
                width: 588
                height: 302
                visible: root.setupRequired
                radius: 16
                variant: "card"

                Image {
                    anchors.centerIn: parent
                    width: 132
                    height: 132
                    source: root.watermarkSource
                    fillMode: Image.PreserveAspectFit
                    opacity: 0.14
                }

                Column {
                    anchors.centerIn: parent
                    width: parent.width - 56
                    spacing: 8

                    GlassSurface {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: 42
                        height: 42
                        radius: 21
                        variant: "button"
                        active: true

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "lock_vault"
                            size: 20
                            tint: "#FFFFFF"
                        }
                    }

                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: "osu! API v2 Setup Required"
                        color: root.textPrimary
                        font.pixelSize: 15
                        font.bold: true
                    }

                    Text {
                        width: parent.width
                        text: "Store client_id, client_secret & username in KWallet (smart-widgets:osu) via Settings."
                        color: root.textSecondary
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignHCenter
                    }
                }
            }

            // -----------------------------------------------------------------
            // Main Profile Canvas (visible when configured, x=16, y=40, w=588, h=306)
            // -----------------------------------------------------------------
            Item {
                id: profileBody
                x: 16
                y: 40
                width: 588
                height: 306
                visible: !root.setupRequired

                // =============================================================
                // Z1: Identity Block (x=0, y=0, w=276, h=96)
                // Clickable Avatar & Username -> Profile
                // Clickable Country Flag & Name -> Country Leaderboard
                // Clickable Team Flag & Name -> Team Page
                // =============================================================
                Item {
                    id: z1Identity
                    x: 0
                    y: 0
                    width: 276
                    height: 96

                    RoundedAvatarImage {
                        id: mainAvatar
                        x: 0
                        y: 6
                        width: 84
                        height: 84
                        cornerRadius: 16
                        imageSource: root.avatarUrl
                        frameColor: avatarClickArea.containsMouse ? "#FFFFFF" : root.accentColor
                        frameWidth: 2
                        fallbackIcon: "star"

                        MouseArea {
                            id: avatarClickArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    OsuService.openProfile()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Open " + root.username + "'s osu! profile"
                            hovered: avatarClickArea.containsMouse && !avatarClickArea.pressed
                            preferBelow: true
                        }
                    }

                    Column {
                        x: 96
                        anchors.verticalCenter: mainAvatar.verticalCenter
                        width: 180
                        spacing: 3

                        // Clickable Username -> Player Profile
                        Item {
                            width: parent.width
                            height: 21

                            Text {
                                anchors.fill: parent
                                verticalAlignment: Text.AlignVCenter
                                text: root.username
                                color: userClickArea.containsMouse ? root.accentColor : root.textPrimary
                                font.pixelSize: 17
                                font.bold: true
                                font.underline: userClickArea.containsMouse
                                elide: Text.ElideRight
                            }

                            MouseArea {
                                id: userClickArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        OsuService.openProfile()
                                    }
                                }
                            }
                        }

                        // Clickable Country Flag + Country Name -> Country Leaderboard
                        Rectangle {
                            width: parent.width
                            height: 19
                            radius: Math.min(5 * root.innerRadiusScale, 9)
                            color: countryClickArea.containsMouse ? Qt.rgba(1.0, 1.0, 1.0, 0.10) : "transparent"
                            visible: root.countryCode.length > 0 || root.countryName.length > 0

                            RoundedAvatarImage {
                                id: countryFlagImg
                                x: 1
                                anchors.verticalCenter: parent.verticalCenter
                                width: 25
                                height: 16
                                cornerRadius: 3
                                imageSource: root.countryFlagUrl
                                frameColor: Qt.rgba(1.0, 1.0, 1.0, 0.25)
                                frameWidth: 1
                                fallbackText: root.countryCode.length > 0 ? root.countryCode : "--"
                            }

                            Text {
                                x: 32
                                width: parent.width - 34
                                anchors.verticalCenter: parent.verticalCenter
                                text: root.countryName.length > 0 ? root.countryName : root.countryCode
                                color: countryClickArea.containsMouse ? root.textPrimary : root.textSecondary
                                font.pixelSize: 11
                                font.underline: countryClickArea.containsMouse
                                elide: Text.ElideRight
                            }

                            MouseArea {
                                id: countryClickArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        OsuService.openCountryLeaderboard()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: "Open country rankings leaderboard"
                                hovered: countryClickArea.containsMouse && !countryClickArea.pressed
                                preferBelow: true
                            }
                        }

                        // Clickable Team Flag + Team Name directly below Country Flag -> Team Page
                        Rectangle {
                            width: parent.width
                            height: 19
                            radius: Math.min(5 * root.innerRadiusScale, 9)
                            color: teamClickArea.containsMouse ? Qt.rgba(1.0, 1.0, 1.0, 0.10) : "transparent"
                            visible: root.teamName.length > 0 || root.teamFlagUrl.length > 0 || root.teamShortName.length > 0

                            RoundedAvatarImage {
                                x: 1
                                anchors.verticalCenter: parent.verticalCenter
                                width: 25
                                height: 16
                                cornerRadius: 3
                                imageSource: root.teamFlagUrl
                                frameColor: Qt.rgba(1.0, 1.0, 1.0, 0.22)
                                frameWidth: 1
                                fallbackText: root.teamShortName.length > 0 ? root.teamShortName : "TM"
                            }

                            Text {
                                x: 32
                                width: parent.width - 34
                                anchors.verticalCenter: parent.verticalCenter
                                text: root.teamName.length > 0 ? root.teamName : root.teamShortName
                                color: teamClickArea.containsMouse ? root.textPrimary : root.textSecondary
                                font.pixelSize: 11
                                font.bold: true
                                font.underline: teamClickArea.containsMouse
                                elide: Text.ElideRight
                            }

                            MouseArea {
                                id: teamClickArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        OsuService.openTeam()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: "Open osu! team page"
                                hovered: teamClickArea.containsMouse && !teamClickArea.pressed
                                preferBelow: true
                            }
                        }

                        // osu!skills profile skill pills directly below Team (unclipped so outer dual shadows stay soft)
                        Row {
                            id: skillPillsRow
                            width: parent.width
                            height: 18
                            spacing: 6
                            visible: root.archetypePills && root.archetypePills.length > 0

                            Repeater {
                                model: root.archetypePills ? root.archetypePills.slice(0, 3) : []

                                GlassSurface {
                                    readonly property int pillCount: Math.max(1, Math.min(3, root.archetypePills ? root.archetypePills.length : 1))
                                    readonly property real maxPillW: Math.max(44, Math.floor((skillPillsRow.width - (pillCount - 1) * skillPillsRow.spacing) / pillCount))
                                    property color pillTint: (modelData && modelData.color && String(modelData.color).length > 0)
                                                             ? String(modelData.color)
                                                             : root.accentColor
                                    height: 18
                                    width: Math.min(maxPillW, Math.max(40, skillPillTxt.implicitWidth + 14))
                                    radius: 9
                                    variant: "pill"
                                    active: true
                                    tintColor: pillTint
                                    tintStrength: 2.1
                                    hovered: pillMouse.containsMouse
                                    pressed: pillMouse.pressed

                                    Text {
                                        id: skillPillTxt
                                        anchors.centerIn: parent
                                        width: parent.width - 10
                                        horizontalAlignment: Text.AlignHCenter
                                        text: (modelData && modelData.name) ? String(modelData.name) : String(modelData)
                                        color: root.textPrimary
                                        style: Text.Raised
                                        styleColor: Qt.rgba(0.0, 0.0, 0.0, 0.45)
                                        font.pixelSize: 9
                                        font.bold: true
                                        elide: Text.ElideRight
                                    }

                                    MouseArea {
                                        id: pillMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                OsuService.openOsuSkills()
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Open osu!skills profile breakdown"
                                        hovered: pillMouse.containsMouse && !pillMouse.pressed
                                        preferBelow: true
                                    }
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // Z2: 90-Day Rank Graph (x=286, y=0, w=302, h=96)
                // =============================================================
                GlassSurface {
                    id: z2RankGraph
                    x: 286
                    y: 0
                    width: 302
                    height: 96
                    radius: 14
                    variant: "card"

                    // Z2 Header label
                    Text {
                        x: 10
                        y: 7
                        text: "90-DAY RANK GRAPH"
                        color: root.textMuted
                        font.pixelSize: 9
                        font.bold: true
                        font.letterSpacing: 0.4
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 10
                        y: 7
                        text: root.hasCustomHue ? "CUSTOM HUE" : "GTK PALETTE"
                        color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.90)
                        font.pixelSize: 8
                        font.bold: true
                    }

                    // 90-Day Rank Polyline Canvas (full graph area)
                    Canvas {
                        id: rankSparkline
                        x: 8
                        y: 22
                        width: 286
                        height: 66
                        onWidthChanged: requestPaint()
                        onHeightChanged: requestPaint()
                        onVisibleChanged: if (visible) requestPaint()
                        onPaint: {
                            var ctx = getContext("2d")
                            ctx.reset()
                            var hist = root.rankHistory
                            if (!hist || hist.length < 2) {
                                ctx.strokeStyle = "rgba(255, 255, 255, 0.22)"
                                ctx.lineWidth = 1.5
                                ctx.beginPath()
                                ctx.moveTo(4, height * 0.5)
                                ctx.lineTo(width - 4, height * 0.5)
                                ctx.stroke()
                                return
                            }
                            var minR = Number(hist[0])
                            var maxR = Number(hist[0])
                            for (var i = 1; i < hist.length; i++) {
                                var v = Number(hist[i])
                                if (v < minR) minR = v
                                if (v > maxR) maxR = v
                            }
                            var span = Math.max(1, maxR - minR)
                            var padX = 5
                            var padY = 6
                            var drawW = Math.max(1, width - padX * 2)
                            var drawH = Math.max(1, height - padY * 2)

                            // Soft area fill under polyline
                            var grad = ctx.createLinearGradient(0, padY, 0, height)
                            grad.addColorStop(0.0, Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.30).toString())
                            grad.addColorStop(1.0, Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.0).toString())

                            ctx.beginPath()
                            var lastX = padX
                            var lastY = padY
                            for (var j = 0; j < hist.length; j++) {
                                var px = padX + (j / (hist.length - 1)) * drawW
                                // Lower rank number is better -> higher on graph
                                var py = padY + ((Number(hist[j]) - minR) / span) * drawH
                                if (j === 0) ctx.moveTo(px, py)
                                else ctx.lineTo(px, py)
                                lastX = px
                                lastY = py
                            }
                            ctx.lineTo(lastX, height - 2)
                            ctx.lineTo(padX, height - 2)
                            ctx.closePath()
                            ctx.fillStyle = grad
                            ctx.fill()

                            // Crisp main rank stroke
                            ctx.beginPath()
                            for (var k = 0; k < hist.length; k++) {
                                var sx = padX + (k / (hist.length - 1)) * drawW
                                var sy = padY + ((Number(hist[k]) - minR) / span) * drawH
                                if (k === 0) ctx.moveTo(sx, sy)
                                else ctx.lineTo(sx, sy)
                            }
                            ctx.strokeStyle = root.accentColor.toString()
                            ctx.lineWidth = 2.2
                            ctx.lineJoin = "round"
                            ctx.lineCap = "round"
                            ctx.stroke()

                            // Glowing current-rank dot
                            ctx.beginPath()
                            ctx.arc(lastX, lastY, 3.2, 0, Math.PI * 2)
                            ctx.fillStyle = root.isLightMode ? root.accentColor.toString() : "#FFFFFF"
                            ctx.fill()
                        }
                    }
                }

                // =============================================================
                // Z3: Middle Bar (x=0, y=102, w=588, h=46)
                // XP Progress Bar + Play Time below it (248px) + Level Hex (38px) + 5 Argon Grades (280px)
                // =============================================================
                Item {
                    id: z3MiddleBar
                    x: 0
                    y: 102
                    width: 588
                    height: 46

                    // XP Progress Bar + Play Time right underneath
                    Item {
                        x: 0
                        y: 2
                        width: 248
                        height: 42

                        Text {
                            x: 0
                            y: 0
                            text: "LEVEL XP"
                            color: root.textMuted
                            font.pixelSize: 9
                            font.bold: true
                            font.letterSpacing: 0.4
                        }

                        Text {
                            anchors.right: parent.right
                            y: 0
                            text: root.levelProgress + "%"
                            color: root.textPrimary
                            font.pixelSize: 10
                            font.bold: true
                        }

                        GlassSurface {
                            x: 0
                            y: 14
                            width: parent.width
                            height: 9
                            radius: 4.5
                            variant: "input"
                            recessed: true

                            Rectangle {
                                x: 1.5
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(8, (parent.width - 3) * (root.levelProgress / 100.0))
                                height: parent.height - 3
                                radius: Math.min((height / 2) * root.innerRadiusScale, height / 2)
                                color: root.accentColor
                            }
                        }

                        Text {
                            x: 0
                            y: 26
                            width: parent.width
                            text: "Play Time: " + root.playtimeText
                            color: root.textSecondary
                            font.pixelSize: 10
                            font.bold: true
                            elide: Text.ElideRight
                        }
                    }

                    // Centered 6-Sided Level Hexagon
                    Item {
                        x: 258
                        y: 4
                        width: 38
                        height: 38

                        Canvas {
                            id: levelHexCanvas
                            anchors.fill: parent
                            onWidthChanged: requestPaint()
                            onHeightChanged: requestPaint()
                            onVisibleChanged: if (visible) requestPaint()
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.reset()
                                var cx = width / 2
                                var cy = height / 2
                                var r = 16.5
                                ctx.beginPath()
                                for (var i = 0; i < 6; i++) {
                                    var ang = (Math.PI / 3) * i - Math.PI / 2
                                    var vx = cx + r * Math.cos(ang)
                                    var vy = cy + r * Math.sin(ang)
                                    if (i === 0) ctx.moveTo(vx, vy)
                                    else ctx.lineTo(vx, vy)
                                }
                                ctx.closePath()
                                ctx.fillStyle = Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.28).toString()
                                ctx.fill()
                                ctx.strokeStyle = root.accentColor.toString()
                                ctx.lineWidth = 1.8
                                ctx.stroke()
                            }
                        }

                        Text {
                            anchors.centerIn: parent
                            text: String(root.levelCurrent)
                            color: root.textPrimary
                            font.pixelSize: 11
                            font.bold: true
                        }
                    }

                    // 5 Argon Grade Count Badges (XH, X, SH, S, A): 5*52 + 4*5 = 280px
                    Row {
                        x: 308
                        y: 2
                        width: 280
                        height: 38
                        spacing: 5

                        Repeater {
                            model: [
                                { grade: "XH", count: root.gradeXH },
                                { grade: "X", count: root.gradeX },
                                { grade: "SH", count: root.gradeSH },
                                { grade: "S", count: root.gradeS },
                                { grade: "A", count: root.gradeA }
                            ]

                            GlassSurface {
                                width: 52
                                height: 38
                                radius: 10
                                variant: "card"

                                Image {
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    y: 4
                                    width: 36
                                    height: 18
                                    source: root.gradeBadgeSource(modelData.grade)
                                    sourceSize: Qt.size(72, 36)
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    mipmap: true
                                }

                                Text {
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    y: 23
                                    text: root.formatGradeCount(modelData.count)
                                    color: root.textPrimary
                                    font.pixelSize: 10
                                    font.bold: true
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // Bottom Row (y=154, h=152, w=588): Z4 (202) | Z5 (186) | Z6 (180)
                // Sum = 202 + 10 + 186 + 10 + 180 = 588px exact
                // =============================================================
                Item {
                    id: bottomRow
                    x: 0
                    y: 154
                    width: 588
                    height: 152

                    // ---------------------------------------------------------
                    // Z4: Dedicated Full-Size 6-Axis osuskills Spider Graph
                    // Larger readable text with color-coded skill abbreviations
                    // ---------------------------------------------------------
                    GlassSurface {
                        id: z4Skills
                        x: 0
                        y: 0
                        width: 202
                        height: 152
                        radius: 14
                        variant: "card"

                        Canvas {
                            id: skillsRadarCanvas
                            anchors.fill: parent
                            anchors.margins: 4
                            onWidthChanged: requestPaint()
                            onHeightChanged: requestPaint()
                            onVisibleChanged: if (visible) requestPaint()
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.reset()
                                var cx = width * 0.5
                                var cy = height * 0.50
                                var maxR = Math.min(width * 0.24, height * 0.30)
                                var pts = root.radarPoints
                                var n = 6

                                // 3 concentric hexagon grid rings
                                for (var ring = 1; ring <= 3; ring++) {
                                    var rr = (maxR * ring) / 3.0
                                    ctx.beginPath()
                                    for (var k = 0; k < n; k++) {
                                        var a = (Math.PI * 2 * k) / n - Math.PI / 2
                                        var gx = cx + rr * Math.cos(a)
                                        var gy = cy + rr * Math.sin(a)
                                        if (k === 0) ctx.moveTo(gx, gy)
                                        else ctx.lineTo(gx, gy)
                                    }
                                    ctx.closePath()
                                    ctx.strokeStyle = root.isLightMode ? "rgba(15, 23, 42, 0.22)" : "rgba(255, 255, 255, 0.16)"
                                    ctx.lineWidth = 1.0
                                    ctx.stroke()
                                }

                                // Axis spokes + large color-coded abbreviations + crisp ink values
                                var shortLabels = ["STA", "TEN", "AGI", "ACC", "PRE", "REA"]
                                var labelColors = root.isLightMode
                                                  ? ["#BE123C", "#B45309", "#0369A1", "#047857", "#7E22CE", "#A16207"]
                                                  : ["#FB7185", "#F59E0B", "#38BDF8", "#4ADE80", "#C084FC", "#FACC15"]
                                ctx.textBaseline = "middle"

                                for (var i = 0; i < n; i++) {
                                    var ang = (Math.PI * 2 * i) / n - Math.PI / 2
                                    var cosA = Math.cos(ang)
                                    var sinA = Math.sin(ang)

                                    ctx.beginPath()
                                    ctx.moveTo(cx, cy)
                                    ctx.lineTo(cx + maxR * cosA, cy + maxR * sinA)
                                    ctx.strokeStyle = root.isLightMode ? "rgba(15, 23, 42, 0.22)" : "rgba(255, 255, 255, 0.16)"
                                    ctx.stroke()

                                    var valStr = ""
                                    if (pts && pts.length === n && pts[i].value !== undefined) {
                                        var numVal = Math.round(Number(pts[i].value || 0))
                                        if (numVal > 0) valStr = String(numVal)
                                    }

                                    var abbr = shortLabels[i]
                                    var col = labelColors[i]

                                    if (i === 0 || i === 3) {
                                        // Top (STA) and Bottom (ACC): inline "STA 742" with distinct colors
                                        var yPos = (i === 0) ? (cy - maxR - 13) : (cy + maxR + 14)
                                        ctx.font = "bold 10px sans-serif"
                                        var abbrW = ctx.measureText(abbr).width
                                        var gapW = valStr.length > 0 ? 4 : 0
                                        ctx.font = "bold 10px sans-serif"
                                        var valW = valStr.length > 0 ? ctx.measureText(valStr).width : 0
                                        var startX = cx - (abbrW + gapW + valW) * 0.5

                                        ctx.textAlign = "left"
                                        ctx.fillStyle = col
                                        ctx.fillText(abbr, startX, yPos)
                                        if (valStr.length > 0) {
                                            ctx.fillStyle = root.textPrimary.toString()
                                            ctx.fillText(valStr, startX + abbrW + gapW, yPos)
                                        }
                                    } else {
                                        // Left/Right vertices: stack colored abbreviation above crisp ink number
                                        var isRight = cosA > 0
                                        var xPos = cx + (maxR + 8) * cosA
                                        var yCenter = cy + (maxR + 6) * sinA
                                        ctx.textAlign = isRight ? "left" : "right"

                                        ctx.font = "bold 10px sans-serif"
                                        ctx.fillStyle = col
                                        ctx.fillText(abbr, xPos, valStr.length > 0 ? (yCenter - 6) : yCenter)

                                        if (valStr.length > 0) {
                                            ctx.font = "bold 10px sans-serif"
                                            ctx.fillStyle = root.textPrimary.toString()
                                            ctx.fillText(valStr, xPos, yCenter + 7)
                                        }
                                    }
                                }

                                // Filled skill polygon + glowing vertices
                                if (pts && pts.length === n) {
                                    ctx.beginPath()
                                    for (var p = 0; p < n; p++) {
                                        var norm = Math.max(0.12, Math.min(1.0, Number(pts[p].norm || 0.15)))
                                        var pa = (Math.PI * 2 * p) / n - Math.PI / 2
                                        var sx = cx + maxR * norm * Math.cos(pa)
                                        var sy = cy + maxR * norm * Math.sin(pa)
                                        if (p === 0) ctx.moveTo(sx, sy)
                                        else ctx.lineTo(sx, sy)
                                    }
                                    ctx.closePath()
                                    ctx.fillStyle = Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.34).toString()
                                    ctx.fill()
                                    ctx.strokeStyle = root.accentColor.toString()
                                    ctx.lineWidth = 2.0
                                    ctx.stroke()

                                    for (var q = 0; q < n; q++) {
                                        var qNorm = Math.max(0.12, Math.min(1.0, Number(pts[q].norm || 0.15)))
                                        var qa = (Math.PI * 2 * q) / n - Math.PI / 2
                                        var vx = cx + maxR * qNorm * Math.cos(qa)
                                        var vy = cy + maxR * qNorm * Math.sin(qa)
                                        ctx.beginPath()
                                        ctx.arc(vx, vy, 2.3, 0, Math.PI * 2)
                                        ctx.fillStyle = labelColors[q]
                                        ctx.fill()
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // Z5: PP + Medals at top + Global & Country Ranking over osu!std watermark
                    // ---------------------------------------------------------
                    GlassSurface {
                        id: z5Ranks
                        x: 212
                        y: 0
                        width: 186
                        height: 152
                        radius: 14
                        variant: "card"

                        Image {
                            id: w1Watermark
                            anchors.centerIn: parent
                            width: 116
                            height: 116
                            source: root.watermarkSource
                            fillMode: Image.PreserveAspectFit
                            opacity: 0.14
                        }

                        // PP & Medal counter pinned cleanly at the top inside Z5
                        GlassSurface {
                            x: 8
                            y: 7
                            width: parent.width - 16
                            height: 22
                            radius: 10
                            variant: "input"
                            recessed: true

                            Row {
                                anchors.centerIn: parent
                                spacing: 6

                                Text {
                                    text: root.ppText
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }

                                Text {
                                    text: "|"
                                    color: Qt.rgba(1.0, 1.0, 1.0, 0.30)
                                    font.pixelSize: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                }

                                Text {
                                    text: root.medalsCount + " Meds"
                                    color: root.accentColor
                                    font.pixelSize: 10
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                        }

                        Column {
                            x: 8
                            y: 35
                            width: parent.width - 16
                            spacing: 6

                            Column {
                                width: parent.width
                                spacing: 1

                                Text {
                                    width: parent.width
                                    horizontalAlignment: Text.AlignHCenter
                                    text: "GLOBAL RANKING"
                                    color: root.textMuted
                                    font.pixelSize: 9
                                    font.bold: true
                                    font.letterSpacing: 0.5
                                }
                                Text {
                                    width: parent.width
                                    horizontalAlignment: Text.AlignHCenter
                                    text: root.globalRankText
                                    color: root.textPrimary
                                    font.pixelSize: 22
                                    fontSizeMode: Text.Fit
                                    minimumPixelSize: 14
                                    font.bold: true
                                }
                            }

                            Rectangle {
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: 64
                                height: 1
                                color: Qt.rgba(1.0, 1.0, 1.0, 0.14)
                            }

                            Column {
                                width: parent.width
                                spacing: 1

                                Text {
                                    width: parent.width
                                    horizontalAlignment: Text.AlignHCenter
                                    text: "COUNTRY RANKING"
                                    color: root.textMuted
                                    font.pixelSize: 9
                                    font.bold: true
                                    font.letterSpacing: 0.5
                                }
                                Text {
                                    width: parent.width
                                    horizontalAlignment: Text.AlignHCenter
                                    text: root.countryRankText
                                    color: root.accentColor
                                    font.pixelSize: 17
                                    fontSizeMode: Text.Fit
                                    minimumPixelSize: 12
                                    font.bold: true
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // Z6: Balanced 2x2 Stat Grid (x=408, y=0, w=180, h=152)
                    // 4 exact cells: 86x72 with 8px gap
                    // ---------------------------------------------------------
                    Item {
                        id: z6Grid
                        x: 408
                        y: 0
                        width: 180
                        height: 152

                        Repeater {
                            model: [
                                { label: "ACC", value: root.accuracyText, col: 0, row: 0 },
                                { label: "COMBO", value: root.maxComboText, col: 1, row: 0 },
                                { label: "BP", value: root.bestPlayPpText, col: 0, row: 1 },
                                { label: "#1 RANKS", value: String(root.firstRanksCount), col: 1, row: 1 }
                            ]

                            GlassSurface {
                                x: modelData.col * 94
                                y: modelData.row * 80
                                width: 86
                                height: 72
                                radius: 13
                                variant: "card"

                                Column {
                                    anchors.centerIn: parent
                                    width: parent.width - 10
                                    spacing: 4

                                    Text {
                                        width: parent.width
                                        horizontalAlignment: Text.AlignHCenter
                                        text: modelData.label
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        font.bold: true
                                        font.letterSpacing: 0.4
                                    }
                                    Text {
                                        width: parent.width
                                        horizontalAlignment: Text.AlignHCenter
                                        text: modelData.value
                                        color: root.textPrimary
                                        font.pixelSize: 14
                                        fontSizeMode: Text.Fit
                                        minimumPixelSize: 10
                                        font.bold: true
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // Hover bridge covering the 16px Mitosis gap (flips to left when pinned right)
        Item {
            x: root.alignRight ? 360 : (root.w1X + 620)
            y: 0
            width: 16
            height: 360
            visible: !root.isCompact && root.w2Open

            HoverHandler {
                id: gapHover
                onHoveredChanged: root.updateHoverMitosis()
            }
        }

        // =====================================================================
        // W1c: Compact Over-Window Mini Mode (418 x 116, R = 15px, Pad = 16px)
        // =====================================================================
        Item {
            id: w1cPanel
            x: root.w1cX
            y: root.w1cY
            width: 418
            height: 116
            visible: root.isCompact

            // Faint osu!std_logo.png watermark behind Global/Country Rank
            Image {
                anchors.centerIn: parent
                width: 84
                height: 84
                source: root.watermarkSource
                fillMode: Image.PreserveAspectFit
                opacity: 0.13
            }

            // Rounded Avatar (74x74, proper MultiEffect mask)
            RoundedAvatarImage {
                x: 16
                y: 21
                width: 74
                height: 74
                cornerRadius: 14
                imageSource: root.avatarUrl
                frameColor: root.accentColor
                frameWidth: 2
                fallbackIcon: "star"
            }

            // Middle Identity & Stats Stack
            Column {
                x: 102
                y: 16
                width: 212
                height: 84
                spacing: 4

                // Username + Country & Team pills
                Row {
                    width: parent.width
                    spacing: 5

                    Text {
                        text: root.setupRequired ? "osu! Setup" : root.username
                        color: root.textPrimary
                        font.pixelSize: 15
                        font.bold: true
                        elide: Text.ElideRight
                        width: Math.min(implicitWidth, 126)
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    GlassSurface {
                        visible: root.countryCode.length > 0
                        width: 24
                        height: 16
                        radius: 6
                        variant: "chip"
                        active: true
                        anchors.verticalCenter: parent.verticalCenter

                        Text {
                            anchors.centerIn: parent
                            text: root.countryCode
                            color: root.textPrimary
                            font.pixelSize: 9
                            font.bold: true
                        }
                    }

                    GlassSurface {
                        visible: root.teamShortName.length > 0
                        width: Math.min(46, teamChipTxt.implicitWidth + 10)
                        height: 16
                        radius: 6
                        variant: "chip"
                        anchors.verticalCenter: parent.verticalCenter

                        Text {
                            id: teamChipTxt
                            anchors.centerIn: parent
                            text: root.teamShortName
                            color: root.textPrimary
                            font.pixelSize: 8
                            font.bold: true
                        }
                    }
                }

                Text {
                    width: parent.width
                    text: root.ppText + "  |  " + root.accuracyText + "  |  BP " + root.bestPlayPpText
                    color: root.textSecondary
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }

                Item { width: 1; height: 2 }

                TopLeftSlotPager {
                    slots: root.pagerSlots
                    accentColor: root.accentColor
                    onSlotSelected: function(widgetId) {
                        if (root.svcAvailable) {
                            OsuService.selectSlot(widgetId)
                        }
                    }
                    onCycleRequested: function(delta) {
                        if (root.svcAvailable) {
                            OsuService.cycleSlot(delta)
                        }
                    }
                }
            }

            // Right Global & Country Rank Column
            Column {
                x: 318
                anchors.verticalCenter: parent.verticalCenter
                width: 84
                spacing: 3

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignRight
                    text: root.globalRankText
                    color: root.textPrimary
                    font.pixelSize: 16
                    fontSizeMode: Text.Fit
                    minimumPixelSize: 11
                    font.bold: true
                }
                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignRight
                    text: root.countryRankText
                    color: root.accentColor
                    font.pixelSize: 12
                    fontSizeMode: Text.Fit
                    minimumPixelSize: 9
                    font.bold: true
                }
            }
        }

        // =====================================================================
        // Hover-Right/Left Mitosis W2: Top & Recent Plays + MP3 Preview (360 x 360)
        // =====================================================================
        Item {
            id: w2PanelClip
            x: glassPanel.effectiveRect2.x
            y: glassPanel.effectiveRect2.y
            width: glassPanel.effectiveRect2.width
            height: glassPanel.effectiveRect2.height
            clip: glassPanel.effectiveChild2Progress < 0.995
            visible: !root.isCompact && glassPanel.effectiveChild2Progress > 0.01
            opacity: glassPanel.child2ContentOpacity

            Item {
                id: w2Panel
                x: root.alignRight ? 0 : (parent.width - 360)
                y: 0
                width: 360
                height: 360

                HoverHandler {
                    id: w2Hover
                    onHoveredChanged: root.updateHoverMitosis()
                }

            // W2 Header (x=16, y=14, w=328, h=28)
            Item {
                x: 16
                y: 14
                width: 328
                height: 28

                SvgIcon {
                    x: 0
                    anchors.verticalCenter: parent.verticalCenter
                    name: "headphones"
                    size: 16
                    tint: root.accentColor
                }

                GlassSurface {
                    x: 24
                    y: 0
                    width: root.isPlayingPreview ? 270 : 304
                    height: 28
                    radius: 14
                    variant: "input"
                    recessed: true

                    Row {
                        anchors.fill: parent
                        anchors.margins: 3
                        spacing: 4

                        Repeater {
                            model: [
                                { key: "top", label: "TOP" },
                                { key: "recent", label: "RECENT" },
                                { key: "stats", label: "LAST PLAY" }
                            ]

                            GlassSurface {
                                readonly property bool tabActive: root.playsTab === modelData.key
                                width: (parent.width - 8) / 3
                                height: parent.height
                                radius: 11
                                variant: "pill"
                                active: tabActive
                                hovered: tabMouse.containsMouse
                                pressed: tabMouse.pressed
                                opacityMultiplier: (tabActive || tabMouse.containsMouse) ? 1.0 : 0.0

                                Text {
                                    anchors.centerIn: parent
                                    text: modelData.label
                                    color: tabActive ? root.textPrimary : root.textSecondary
                                    font.pixelSize: 9
                                    font.bold: true
                                }

                                MouseArea {
                                    id: tabMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable) {
                                            OsuService.selectPlaysTab(modelData.key)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                GlassSurface {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 26
                    height: 26
                    radius: 13
                    visible: root.isPlayingPreview
                    variant: "button"
                    tintColor: "#EF4444"
                    active: true
                    hovered: stopPrevMouse.containsMouse
                    pressed: stopPrevMouse.pressed

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "stop"
                        size: 12
                        tint: "#FCA5A5"
                    }

                    MouseArea {
                        id: stopPrevMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                OsuService.stopPreview()
                            }
                        }
                    }
                }
            }

            // Plays ListView (x=12, y=48, w=336, h=300; padded so outer dual shadows stay unclipped)
            ListView {
                id: playsList
                x: 10
                y: 46
                width: 340
                height: 304
                topMargin: 4
                bottomMargin: 6
                clip: true
                spacing: 8
                visible: root.playsTab !== "stats"
                model: root.activePlays

                delegate: GlassSurface {
                    x: 6
                    width: playsList.width - 12
                    height: 54
                    radius: 12
                    variant: "card"
                    active: root.isPlayingPreview && root.playingBeatmapsetId === Number(modelData.beatmapset_id)
                    hovered: playLaunchArea.containsMouse
                    pressed: playLaunchArea.pressed

                    // Click play row to open osu!lazer directly on this beatmap
                    MouseArea {
                        id: playLaunchArea
                        x: 0
                        y: 0
                        width: parent.width - 68
                        height: parent.height
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                OsuService.openBeatmapInLazer(
                                    Number(modelData.beatmap_id || 0),
                                    Number(modelData.beatmapset_id || 0)
                                )
                            }
                        }
                    }

                    // Argon Grade Badge
                    Image {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 40
                        height: 20
                        source: root.gradeBadgeSource(modelData.rank)
                        sourceSize: Qt.size(80, 40)
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                        mipmap: true
                    }

                    // Beatmap info
                    Item {
                        x: 56
                        y: 8
                        width: parent.width - 56 - 68
                        height: 38

                        Text {
                            x: 0
                            y: 1
                            width: parent.width
                            text: String(modelData.title || "") + " [" + String(modelData.version || "") + "]"
                            color: playLaunchArea.containsMouse ? root.textPrimary : root.textPrimary
                            font.pixelSize: 11
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        Row {
                            x: 0
                            y: 21
                            width: parent.width
                            spacing: 4

                            SvgIcon {
                                name: "star"
                                size: 10
                                tint: "#FACC15"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: Number(modelData.mod_star_rating || modelData.difficulty_rating || 0).toFixed(2)
                                color: root.textSecondary
                                font.pixelSize: 10
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                width: Math.max(0, parent.width - 42)
                                text: Math.round(Number(modelData.pp || 0)) + "pp | "
                                      + Number(modelData.accuracy || 0).toFixed(1) + "%"
                                      + root.formatPlayMods(modelData.mods)
                                color: root.textSecondary
                                font.pixelSize: 10
                                elide: Text.ElideRight
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }

                    // MP3 Preview Play/Stop button
                    GlassSurface {
                        anchors.right: extBeatmapBtn.left
                        anchors.rightMargin: 6
                        anchors.verticalCenter: parent.verticalCenter
                        width: 28
                        height: 28
                        radius: 14
                        variant: "button"
                        active: root.isPlayingPreview && root.playingBeatmapsetId === Number(modelData.beatmapset_id)
                        hovered: previewPlayArea.containsMouse
                        pressed: previewPlayArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: (root.isPlayingPreview && root.playingBeatmapsetId === Number(modelData.beatmapset_id))
                                  ? "stop"
                                  : "play"
                            size: 12
                            tint: "#FFFFFF"
                        }

                        MouseArea {
                            id: previewPlayArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    OsuService.togglePreview(Number(modelData.beatmapset_id || 0))
                                }
                            }
                        }
                    }

                    // External web beatmap link
                    GlassSurface {
                        id: extBeatmapBtn
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 24
                        height: 24
                        radius: 12
                        variant: "button"
                        hovered: extBeatmapArea.containsMouse
                        pressed: extBeatmapArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "external_link"
                            size: 11
                            tint: "#CBD5E1"
                        }

                        MouseArea {
                            id: extBeatmapArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    OsuService.openScoreUrl(
                                        String(modelData.score_url || ""),
                                        Number(modelData.score_id || 0),
                                        Number(modelData.beatmap_id || 0)
                                    )
                                }
                            }
                        }
                    }
                }

                // Empty state
                Text {
                    anchors.centerIn: parent
                    visible: playsList.count === 0
                    text: root.setupRequired
                          ? "Configure osu! account to load plays"
                          : (root.playsTab === "recent" ? "No passed recent plays" : "No plays available")
                    color: root.textMuted
                    font.pixelSize: 11
                }
            }

            // =================================================================
            // Bathbot-Style Recent Play Stats Card (x=16, y=50, w=328, h=296)
            // =================================================================
            Item {
                id: bathbotStatsPane
                x: 16
                y: 50
                width: 328
                height: 296
                visible: root.playsTab === "stats"

                readonly property var play: root.selectedStatsPlay
                readonly property bool hasPlay: play && Number(play.beatmap_id || 0) > 0
                readonly property real modSr: hasPlay ? Number(play.mod_star_rating || play.difficulty_rating || 0) : 0
                readonly property real earnedPp: hasPlay ? Number(play.pp || 0) : 0
                readonly property real maxPp: hasPlay ? Number(play.max_pp || 0) : 0
                readonly property real fcPp: hasPlay ? Number(play.fc_pp || 0) : 0
                readonly property int pbRank: hasPlay ? Number(play.personal_best_rank || 0) : 0
                readonly property int bmCombo: hasPlay ? Number(play.beatmap_max_combo || 0) : 0

                Text {
                    anchors.centerIn: parent
                    visible: !bathbotStatsPane.hasPlay
                    text: root.setupRequired ? "Configure osu! account to inspect plays" : "No recent play available"
                    color: root.textMuted
                    font.pixelSize: 11
                }

                Column {
                    anchors.fill: parent
                    spacing: 6
                    visible: bathbotStatsPane.hasPlay

                    // Row 1: Player tag + Personal Top Position badge + < 1 / N > switcher + Score Link
                    RowLayout {
                        width: parent.width
                        height: 22
                        spacing: 5

                        RoundedAvatarImage {
                            Layout.preferredWidth: 20
                            Layout.preferredHeight: 20
                            cornerRadius: 6
                            imageSource: (bathbotStatsPane.play.player_avatar_url || root.avatarUrl)
                            frameColor: root.accentColor
                            frameWidth: 1
                            fallbackIcon: "star"
                        }

                        Text {
                            text: String(bathbotStatsPane.play.player_username || root.username)
                            color: root.textPrimary
                            font.pixelSize: 11
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        GlassSurface {
                            visible: bathbotStatsPane.pbRank > 0
                            Layout.preferredHeight: 18
                            Layout.preferredWidth: pbTxt.implicitWidth + 12
                            radius: 9
                            variant: "chip"
                            active: true
                            tintColor: "#FACC15"

                            Text {
                                id: pbTxt
                                anchors.centerIn: parent
                                text: "PB #" + bathbotStatsPane.pbRank
                                color: "#FDE047"
                                font.pixelSize: 9
                                font.bold: true
                            }
                        }

                        Item { Layout.fillWidth: true }

                        // Prev / Counter / Next recent play buttons
                        Row {
                            spacing: 4
                            visible: root.statsPlayCount > 1

                            GlassSurface {
                                width: 20; height: 20; radius: 10
                                variant: "button"
                                hovered: prevPlayMa.containsMouse
                                pressed: prevPlayMa.pressed
                                Text { anchors.centerIn: parent; text: "<"; color: root.textSecondary; font.pixelSize: 10; font.bold: true }
                                MouseArea {
                                    id: prevPlayMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.svcAvailable) OsuService.stepStatsPlay(-1)
                                }
                            }

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: (root.statsPlayIndex + 1) + "/" + root.statsPlayCount
                                color: root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }

                            GlassSurface {
                                width: 20; height: 20; radius: 10
                                variant: "button"
                                hovered: nextPlayMa.containsMouse
                                pressed: nextPlayMa.pressed
                                Text { anchors.centerIn: parent; text: ">"; color: root.textSecondary; font.pixelSize: 10; font.bold: true }
                                MouseArea {
                                    id: nextPlayMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.svcAvailable) OsuService.stepStatsPlay(1)
                                }
                            }
                        }

                        // Open score link button
                        GlassSurface {
                            width: 21; height: 21; radius: 10.5
                            variant: "button"
                            hovered: openScoreMa.containsMouse
                            pressed: openScoreMa.pressed
                            SvgIcon { anchors.centerIn: parent; name: "external_link"; size: 10; tint: "#E2E8F0" }
                            MouseArea {
                                id: openScoreMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        OsuService.openScoreUrl(
                                            String(bathbotStatsPane.play.score_url || ""),
                                            Number(bathbotStatsPane.play.score_id || 0),
                                            Number(bathbotStatsPane.play.beatmap_id || 0)
                                        )
                                    }
                                }
                            }
                        }
                    }

                    // Row 2: Rounded Square Beatmap Cover/BG + Title / Diff / SR / Mods / BIG Standardized Lazer Score
                    GlassSurface {
                        width: parent.width
                        height: 102
                        radius: 14
                        variant: "card"

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 9

                            // Square Rounded Beatmap BG/Cover View (86x86, R=14)
                            Item {
                                Layout.preferredWidth: 86
                                Layout.preferredHeight: 86

                                RoundedAvatarImage {
                                    anchors.fill: parent
                                    cornerRadius: 14
                                    imageSource: String(bathbotStatsPane.play.cover_square_url || bathbotStatsPane.play.cover_url || "")
                                    frameColor: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.65)
                                    frameWidth: 1.5
                                    fallbackIcon: "headphones"
                                }

                                // Argon Grade Badge pinned cleanly on bottom-right corner
                                Rectangle {
                                    anchors.right: parent.right
                                    anchors.bottom: parent.bottom
                                    anchors.margins: 4
                                    width: 38
                                    height: 20
                                    radius: 6
                                    color: Qt.rgba(0.04, 0.05, 0.09, 0.86)
                                    border.width: 1
                                    border.color: Qt.rgba(1, 1, 1, 0.16)

                                    Image {
                                        anchors.centerIn: parent
                                        width: 32
                                        height: 16
                                        source: root.gradeBadgeSource(bathbotStatsPane.play.rank)
                                        sourceSize: Qt.size(64, 32)
                                        fillMode: Image.PreserveAspectFit
                                        smooth: true
                                        mipmap: true
                                    }
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable) {
                                            OsuService.togglePreview(Number(bathbotStatsPane.play.beatmapset_id || 0))
                                        }
                                    }
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                spacing: 2

                                Text {
                                    Layout.fillWidth: true
                                    text: String(bathbotStatsPane.play.title || "Unknown Beatmap")
                                    color: root.textPrimary
                                    font.pixelSize: 12
                                    font.bold: true
                                    elide: Text.ElideRight
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: String(bathbotStatsPane.play.artist || "") + " [" + String(bathbotStatsPane.play.version || "") + "]"
                                    color: root.textSecondary
                                    font.pixelSize: 9
                                    elide: Text.ElideRight
                                }

                                // Mod-Adjusted Star Rating + Mods pills
                                Row {
                                    spacing: 5
                                    Layout.topMargin: 1

                                    GlassSurface {
                                        height: 18
                                        width: srRow.implicitWidth + 12
                                        radius: 9
                                        variant: "chip"
                                        tintColor: "#FACC15"

                                        Row {
                                            id: srRow
                                            anchors.centerIn: parent
                                            spacing: 3
                                            SvgIcon { name: "star"; size: 9; tint: "#FACC15"; anchors.verticalCenter: parent.verticalCenter }
                                            Text {
                                                text: bathbotStatsPane.modSr.toFixed(2)
                                                color: "#FEF08A"
                                                font.pixelSize: 9
                                                font.bold: true
                                                anchors.verticalCenter: parent.verticalCenter
                                            }
                                        }
                                    }

                                    GlassSurface {
                                        visible: bathbotStatsPane.play.mods && bathbotStatsPane.play.mods.length > 0
                                        height: 18
                                        width: modsTxt.implicitWidth + 12
                                        radius: 9
                                        variant: "chip"
                                        active: true

                                        Text {
                                            id: modsTxt
                                            anchors.centerIn: parent
                                            text: "+" + (bathbotStatsPane.play.mods ? bathbotStatsPane.play.mods.join("") : "")
                                            color: root.textPrimary
                                            font.pixelSize: 9
                                            font.bold: true
                                        }
                                    }
                                }

                                // BIG Standardized (Lazer) Score display
                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 2
                                    spacing: 6

                                    Text {
                                        text: root.formatScoreNumber(bathbotStatsPane.play.score)
                                        color: root.textPrimary
                                        font.pixelSize: 19
                                        font.bold: true
                                        font.family: "monospace"
                                        elide: Text.ElideRight
                                    }

                                    GlassSurface {
                                        height: 16
                                        width: stdLbl.implicitWidth + 10
                                        radius: 6
                                        variant: "chip"

                                        Text {
                                            id: stdLbl
                                            anchors.centerIn: parent
                                            text: "LAZER"
                                            color: root.textMuted
                                            font.pixelSize: 7
                                            font.bold: true
                                        }
                                    }

                                    Item { Layout.fillWidth: true }
                                }
                            }
                        }
                    }

                    // Row 3: Bathbot Performance & Full Lazer Judgements (PP, Combo, 300/100/50/Miss/Slider End/Tick)
                    GlassSurface {
                        width: parent.width
                        height: 100
                        radius: 13
                        variant: "card"

                        Column {
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 5

                            RowLayout {
                                width: parent.width
                                spacing: 5

                                Text {
                                    text: bathbotStatsPane.earnedPp.toFixed(1) + " pp"
                                    color: root.textPrimary
                                    font.pixelSize: 14
                                    font.bold: true
                                }

                                Text {
                                    text: bathbotStatsPane.maxPp > 0
                                          ? ("/ " + bathbotStatsPane.maxPp.toFixed(1) + " max")
                                          : ""
                                    color: root.accentColor
                                    font.pixelSize: 9
                                    font.bold: true
                                }

                                Item { Layout.fillWidth: true }

                                Text {
                                    text: Number(bathbotStatsPane.play.max_combo || 0) + "x"
                                          + (bathbotStatsPane.bmCombo > 0 ? ("/" + bathbotStatsPane.bmCombo + "x") : "")
                                    color: root.textSecondary
                                    font.pixelSize: 9
                                    font.bold: true
                                }

                                Text {
                                    text: Number(bathbotStatsPane.play.accuracy || 0).toFixed(2) + "%"
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                    font.bold: true
                                }
                            }

                            // PP attainment bar (carved recessed channel)
                            GlassSurface {
                                width: parent.width
                                height: 7
                                radius: 3.5
                                variant: "input"
                                recessed: true

                                Rectangle {
                                    x: 1
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.max(6, (parent.width - 2) * Math.max(0.04, Math.min(1.0, bathbotStatsPane.maxPp > 0 ? (bathbotStatsPane.earnedPp / bathbotStatsPane.maxPp) : 1.0)))
                                    height: parent.height - 2
                                    radius: height / 2
                                    color: root.accentColor
                                }
                            }

                            // Full 6-pill Judgements Row: 300 | 100 | 50 | MISS | S.END | S.TICK
                            Row {
                                width: parent.width
                                height: 42
                                spacing: 4

                                Repeater {
                                    model: {
                                        var seHit = Number(bathbotStatsPane.play.slider_end_hit || 0)
                                        var seTot = Number(bathbotStatsPane.play.slider_end_total || 0)
                                        var seText = seTot > 0 ? (seHit + "/" + seTot) : (seHit > 0 ? String(seHit) : "--")
                                        var stHit = Number(bathbotStatsPane.play.slider_tick_hit || 0)
                                        var stTot = Number(bathbotStatsPane.play.slider_tick_total || 0)
                                        var stText = stTot > 0 ? (stHit + "/" + stTot) : (stHit > 0 ? String(stHit) : "--")
                                        return [
                                            { lbl: "300", val: String(Number(bathbotStatsPane.play.count_300 || 0)), col: "#38BDF8" },
                                            { lbl: "100", val: String(Number(bathbotStatsPane.play.count_100 || 0)), col: "#4ADE80" },
                                            { lbl: "50", val: String(Number(bathbotStatsPane.play.count_50 || 0)), col: "#FACC15" },
                                            { lbl: "MISS", val: String(Number(bathbotStatsPane.play.count_miss || 0)), col: "#FB7185" },
                                            { lbl: "S.END", val: seText, col: "#C084FC" },
                                            { lbl: "S.TICK", val: stText, col: "#818CF8" }
                                        ]
                                    }

                                    GlassSurface {
                                        width: (parent.width - 20) / 6
                                        height: 42
                                        radius: 9
                                        variant: "chip"
                                        recessed: true

                                        Column {
                                            anchors.centerIn: parent
                                            width: parent.width - 4
                                            spacing: 2

                                            Text {
                                                width: parent.width
                                                horizontalAlignment: Text.AlignHCenter
                                                text: modelData.lbl
                                                color: modelData.col
                                                font.pixelSize: 8
                                                font.bold: true
                                            }

                                            Text {
                                                width: parent.width
                                                horizontalAlignment: Text.AlignHCenter
                                                text: modelData.val
                                                color: root.textPrimary
                                                font.pixelSize: 10
                                                fontSizeMode: Text.Fit
                                                minimumPixelSize: 7
                                                font.bold: true
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Row 4: Mod-Adjusted Beatmap Attributes (CS, AR, OD, HP, BPM)
                    Row {
                        width: parent.width
                        height: 46
                        spacing: 5

                        Repeater {
                            model: [
                                { lbl: "CS", val: Number(bathbotStatsPane.play.cs || 0).toFixed(1), col: "#38BDF8" },
                                { lbl: "AR", val: Number(bathbotStatsPane.play.ar || 0).toFixed(1), col: "#FB7185" },
                                { lbl: "OD", val: Number(bathbotStatsPane.play.od || 0).toFixed(1), col: "#FACC15" },
                                { lbl: "HP", val: Number(bathbotStatsPane.play.hp || 0).toFixed(1), col: "#4ADE80" },
                                { lbl: "BPM", val: String(Math.round(Number(bathbotStatsPane.play.bpm || 0))), col: "#C084FC" }
                            ]

                            GlassSurface {
                                width: (parent.width - 20) / 5
                                height: 46
                                radius: 11
                                variant: "card"

                                Column {
                                    anchors.centerIn: parent
                                    spacing: 2

                                    Text {
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        text: modelData.lbl
                                        color: modelData.col
                                        font.pixelSize: 8
                                        font.bold: true
                                    }

                                    Text {
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        text: modelData.val
                                        color: root.textPrimary
                                        font.pixelSize: 12
                                        font.bold: true
                                    }
                                }
                            }
                        }
                    }
                }
            }
            }
        }
    }
}
