// Widget 04: Steam Library & Dual-Mitosis Releases
// W1 (560x290, R:25px), W1c (502x108, R:15px, Pad:16px), Dual-Down W2 (272x260) + W3 (272x260)
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia
import "../../core/ui"

Item {
    id: root

    implicitWidth: 560
    implicitHeight: 566
    width: 560
    height: 566

    readonly property bool svcAvailable: (typeof SteamService !== "undefined" && SteamService !== null)
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property real innerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                             ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                             : 1.0

    readonly property bool isCompact: svcAvailable ? Boolean(SteamService.isCompact) : false
    readonly property bool mitosisOpen: svcAvailable ? Boolean(SteamService.mitosisOpen) : false
    readonly property bool trailerMuted: svcAvailable ? Boolean(SteamService.trailerMuted) : true
    readonly property bool trailerPlaying: svcAvailable ? Boolean(SteamService.trailerPlaying) : false
    readonly property bool isOffline: svcAvailable ? Boolean(SteamService.isOffline) : false
    readonly property bool isLoading: svcAvailable ? Boolean(SteamService.isLoading) : false
    readonly property string activeW2Tab: svcAvailable ? String(SteamService.activeW2Tab) : "all"

    readonly property var recentGames: svcAvailable ? SteamService.recentGames : []
    readonly property var featuredReleases: svcAvailable ? SteamService.featuredReleases : []
    readonly property var selectedRelease: svcAvailable ? SteamService.selectedRelease : ({})
    readonly property string trailerUrl: svcAvailable ? String(SteamService.trailerUrl) : ""
    readonly property string trailerThumbnail: svcAvailable ? String(SteamService.trailerThumbnail) : ""
    readonly property var releaseTags: svcAvailable ? SteamService.releaseTags : []
    readonly property var newsItems: svcAvailable ? SteamService.newsItems : []

    readonly property var defaultPagerSlots: [
        { widget_id: "02_anime_planning", active: false, has_pulse: false, urgent: false },
        { widget_id: "03_osu_profile", active: false, has_pulse: false, urgent: false },
        { widget_id: "04_steam_releases", active: true, has_pulse: false, urgent: false },
        { widget_id: "08_mailbox_notifications", active: false, has_pulse: false, urgent: false }
    ]
    readonly property var pagerSlots: (svcAvailable && SteamService.pagerSlots && SteamService.pagerSlots.length > 0)
                                      ? SteamService.pagerSlots
                                      : defaultPagerSlots

    readonly property var topGame: (recentGames && recentGames.length > 0) ? recentGames[0] : null

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_left"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1Y: alignBottom ? 276 : 0
    readonly property int w1cX: alignRight ? 58 : (alignCenterX ? 29 : 0)
    readonly property int w1cY: alignBottom ? 458 : (alignCenterY ? 229 : 0)
    readonly property int w2Y: alignBottom ? 0 : 306

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "04_steam_releases"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.mitosisOpen) ? 1.0 : 0.0
        primaryRect: root.isCompact ? Qt.rect(root.w1cX, root.w1cY, 502, 108) : Qt.rect(0, root.w1Y, 560, 290)
        childRect2: (!root.isCompact && root.mitosisOpen) ? Qt.rect(0, root.w2Y, 272, 260) : Qt.rect(0, 0, 0, 0)
        childRect3: (!root.isCompact && root.mitosisOpen) ? Qt.rect(288, root.w2Y, 272, 260) : Qt.rect(0, 0, 0, 0)

        // =====================================================================
        // W1: Expanded Wallpaper Mode (560 x 290, R = 25px)
        // =====================================================================
        Item {
            id: w1Panel
            x: 0
            y: root.w1Y
            width: 560
            height: 290
            visible: !root.isCompact

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                // Z1: Header Bar (TopLeftSlotPager + Title + Refresh + Shop/Releases Mitosis Trigger)
                RowLayout {
                    id: headerRow
                    Layout.fillWidth: true
                    Layout.preferredHeight: 34
                    spacing: 8

                    TopLeftSlotPager {
                        id: slotPager
                        slots: root.pagerSlots
                        accentColor: root.accentColor
                        onSlotSelected: function(widgetId) {
                            if (root.svcAvailable) {
                                SteamService.selectSlot(widgetId)
                            }
                        }
                        onCycleRequested: function(delta) {
                            if (root.svcAvailable) {
                                SteamService.cycleSlot(delta)
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: "STEAM RECENTLY PLAYED (TOP 3)"
                        color: root.textPrimary
                        font.pixelSize: 11
                        font.bold: true
                        font.letterSpacing: 0.6
                        elide: Text.ElideRight
                    }

                    // Refresh Button
                    GlassSurface {
                        Layout.preferredWidth: 28
                        Layout.preferredHeight: 28
                        radius: 14
                        variant: "button"
                        hovered: refreshArea.containsMouse
                        pressed: refreshArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 13
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: refreshArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    SteamService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh Steam library & store"
                            hovered: refreshArea.containsMouse && !refreshArea.pressed
                            preferBelow: true
                        }
                    }

                    // Shop / Releases Dual-Down Mitosis Trigger
                    GlassSurface {
                        id: shopTrigger
                        Layout.preferredHeight: 28
                        Layout.preferredWidth: shopTriggerRow.implicitWidth + 18
                        radius: 14
                        variant: "pill"
                        active: root.mitosisOpen
                        hovered: shopTriggerArea.containsMouse
                        pressed: shopTriggerArea.pressed

                        Row {
                            id: shopTriggerRow
                            anchors.centerIn: parent
                            spacing: 6

                            SvgIcon {
                                name: "shop_bag"
                                size: 13
                                tint: root.mitosisOpen ? "#FFFFFF" : root.accentColor
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: "SHOP / RELEASES"
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            SvgIcon {
                                name: root.mitosisOpen ? "chevron_up" : "chevron_down"
                                size: 12
                                tint: "#CBD5E1"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        MouseArea {
                            id: shopTriggerArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    SteamService.toggleMitosis()
                                }
                            }
                        }
                        GlassTooltip {
                            text: root.mitosisOpen ? "Hide store & upcoming releases" : "Open store & upcoming releases drawer"
                            hovered: shopTriggerArea.containsMouse && !shopTriggerArea.pressed
                            preferBelow: true
                        }
                    }
                }

                // Z2..Z4: Top 3 Most Recently Played Games
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 6

                    Repeater {
                        model: root.recentGames

                        GlassSurface {
                            id: gameRow
                            Layout.fillWidth: true
                            Layout.preferredHeight: 66
                            radius: 12
                            variant: "card"
                            hovered: rowHover.containsMouse

                            MouseArea {
                                id: rowHover
                                anchors.fill: parent
                                hoverEnabled: true
                                acceptedButtons: Qt.NoButton
                            }

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 6
                                anchors.rightMargin: 10
                                spacing: 10

                                // 130x60 Game Capsule Art (local cache + multi-CDN Steam fallback)
                                Rectangle {
                                    id: capsuleBox
                                    Layout.preferredWidth: 130
                                    Layout.preferredHeight: 56
                                    radius: Math.min(8 * root.innerRadiusScale, 16)
                                    color: Qt.rgba(0.08, 0.10, 0.18, 0.85)
                                    border.width: 1
                                    border.color: Qt.rgba(1.0, 1.0, 1.0, 0.12)
                                    clip: true

                                    property int artAttempt: 0
                                    readonly property string gameAppId: String(modelData.appid || "")
                                    readonly property string primaryArt: modelData.capsule_url ? String(modelData.capsule_url) : ""
                                    readonly property string resolvedArtSource: {
                                        if (artAttempt === 0 && primaryArt.length > 0) return primaryArt
                                        if (gameAppId.length === 0) return ""
                                        if (artAttempt <= 1) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + gameAppId + "/header.jpg"
                                        if (artAttempt === 2) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + gameAppId + "/capsule_616x353.jpg"
                                        if (artAttempt === 3) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + gameAppId + "/library_600x900.jpg"
                                        return ""
                                    }
                                    onPrimaryArtChanged: artAttempt = 0
                                    onGameAppIdChanged: artAttempt = 0

                                    Image {
                                        id: gameArtImg
                                        anchors.fill: parent
                                        source: capsuleBox.resolvedArtSource
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true
                                        visible: status === Image.Ready
                                        onStatusChanged: {
                                            if (status === Image.Error && capsuleBox.artAttempt < 4) {
                                                capsuleBox.artAttempt += 1
                                            }
                                        }
                                    }

                                    Text {
                                        anchors.centerIn: parent
                                        width: parent.width - 12
                                        text: String(modelData.name || "Steam App")
                                        color: root.textMuted
                                        font.pixelSize: 10
                                        font.bold: true
                                        horizontalAlignment: Text.AlignHCenter
                                        elide: Text.ElideRight
                                        visible: gameArtImg.status !== Image.Ready
                                    }
                                }

                                // Game Title + Last Played + Hours
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3

                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.name || "")
                                        color: root.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                        elide: Text.ElideRight
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.last_played_text || "Never")
                                              + "  |  "
                                              + String(modelData.playtime_text || "0m")
                                        color: root.textMuted
                                        font.pixelSize: 11
                                        elide: Text.ElideRight
                                    }
                                }

                                // PLAY Button
                                GlassSurface {
                                    Layout.preferredHeight: 30
                                    Layout.preferredWidth: playBtnRow.implicitWidth + 16
                                    radius: 15
                                    variant: "button"
                                    active: true
                                    tintColor: root.accentColor
                                    hovered: playBtnArea.containsMouse
                                    pressed: playBtnArea.pressed

                                    Row {
                                        id: playBtnRow
                                        anchors.centerIn: parent
                                        spacing: 5

                                        SvgIcon {
                                            name: "play"
                                            size: 12
                                            tint: "#FFFFFF"
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: "PLAY"
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: playBtnArea
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                SteamService.launchGame(String(modelData.appid))
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Launch " + String(modelData.name || "game") + " via Steam"
                                        hovered: playBtnArea.containsMouse && !playBtnArea.pressed
                                    }
                                }

                                // WORKSHOP Button
                                GlassSurface {
                                    Layout.preferredWidth: 30
                                    Layout.preferredHeight: 30
                                    radius: 15
                                    variant: "button"
                                    hovered: workshopArea.containsMouse
                                    pressed: workshopArea.pressed

                                    SvgIcon {
                                        anchors.centerIn: parent
                                        name: "workshop_wrench"
                                        size: 14
                                        tint: "#E2E8F0"
                                    }

                                    MouseArea {
                                        id: workshopArea
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                SteamService.openWorkshop(String(modelData.appid))
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Open Steam Workshop for " + String(modelData.name || "game")
                                        hovered: workshopArea.containsMouse && !workshopArea.pressed
                                    }
                                }
                            }
                        }
                    }

                    // Empty library placeholder
                    GlassSurface {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        radius: 12
                        variant: "card"
                        recessed: true
                        visible: !root.recentGames || root.recentGames.length === 0

                        Column {
                            anchors.centerIn: parent
                            spacing: 6

                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: "No local Steam games detected"
                                color: root.textSecondary
                                font.pixelSize: 13
                                font.bold: true
                            }

                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: "Install games or open SHOP / RELEASES below"
                                color: root.textMuted
                                font.pixelSize: 11
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }
                }
            }
        }

        // =====================================================================
        // W1c: Compact Over-Window Mini Mode (502 x 108, R = 15px, Pad = 16px)
        // =====================================================================
        Item {
            id: w1CompactPanel
            x: root.w1cX
            y: root.w1cY
            width: 502
            height: 108
            visible: root.isCompact

            RowLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 12

                // #1 Game Capsule (130x60, local cache + multi-CDN Steam fallback)
                Rectangle {
                    id: compactCapsuleBox
                    Layout.preferredWidth: 130
                    Layout.preferredHeight: 60
                    radius: Math.min(8 * root.innerRadiusScale, 16)
                    color: Qt.rgba(0.08, 0.10, 0.18, 0.85)
                    border.width: 1
                    border.color: Qt.rgba(1.0, 1.0, 1.0, 0.15)
                    clip: true

                    property int artAttempt: 0
                    readonly property string topAppId: (root.topGame && root.topGame.appid) ? String(root.topGame.appid) : ""
                    readonly property string topPrimaryArt: (root.topGame && root.topGame.capsule_url) ? String(root.topGame.capsule_url) : ""
                    readonly property string resolvedArtSource: {
                        if (artAttempt === 0 && topPrimaryArt.length > 0) return topPrimaryArt
                        if (topAppId.length === 0) return ""
                        if (artAttempt <= 1) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + topAppId + "/header.jpg"
                        if (artAttempt === 2) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + topAppId + "/capsule_616x353.jpg"
                        if (artAttempt === 3) return "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + topAppId + "/library_600x900.jpg"
                        return ""
                    }
                    onTopPrimaryArtChanged: artAttempt = 0
                    onTopAppIdChanged: artAttempt = 0

                    Image {
                        id: compactArtImg
                        anchors.fill: parent
                        source: compactCapsuleBox.resolvedArtSource
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        visible: status === Image.Ready
                        onStatusChanged: {
                            if (status === Image.Error && compactCapsuleBox.artAttempt < 4) {
                                compactCapsuleBox.artAttempt += 1
                            }
                        }
                    }

                    Text {
                        anchors.centerIn: parent
                        width: parent.width - 10
                        text: root.topGame ? String(root.topGame.name || "Steam") : "Steam"
                        color: root.textMuted
                        font.pixelSize: 10
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        visible: compactArtImg.status !== Image.Ready
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2

                    Text {
                        Layout.fillWidth: true
                        text: root.topGame ? String(root.topGame.name || "Steam Library") : "Steam Library"
                        color: root.textPrimary
                        font.pixelSize: 13
                        font.bold: true
                        elide: Text.ElideRight
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.topGame
                              ? (String(root.topGame.last_played_text || "Never") + " | " + String(root.topGame.playtime_text || "0m"))
                              : "Ready"
                        color: root.textMuted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }

                // Compact PLAY
                GlassSurface {
                    Layout.preferredWidth: 74
                    Layout.preferredHeight: 32
                    radius: 16
                    variant: "button"
                    active: true
                    tintColor: root.accentColor
                    hovered: compactPlayMouse.containsMouse
                    pressed: compactPlayMouse.pressed
                    opacity: root.topGame ? 1.0 : 0.45

                    Row {
                        anchors.centerIn: parent
                        spacing: 5
                        SvgIcon {
                            name: "play"
                            size: 12
                            tint: "#FFFFFF"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: "PLAY"
                            color: root.textPrimary
                            font.pixelSize: 10
                            font.bold: true
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: compactPlayMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        enabled: Boolean(root.topGame)
                        onClicked: {
                            if (root.svcAvailable && root.topGame) {
                                SteamService.launchGame(String(root.topGame.appid))
                            }
                        }
                    }
                    GlassTooltip {
                        text: root.topGame ? ("Launch " + String(root.topGame.name || "game")) : "No game available"
                        hovered: compactPlayMouse.containsMouse && !compactPlayMouse.pressed
                    }
                }

                // Compact WORKSHOP
                GlassSurface {
                    Layout.preferredWidth: 32
                    Layout.preferredHeight: 32
                    radius: 16
                    variant: "button"
                    hovered: compactWorkshopMouse.containsMouse
                    pressed: compactWorkshopMouse.pressed
                    opacity: root.topGame ? 1.0 : 0.45

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "workshop_wrench"
                        size: 14
                        tint: "#E2E8F0"
                    }

                    MouseArea {
                        id: compactWorkshopMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        enabled: Boolean(root.topGame)
                        onClicked: {
                            if (root.svcAvailable && root.topGame) {
                                SteamService.openWorkshop(String(root.topGame.appid))
                            }
                        }
                    }
                    GlassTooltip {
                        text: "Open Steam Workshop"
                        hovered: compactWorkshopMouse.containsMouse && !compactWorkshopMouse.pressed
                    }
                }

                // Compact SHOP trigger (expands & opens Dual-Down Mitosis)
                GlassSurface {
                    Layout.preferredWidth: 32
                    Layout.preferredHeight: 32
                    radius: 16
                    variant: "button"
                    hovered: compactShopMouse.containsMouse
                    pressed: compactShopMouse.pressed

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "shop_bag"
                        size: 14
                        tint: root.accentColor
                    }

                    MouseArea {
                        id: compactShopMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                SteamService.setMitosisOpen(true)
                            }
                        }
                    }
                    GlassTooltip {
                        text: "Expand Steam Store & Upcoming Releases"
                        hovered: compactShopMouse.containsMouse && !compactShopMouse.pressed
                    }
                }
            }
        }

        // =====================================================================
        // W2 (Bottom/Top-Left, 272 x 260): Store & Upcoming Releases
        // =====================================================================
        Item {
            id: w2ShopPanelClip
            x: glassPanel.effectiveRect2.x
            y: glassPanel.effectiveRect2.y
            width: glassPanel.effectiveRect2.width
            height: glassPanel.effectiveRect2.height
            clip: glassPanel.effectiveChild2Progress < 0.995
            opacity: glassPanel.child2ContentOpacity
            visible: !root.isCompact && glassPanel.effectiveChild2Progress > 0.01

            Item {
                id: w2ShopPanel
                x: 0
                y: root.alignBottom ? 0 : (parent.height - 260)
                width: 272
                height: 260

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    SvgIcon {
                        name: "shop_bag"
                        size: 13
                        tint: root.accentColor
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.isOffline ? "RELEASES (OFFLINE)" : "STORE RELEASES"
                        color: root.textPrimary
                        font.pixelSize: 10
                        font.bold: true
                        elide: Text.ElideRight
                    }

                    GlassSurface {
                        width: 22
                        height: 22
                        radius: 11
                        variant: "button"
                        hovered: w2CloseMouse.containsMouse
                        pressed: w2CloseMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 11
                            tint: "#CBD5E1"
                        }

                        MouseArea {
                            id: w2CloseMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    SteamService.setMitosisOpen(false)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Close Store & Releases drawer"
                            hovered: w2CloseMouse.containsMouse && !w2CloseMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                // Filter Pills: ALL | NEW | UPCOMING | WISHLIST
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 4

                    Repeater {
                        model: [
                            { key: "all", label: "ALL" },
                            { key: "new_releases", label: "NEW" },
                            { key: "upcoming", label: "SOON" },
                            { key: "wishlist", label: "WISH" }
                        ]

                        GlassSurface {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 22
                            radius: 11
                            variant: "pill"
                            active: root.activeW2Tab === modelData.key
                            hovered: tabFilterArea.containsMouse

                            Text {
                                anchors.centerIn: parent
                                text: modelData.label
                                color: (root.activeW2Tab === modelData.key) ? root.textPrimary : root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }

                            MouseArea {
                                id: tabFilterArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        SteamService.setW2Tab(modelData.key)
                                    }
                                }
                            }
                        }
                    }
                }

                // Scrollable Releases List
                ListView {
                    id: releaseList
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 6
                    topMargin: 3
                    bottomMargin: 4
                    model: root.featuredReleases

                    delegate: GlassSurface {
                        x: 4
                        width: releaseList.width - 8
                        height: 46
                        radius: 9
                        readonly property bool isSelected: (root.selectedRelease && String(root.selectedRelease.appid || "") === String(modelData.appid || ""))
                        variant: "card"
                        active: isSelected
                        hovered: releaseDelegateMouse.containsMouse

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            spacing: 6

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2

                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.title || "")
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                    font.bold: true
                                    elide: Text.ElideRight
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: modelData.is_wishlisted
                                          ? "WISHLISTED"
                                          : (modelData.is_new_release
                                             ? "NEW RELEASE"
                                             : (modelData.is_upcoming ? "UPCOMING" : "FEATURED"))
                                    color: modelData.is_wishlisted
                                           ? root.accentColor
                                           : (modelData.is_new_release ? (root.isLightMode ? "#047857" : "#4ADE80") : root.textMuted)
                                    font.pixelSize: 9
                                    font.bold: Boolean(modelData.is_new_release || modelData.is_wishlisted)
                                    elide: Text.ElideRight
                                }
                            }

                            GlassSurface {
                                Layout.preferredWidth: 36
                                Layout.preferredHeight: 18
                                radius: 6
                                variant: "pill"
                                active: true
                                tintColor: "#16A34A"
                                visible: Number(modelData.discount_percent || 0) > 0

                                Text {
                                    anchors.centerIn: parent
                                    text: "-" + String(modelData.discount_percent) + "%"
                                    color: root.textPrimary
                                    font.pixelSize: 9
                                    font.bold: true
                                }
                            }

                            Text {
                                text: String(modelData.price_eur || "TBA")
                                color: root.textSecondary
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }

                        MouseArea {
                            id: releaseDelegateMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: {
                                if (root.svcAvailable) {
                                    SteamService.selectRelease(String(modelData.appid))
                                }
                            }
                            onClicked: {
                                if (root.svcAvailable) {
                                    SteamService.selectRelease(String(modelData.appid))
                                }
                            }
                        }
                    }

                    Text {
                        anchors.centerIn: parent
                        text: root.isLoading ? "Loading Store..." : "No store releases"
                        color: root.textMuted
                        font.pixelSize: 11
                        visible: releaseList.count === 0
                    }
                }
            }
            }
        }

        // =====================================================================
        // W3 (Bottom/Top-Right, 272 x 260): Trailer & News Preview
        // =====================================================================
        Item {
            id: w3TrailerPanelClip
            x: glassPanel.effectiveRect3.x
            y: glassPanel.effectiveRect3.y
            width: glassPanel.effectiveRect3.width
            height: glassPanel.effectiveRect3.height
            clip: glassPanel.effectiveChild3Progress < 0.995
            opacity: glassPanel.child3ContentOpacity
            visible: !root.isCompact && glassPanel.effectiveChild3Progress > 0.01

            Item {
                id: w3TrailerPanel
                x: 0
                y: root.alignBottom ? 0 : (parent.height - 260)
                width: 272
                height: 260

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 7

                // Header: Selected Game Title + Store Link
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Text {
                        Layout.fillWidth: true
                        text: (root.selectedRelease && root.selectedRelease.title)
                              ? String(root.selectedRelease.title)
                              : "Select a Release"
                        color: root.textPrimary
                        font.pixelSize: 11
                        font.bold: true
                        elide: Text.ElideRight
                    }

                    GlassSurface {
                        width: 22
                        height: 22
                        radius: 11
                        variant: "button"
                        hovered: w3StoreLinkMouse.containsMouse
                        pressed: w3StoreLinkMouse.pressed
                        visible: Boolean(root.selectedRelease && root.selectedRelease.appid)

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "external_link"
                            size: 11
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: w3StoreLinkMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable && root.selectedRelease && root.selectedRelease.appid) {
                                    SteamService.openStorePage(String(root.selectedRelease.appid))
                                }
                            }
                        }
                    }
                }

                // 16:9 Trailer Video / Thumbnail Container (248 x 124)
                Rectangle {
                    id: trailerBox
                    Layout.fillWidth: true
                    Layout.preferredHeight: 124
                    radius: Math.min(10 * root.innerRadiusScale, 20)
                    color: Qt.rgba(0.04, 0.05, 0.09, 0.88)
                    border.width: 1
                    border.color: Qt.rgba(1.0, 1.0, 1.0, 0.14)
                    clip: true

                    Image {
                        anchors.fill: parent
                        source: root.trailerThumbnail
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        visible: status === Image.Ready
                    }

                    MediaPlayer {
                        id: trailerPlayer
                        source: (root.mitosisOpen && root.trailerPlaying && root.trailerUrl.length > 0)
                                ? root.trailerUrl
                                : ""
                        audioOutput: AudioOutput {
                            id: trailerAudio
                            muted: root.trailerMuted
                            volume: 0.8
                        }
                        videoOutput: trailerVideo
                        onSourceChanged: {
                            if (source.toString().length > 0) {
                                play()
                            } else {
                                stop()
                            }
                        }
                    }

                    VideoOutput {
                        id: trailerVideo
                        anchors.fill: parent
                        fillMode: VideoOutput.PreserveAspectCrop
                        visible: root.trailerPlaying && root.trailerUrl.length > 0
                    }

                    // Overlay Play/Stop + Mute/Unmute Controls
                    Row {
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.margins: 6
                        spacing: 6

                        GlassSurface {
                            width: 26
                            height: 26
                            radius: 13
                            variant: "button"
                            hovered: trailerPlayMouse.containsMouse
                            pressed: trailerPlayMouse.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: root.trailerPlaying ? "stop" : "play"
                                size: 12
                                tint: "#FFFFFF"
                            }

                            MouseArea {
                                id: trailerPlayMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        SteamService.toggleTrailerPlay()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: root.trailerPlaying ? "Stop trailer preview" : "Play game trailer preview"
                                hovered: trailerPlayMouse.containsMouse && !trailerPlayMouse.pressed
                            }
                        }

                        GlassSurface {
                            height: 26
                            width: muteRow.implicitWidth + 12
                            radius: 13
                            variant: "button"
                            active: !root.trailerMuted
                            tintColor: !root.trailerMuted ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                            hovered: trailerMuteMouse.containsMouse
                            pressed: trailerMuteMouse.pressed

                            Row {
                                id: muteRow
                                anchors.centerIn: parent
                                spacing: 4

                                SvgIcon {
                                    name: "volume"
                                    size: 12
                                    tint: root.trailerMuted ? "#94A3B8" : "#FFFFFF"
                                    anchors.verticalCenter: parent.verticalCenter
                                }

                                Text {
                                    text: root.trailerMuted ? "MUTE" : "DUCK"
                                    color: root.trailerMuted ? root.textSecondary : root.textPrimary
                                    font.pixelSize: 9
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }

                            MouseArea {
                                id: trailerMuteMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        SteamService.toggleTrailerMute()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: root.trailerMuted ? "Unmute trailer (ducks music)" : "Mute trailer audio"
                                hovered: trailerMuteMouse.containsMouse && !trailerMuteMouse.pressed
                            }
                        }
                    }
                }

                // Tags Row
                Row {
                    Layout.fillWidth: true
                    spacing: 4

                    Repeater {
                        model: root.releaseTags.slice(0, 3)

                        GlassSurface {
                            height: 18
                            width: Math.min(78, tagLbl.implicitWidth + 10)
                            radius: 9
                            variant: "pill"

                            Text {
                                id: tagLbl
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.leftMargin: 5
                                anchors.rightMargin: 5
                                horizontalAlignment: Text.AlignHCenter
                                text: String(modelData)
                                color: root.textSecondary
                                font.pixelSize: 9
                                elide: Text.ElideRight
                            }
                        }
                    }
                }

                // Action Row: [+ Wishlist] + [Open Store Page]
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    GlassSurface {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 26
                        radius: 13
                        readonly property bool wishlisted: Boolean(root.selectedRelease && root.selectedRelease.is_wishlisted)
                        variant: "button"
                        active: wishlisted
                        tintColor: wishlisted ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                        hovered: w3WishlistMouse.containsMouse
                        pressed: w3WishlistMouse.pressed

                        Row {
                            anchors.centerIn: parent
                            spacing: 4

                            SvgIcon {
                                name: parent.parent.wishlisted ? "check" : "plus"
                                size: 11
                                tint: parent.parent.wishlisted ? root.accentColor : "#FFFFFF"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: parent.parent.wishlisted ? "Wishlisted" : "Wishlist"
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        MouseArea {
                            id: w3WishlistMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: Boolean(root.selectedRelease && root.selectedRelease.appid)
                            onClicked: {
                                if (root.svcAvailable && root.selectedRelease && root.selectedRelease.appid) {
                                    SteamService.toggleWishlist(String(root.selectedRelease.appid))
                                }
                            }
                        }
                        GlassTooltip {
                            text: parent.wishlisted ? "Remove from local wishlist" : "Add game to local wishlist"
                            hovered: w3WishlistMouse.containsMouse && !w3WishlistMouse.pressed
                        }
                    }

                    GlassSurface {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 26
                        radius: 13
                        variant: "button"
                        hovered: w3StorePageMouse.containsMouse
                        pressed: w3StorePageMouse.pressed

                        Row {
                            anchors.centerIn: parent
                            spacing: 4

                            SvgIcon {
                                name: "external_link"
                                size: 11
                                tint: "#E2E8F0"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: "Store Page"
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        MouseArea {
                            id: w3StorePageMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: Boolean(root.selectedRelease && root.selectedRelease.appid)
                            onClicked: {
                                if (root.svcAvailable && root.selectedRelease && root.selectedRelease.appid) {
                                    SteamService.openStorePage(String(root.selectedRelease.appid))
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Open Steam Store page in browser"
                            hovered: w3StorePageMouse.containsMouse && !w3StorePageMouse.pressed
                        }
                    }
                }

                // Latest Steam News RSS strip
                GlassSurface {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 24
                    radius: 8
                    variant: "card"
                    recessed: true
                    hovered: w3NewsMouse.containsMouse

                    Text {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        verticalAlignment: Text.AlignVCenter
                        text: (root.newsItems && root.newsItems.length > 0)
                              ? ("NEWS: " + String(root.newsItems[0].title || ""))
                              : (root.selectedRelease && root.selectedRelease.release_date
                                 ? ("Release: " + String(root.selectedRelease.release_date))
                                 : "Steam News RSS ready")
                        color: root.textMuted
                        font.pixelSize: 9
                        elide: Text.ElideRight
                    }

                    MouseArea {
                        id: w3NewsMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        enabled: Boolean(root.newsItems && root.newsItems.length > 0 && root.newsItems[0].url)
                        onClicked: {
                            if (root.svcAvailable && root.newsItems && root.newsItems.length > 0) {
                                SteamService.openExternalUrl(String(root.newsItems[0].url))
                            }
                        }
                    }
                }
            }
            }
        }
    }
}
