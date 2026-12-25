// Widget 02: Anime Planning of Today (W1 540x280, W1c 466x150, Right Mitosis W2 340x280)
import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    implicitWidth: 896
    implicitHeight: 280
    width: 896
    height: 280

    readonly property bool svcAvailable: (typeof AnimeService !== "undefined" && AnimeService !== null)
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

    readonly property bool isCompact: svcAvailable ? Boolean(AnimeService.isCompact) : false
    readonly property bool mitosisOpen: svcAvailable ? Boolean(AnimeService.mitosisOpen) : false
    readonly property bool setupRequired: svcAvailable ? Boolean(AnimeService.setupRequired) : true
    readonly property string accountStatus: svcAvailable ? String(AnimeService.accountStatus) : "SETUP_REQUIRED"
    readonly property string statusMessage: svcAvailable ? String(AnimeService.statusMessage) : ""
    readonly property int airingTodayCount: svcAvailable ? Number(AnimeService.airingTodayCount) : 0
    readonly property int watchingCount: svcAvailable ? Number(AnimeService.watchingCount) : 0
    readonly property bool isRefreshing: svcAvailable ? Boolean(AnimeService.isRefreshing) : false
    readonly property string selectedDay: svcAvailable ? String(AnimeService.selectedDay) : "today"
    readonly property var animeItems: svcAvailable ? AnimeService.animeItems : []
    readonly property var todayItems: svcAvailable ? AnimeService.todayItems : []
    readonly property var dayItems: svcAvailable ? AnimeService.dayItems : []
    readonly property var selectedAnime: svcAvailable ? AnimeService.selectedAnime : ({})
    readonly property var previousAiringAnime: svcAvailable ? AnimeService.previousAiringAnime : ({})
    readonly property var nextAiringAnime: svcAvailable ? AnimeService.nextAiringAnime : ({})

    readonly property var defaultPagerSlots: [
        { widget_id: "02_anime_planning", active: true, has_pulse: false, urgent: false },
        { widget_id: "03_osu_profile", active: false, has_pulse: false, urgent: false },
        { widget_id: "04_steam_releases", active: false, has_pulse: false, urgent: false },
        { widget_id: "08_mailbox_notifications", active: false, has_pulse: false, urgent: false }
    ]
    readonly property var pagerSlots: (svcAvailable && AnimeService.pagerSlots && AnimeService.pagerSlots.length > 0)
                                      ? AnimeService.pagerSlots
                                      : defaultPagerSlots

    readonly property var activeItem: {
        if (selectedAnime && Number(selectedAnime.mal_id || 0) > 0) {
            return selectedAnime
        }
        if (todayItems && todayItems.length > 0) {
            return todayItems[0]
        }
        if (animeItems && animeItems.length > 0) {
            return animeItems[0]
        }
        return ({})
    }
    readonly property bool hasActiveItem: Number(activeItem.mal_id || 0) > 0

    property bool _pinnedW2: false

    function setMitosisOpen(openState) {
        if (root.isCompact) {
            openState = false
        }
        if (root.svcAvailable) {
            AnimeService.setMitosisOpen(openState)
        }
    }

    function updateHoverMitosis() {
        if (root.isCompact) {
            return
        }
        var hovering = w1Hover.hovered || gapHover.hovered || w2Hover.hovered
        if (hovering) {
            hoverCloseTimer.stop()
            if (!root.mitosisOpen) {
                root.setMitosisOpen(true)
            }
        } else if (!root._pinnedW2 && root.mitosisOpen) {
            hoverCloseTimer.restart()
        }
    }

    Timer {
        id: hoverCloseTimer
        interval: 220
        repeat: false
        onTriggered: {
            var hovering = w1Hover.hovered || gapHover.hovered || w2Hover.hovered
            if (!hovering && !root._pinnedW2 && root.mitosisOpen) {
                root.setMitosisOpen(false)
            }
        }
    }

    onIsCompactChanged: {
        if (isCompact) {
            root._pinnedW2 = false
            hoverCloseTimer.stop()
        }
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_left"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1X: alignRight ? 356 : (alignCenterX ? Math.round(178 * (1.0 - glassPanel.mitosisProgress)) : 0)
    readonly property int w1cX: alignRight ? 430 : (alignCenterX ? 215 : 0)
    readonly property int w1cY: alignBottom ? 130 : (alignCenterY ? 65 : 0)
    readonly property int w2X: alignRight ? 0 : (w1X + 556)

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "02_anime_planning"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.mitosisOpen) ? 1.0 : 0.0
        primaryRect: root.isCompact ? Qt.rect(root.w1cX, root.w1cY, 466, 150) : Qt.rect(root.w1X, 0, 540, 280)
        childRect2: (!root.isCompact && root.mitosisOpen) ? Qt.rect(root.w2X, 0, 340, 280) : Qt.rect(0, 0, 0, 0)

        // =====================================================================
        // W1: Expanded Wallpaper Mode (540 x 280, R = 25px)
        // =====================================================================
        Item {
            id: w1Panel
            x: root.w1X
            y: 0
            width: 540
            height: 280
            visible: !root.isCompact

            HoverHandler {
                id: w1Hover
                onHoveredChanged: root.updateHoverMitosis()
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                // Header Row: TopLeftSlotPager + Today badge + Refresh + Mitosis toggle
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 24
                    spacing: 8

                    TopLeftSlotPager {
                        id: w1Pager
                        slots: root.pagerSlots
                        accentColor: root.accentColor
                        onSlotSelected: function(widgetId) {
                            if (root.svcAvailable) {
                                AnimeService.selectSlot(widgetId)
                            }
                        }
                        onCycleRequested: function(delta) {
                            if (root.svcAvailable) {
                                AnimeService.cycleSlot(delta)
                            }
                        }
                    }

                    GlassSurface {
                        Layout.preferredHeight: 20
                        Layout.preferredWidth: statusRow.implicitWidth + 14
                        radius: 10
                        variant: "pill"
                        active: root.airingTodayCount > 0

                        Row {
                            id: statusRow
                            anchors.centerIn: parent
                            spacing: 5

                            SvgIcon {
                                name: root.setupRequired ? "lock_vault" : "clock_schedule"
                                size: 11
                                tint: root.airingTodayCount > 0 ? root.accentColor : "#CBD5E1"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: root.setupRequired
                                      ? (root.accountStatus === "USERNAME_REQUIRED" ? "MAL USERNAME REQUIRED" : "MAL SETUP REQUIRED")
                                      : ("TODAY: " + root.airingTodayCount + " AIRING")
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Compact Prev Airing Mini-Cover Peek Pill
                    GlassSurface {
                        visible: Number(root.previousAiringAnime.mal_id || 0) > 0
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: prevPeekRow.implicitWidth + 12
                        radius: 12
                        readonly property bool isSel: Number(root.previousAiringAnime.mal_id || 0) === Number(root.activeItem.mal_id || 0)
                        variant: "pill"
                        active: isSel
                        hovered: prevPeekHover.containsMouse
                        pressed: prevPeekHover.pressed

                        Row {
                            id: prevPeekRow
                            anchors.centerIn: parent
                            spacing: 4

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "PREV"
                                color: root.textMuted
                                font.pixelSize: 8
                                font.bold: true
                            }

                            Rectangle {
                                width: 16
                                height: 16
                                radius: Math.min(4 * root.innerRadiusScale, 8)
                                clip: true
                                color: Qt.rgba(1, 1, 1, 0.10)
                                anchors.verticalCenter: parent.verticalCenter

                                Image {
                                    anchors.fill: parent
                                    source: root.previousAiringAnime.cover_url ? String(root.previousAiringAnime.cover_url) : ""
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true
                                    smooth: true
                                }
                            }
                        }

                        MouseArea {
                            id: prevPeekHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable && Number(root.previousAiringAnime.mal_id || 0) > 0) {
                                    AnimeService.selectAnime(Number(root.previousAiringAnime.mal_id))
                                }
                            }
                        }

                        GlassTooltip {
                            text: "Previous aired: " + String(root.previousAiringAnime.title || "")
                            hovered: prevPeekHover.containsMouse && !prevPeekHover.pressed
                            preferBelow: true
                        }
                    }

                    // Compact Next Airing Mini-Cover Peek Pill
                    GlassSurface {
                        visible: Number(root.nextAiringAnime.mal_id || 0) > 0
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: nextPeekRow.implicitWidth + 12
                        radius: 12
                        readonly property bool isSel: Number(root.nextAiringAnime.mal_id || 0) === Number(root.activeItem.mal_id || 0)
                        variant: "pill"
                        active: isSel
                        hovered: nextPeekHover.containsMouse
                        pressed: nextPeekHover.pressed

                        Row {
                            id: nextPeekRow
                            anchors.centerIn: parent
                            spacing: 4

                            Rectangle {
                                width: 16
                                height: 16
                                radius: Math.min(4 * root.innerRadiusScale, 8)
                                clip: true
                                color: Qt.rgba(1, 1, 1, 0.10)
                                anchors.verticalCenter: parent.verticalCenter

                                Image {
                                    anchors.fill: parent
                                    source: root.nextAiringAnime.cover_url ? String(root.nextAiringAnime.cover_url) : ""
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true
                                    smooth: true
                                }
                            }

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "NEXT"
                                color: root.accentColor
                                font.pixelSize: 8
                                font.bold: true
                            }
                        }

                        MouseArea {
                            id: nextPeekHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable && Number(root.nextAiringAnime.mal_id || 0) > 0) {
                                    AnimeService.selectAnime(Number(root.nextAiringAnime.mal_id))
                                }
                            }
                        }

                        GlassTooltip {
                            text: "Next airing: " + String(root.nextAiringAnime.title || "")
                            hovered: nextPeekHover.containsMouse && !nextPeekHover.pressed
                            preferBelow: true
                        }
                    }

                    // Refresh Button
                    GlassSurface {
                        width: 24
                        height: 24
                        radius: 12
                        variant: "button"
                        hovered: animeRefreshMouse.containsMouse
                        pressed: animeRefreshMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 13
                            tint: root.isRefreshing ? root.accentColor : "#E2E8F0"
                        }

                        MouseArea {
                            id: animeRefreshMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    AnimeService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh anime schedule"
                            hovered: animeRefreshMouse.containsMouse && !animeRefreshMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Toggle Right Mitosis W2 Button
                    GlassSurface {
                        width: 24
                        height: 24
                        radius: 12
                        variant: "button"
                        active: root.mitosisOpen
                        hovered: animeExpandMouse.containsMouse
                        pressed: animeExpandMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.mitosisOpen ? "close" : "chevron_right"
                            size: 13
                            tint: root.mitosisOpen ? root.accentColor : "#E2E8F0"
                        }

                        MouseArea {
                            id: animeExpandMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root._pinnedW2 = !root.mitosisOpen
                                root.setMitosisOpen(!root.mitosisOpen)
                            }
                        }
                        GlassTooltip {
                            text: root.mitosisOpen ? "Collapse details drawer" : "Expand seasonal schedule drawer"
                            hovered: animeExpandMouse.containsMouse && !animeExpandMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                // Z1 + Z2 + Z3: Active Anime Hero or Setup Card (136px)
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 136

                    // Setup Required Placeholder when unconfigured and no items
                    GlassSurface {
                        anchors.fill: parent
                        visible: root.setupRequired && !root.hasActiveItem
                        radius: 16
                        variant: "card"

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 16
                            spacing: 14

                            GlassSurface {
                                width: 56
                                height: 56
                                radius: 14
                                variant: "button"
                                active: true

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "lock_vault"
                                    size: 26
                                    tint: root.accentColor
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4

                                Text {
                                    text: root.accountStatus === "USERNAME_REQUIRED"
                                          ? "MyAnimeList Username Required"
                                          : "MyAnimeList Setup Required"
                                    color: root.textPrimary
                                    font.pixelSize: 14
                                    font.bold: true
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: root.statusMessage.length > 0
                                          ? root.statusMessage
                                          : "Connect MAL PKCE OAuth2 via Settings Hub to sync watching list, AniList airing times, and stream links."
                                    color: root.textSecondary
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                    maximumLineCount: 3
                                }
                            }
                        }
                    }

                    // Active Hero Card (Z1 Poster + Z2 Meta + Z3 Watch/Lang CTA)
                    RowLayout {
                        anchors.fill: parent
                        visible: root.hasActiveItem
                        spacing: 14

                        // Z1: Key Visual Poster (120 x 136, GPU-masked rounded corners scaled by innerRadiusScale)
                        Item {
                            id: posterBox
                            Layout.preferredWidth: 120
                            Layout.preferredHeight: 136
                            readonly property real effectivePosterRadius: Math.min(18 * root.innerRadiusScale, 32)

                            Rectangle {
                                anchors.fill: parent
                                radius: posterBox.effectivePosterRadius
                                color: Qt.rgba(0.06, 0.08, 0.14, 0.72)
                            }

                            Rectangle {
                                id: posterMask
                                anchors.fill: parent
                                radius: posterBox.effectivePosterRadius
                                visible: false
                                layer.enabled: true
                            }

                            Image {
                                id: posterImg
                                anchors.fill: parent
                                source: root.activeItem.cover_url ? String(root.activeItem.cover_url) : ""
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true
                                smooth: true
                                mipmap: true
                                visible: false
                            }

                            MultiEffect {
                                anchors.fill: parent
                                source: posterImg
                                maskEnabled: true
                                maskSource: posterMask
                                visible: posterImg.source.toString().length > 0 && posterImg.status === Image.Ready
                            }

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "star"
                                size: 28
                                tint: root.accentColor
                                visible: !root.activeItem.cover_url || String(root.activeItem.cover_url).length === 0 || posterImg.status !== Image.Ready
                            }

                            Rectangle {
                                anchors.fill: parent
                                radius: posterBox.effectivePosterRadius
                                color: "transparent"
                                border.width: 1
                                border.color: Qt.rgba(1.0, 1.0, 1.0, 0.18)
                            }

                            Rectangle {
                                anchors.left: parent.left
                                anchors.bottom: parent.bottom
                                anchors.margins: 6
                                height: 18
                                width: scoreBadgeRow.implicitWidth + 10
                                radius: Math.min(9 * root.innerRadiusScale, 9)
                                color: Qt.rgba(0.03, 0.04, 0.08, 0.80)

                                Row {
                                    id: scoreBadgeRow
                                    anchors.centerIn: parent
                                    spacing: 3

                                    SvgIcon {
                                        name: "star"
                                        size: 10
                                        tint: root.accentColor
                                        anchors.verticalCenter: parent.verticalCenter
                                    }

                                    Text {
                                        text: String(root.activeItem.score_text || "--")
                                        color: "#F8FAFC"
                                        font.pixelSize: 10
                                        font.bold: true
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                }
                            }
                        }

                        // Z2 + Z3: Series Details + Actions
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 6

                            // Status + Local Airing Time / Countdown
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    text: String(root.activeItem.status_label || "MAL: WATCHING")
                                    color: root.accentColor
                                    font.pixelSize: 10
                                    font.bold: true
                                }

                                Text {
                                    text: "|"
                                    color: Qt.rgba(1.0, 1.0, 1.0, 0.30)
                                    font.pixelSize: 10
                                }

                                SvgIcon {
                                    name: "clock_schedule"
                                    size: 11
                                    tint: "#94A3B8"
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: String(root.activeItem.airing_time_local || "--:--")
                                          + " (" + String(root.activeItem.countdown_text || "") + ")"
                                    color: root.textSecondary
                                    font.pixelSize: 10
                                    elide: Text.ElideRight
                                }
                            }

                            // Series Title (2-line clamped)
                            Text {
                                Layout.fillWidth: true
                                text: String(root.activeItem.title || "")
                                color: root.textPrimary
                                font.pixelSize: 15
                                font.bold: true
                                wrapMode: Text.WordWrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                            }

                            // Episode Progress Counter + Progress Bar + (+1 Ep)
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 4

                                    Text {
                                        text: String(root.activeItem.episode_progress_text || "EPISODE 00 / ??")
                                        color: root.textSecondary
                                        font.pixelSize: 11
                                        font.bold: true
                                    }

                                    GlassSurface {
                                        Layout.fillWidth: true
                                        height: 7
                                        radius: 3.5
                                        variant: "input"
                                        recessed: true

                                        Rectangle {
                                            x: 1
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: (parent.width - 2) * Math.max(0.0, Math.min(1.0, Number(root.activeItem.progress_ratio || 0)))
                                            height: parent.height - 2
                                            radius: Math.min((height / 2) * root.innerRadiusScale, height / 2)
                                            color: root.accentColor
                                        }
                                    }
                                }

                                // +1 Episode Button
                                GlassSurface {
                                    height: 26
                                    width: plusRow.implicitWidth + 14
                                    radius: 13
                                    variant: "button"
                                    hovered: plusEpMouse.containsMouse
                                    pressed: plusEpMouse.pressed

                                    Row {
                                        id: plusRow
                                        anchors.centerIn: parent
                                        spacing: 4

                                        SvgIcon {
                                            name: "plus"
                                            size: 11
                                            tint: "#FFFFFF"
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: "1 Ep"
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: plusEpMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable && root.hasActiveItem) {
                                                AnimeService.incrementEpisode(Number(root.activeItem.mal_id))
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Mark next episode as watched on MAL"
                                        hovered: plusEpMouse.containsMouse && !plusEpMouse.pressed
                                    }
                                }
                            }

                            Item { Layout.fillHeight: true }

                            // Z3: Watch CTA + Adaptive Language Toggle Pills (VOSTFR/VF or SUB/DUB) + External MAL Link
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                readonly property bool showLangSelector: Boolean(root.activeItem.has_stream_site)
                                                                         && String(root.activeItem.lang_primary_label || "").length > 0

                                GlassSurface {
                                    Layout.fillWidth: true
                                    height: 28
                                    radius: 14
                                    variant: "button"
                                    active: true
                                    tintColor: root.accentColor
                                    hovered: watchBtnMouse.containsMouse
                                    pressed: watchBtnMouse.pressed

                                    Row {
                                        anchors.centerIn: parent
                                        spacing: 6

                                        SvgIcon {
                                            name: "play"
                                            size: 12
                                            tint: "#F8FAFC"
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: Boolean(root.activeItem.has_stream_site) ? "Watch" : "Open MAL"
                                            color: root.textPrimary
                                            font.pixelSize: 11
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: watchBtnMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable && root.hasActiveItem) {
                                                AnimeService.watchAnime(Number(root.activeItem.mal_id))
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: Boolean(root.activeItem.has_stream_site)
                                              ? "Open stream page on your configured site"
                                              : "Configure a streaming site URL in Settings Hub (opens MAL otherwise)"
                                        hovered: watchBtnMouse.containsMouse && !watchBtnMouse.pressed
                                    }
                                }

                                // Original / Subtitled Toggle Pill (VOSTFR on FR sites, SUB on EN sites)
                                GlassSurface {
                                    visible: parent.showLangSelector
                                    height: 28
                                    width: origRow.implicitWidth + 12
                                    radius: 14
                                    readonly property bool isSelected: String(root.activeItem.preferred_lang || "original") !== "dub"
                                    variant: "pill"
                                    active: isSelected
                                    hovered: origMouse.containsMouse
                                    pressed: origMouse.pressed

                                    Row {
                                        id: origRow
                                        anchors.centerIn: parent
                                        spacing: 3

                                        SvgIcon {
                                            name: "check"
                                            size: 10
                                            tint: root.accentColor
                                            visible: parent.parent.isSelected
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: String(root.activeItem.lang_primary_label || "SUB")
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: origMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable && root.hasActiveItem) {
                                                AnimeService.setLanguage(Number(root.activeItem.mal_id), "original")
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: String(root.activeItem.lang_primary_tooltip || "Original audio with subtitles")
                                        hovered: origMouse.containsMouse && !origMouse.pressed
                                    }
                                }

                                // Dubbed Toggle Pill (VF on FR sites, DUB on EN sites)
                                GlassSurface {
                                    visible: parent.showLangSelector
                                    height: 28
                                    width: dubRow.implicitWidth + 12
                                    radius: 14
                                    readonly property bool isSelected: String(root.activeItem.preferred_lang || "original") === "dub"
                                    variant: "pill"
                                    active: isSelected
                                    hovered: dubMouse.containsMouse
                                    pressed: dubMouse.pressed
                                    opacity: Boolean(root.activeItem.dub_available) ? 1.0 : 0.65

                                    Row {
                                        id: dubRow
                                        anchors.centerIn: parent
                                        spacing: 3

                                        SvgIcon {
                                            name: "check"
                                            size: 10
                                            tint: root.accentColor
                                            visible: parent.parent.isSelected
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: String(root.activeItem.lang_dub_label || "DUB")
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: dubMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable && root.hasActiveItem) {
                                                AnimeService.setLanguage(Number(root.activeItem.mal_id), "dub")
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: String(root.activeItem.lang_dub_tooltip || "Dubbed audio")
                                        hovered: dubMouse.containsMouse && !dubMouse.pressed
                                    }
                                }

                                // External MAL link
                                GlassSurface {
                                    width: 28
                                    height: 28
                                    radius: 14
                                    variant: "button"
                                    hovered: openMalMouse.containsMouse
                                    pressed: openMalMouse.pressed

                                    SvgIcon {
                                        anchors.centerIn: parent
                                        name: "external_link"
                                        size: 12
                                        tint: "#E2E8F0"
                                    }

                                    MouseArea {
                                        id: openMalMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable && root.hasActiveItem) {
                                                AnimeService.openMalPage(Number(root.activeItem.mal_id))
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Open MyAnimeList page"
                                        hovered: openMalMouse.containsMouse && !openMalMouse.pressed
                                    }
                                }
                            }
                        }
                    }
                }

                // Z4: Horizontal Strip of Today's Airing Anime Cards (508 x 68)
                ListView {
                    id: todayStrip
                    Layout.fillWidth: true
                    Layout.preferredHeight: 68
                    orientation: ListView.Horizontal
                    spacing: 8
                    clip: true
                    model: (root.todayItems && root.todayItems.length > 0) ? root.todayItems : root.animeItems

                    delegate: GlassSurface {
                        width: 162
                        height: 66
                        radius: 12
                        readonly property bool isCurrent: Number(modelData.mal_id) === Number(root.activeItem.mal_id)
                        variant: "card"
                        active: isCurrent

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 3

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 4

                                Text {
                                    text: String(modelData.airing_time_local || "--:--")
                                    color: root.accentColor
                                    font.pixelSize: 10
                                    font.bold: true
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.countdown_text || "")
                                    color: root.textMuted
                                    font.pixelSize: 9
                                    elide: Text.ElideRight
                                }

                                Text {
                                    visible: text.length > 0
                                    text: String(modelData.preferred_lang_label || "")
                                    color: root.textSecondary
                                    font.pixelSize: 8
                                    font.bold: true
                                }
                            }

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
                                text: String(modelData.episode_progress_text || "")
                                color: root.textSecondary
                                font.pixelSize: 9
                                elide: Text.ElideRight
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    AnimeService.selectAnime(Number(modelData.mal_id))
                                }
                            }
                        }
                    }
                }
            }
        }

        // Hover bridge covering the 16px Mitosis gap (flips to left when pinned right)
        Item {
            x: root.alignRight ? 340 : (root.w1X + 540)
            y: 0
            width: 16
            height: 280
            visible: !root.isCompact && root.mitosisOpen

            HoverHandler {
                id: gapHover
                onHoveredChanged: root.updateHoverMitosis()
            }
        }

        // =====================================================================
        // W1c: Compact Over-Window Mini Mode (466 x 150, R = 15px, Pad = 16px)
        // =====================================================================
        Item {
            id: w1cPanel
            x: root.w1cX
            y: root.w1cY
            width: 466
            height: 150
            visible: root.isCompact

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 22
                    spacing: 8

                    TopLeftSlotPager {
                        slots: root.pagerSlots
                        accentColor: root.accentColor
                        onSlotSelected: function(widgetId) {
                            if (root.svcAvailable) {
                                AnimeService.selectSlot(widgetId)
                            }
                        }
                        onCycleRequested: function(delta) {
                            if (root.svcAvailable) {
                                AnimeService.cycleSlot(delta)
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.setupRequired
                              ? "ANIME: SETUP REQUIRED"
                              : ("ANIME TODAY (" + root.airingTodayCount + ")")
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
                        hovered: animeDrawerRefreshMouse.containsMouse
                        pressed: animeDrawerRefreshMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 12
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: animeDrawerRefreshMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    AnimeService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh anime schedule"
                            hovered: animeDrawerRefreshMouse.containsMouse && !animeDrawerRefreshMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 12

                    Rectangle {
                        Layout.preferredWidth: 64
                        Layout.preferredHeight: 84
                        radius: Math.min(10 * root.innerRadiusScale, 20)
                        clip: true
                        color: Qt.rgba(0.05, 0.07, 0.12, 0.7)
                        border.width: 1
                        border.color: Qt.rgba(1.0, 1.0, 1.0, 0.16)

                        Image {
                            anchors.fill: parent
                            source: root.activeItem.cover_url ? String(root.activeItem.cover_url) : ""
                            fillMode: Image.PreserveAspectCrop
                            visible: source.toString().length > 0
                        }

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.setupRequired ? "lock_vault" : "star"
                            size: 20
                            tint: root.accentColor
                            visible: !root.activeItem.cover_url || String(root.activeItem.cover_url).length === 0
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        spacing: 4

                        Text {
                            Layout.fillWidth: true
                            text: root.hasActiveItem
                                  ? String(root.activeItem.title || "")
                                  : "Connect MyAnimeList in Settings"
                            color: root.textPrimary
                            font.pixelSize: 13
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            SvgIcon {
                                name: "clock_schedule"
                                size: 11
                                tint: root.accentColor
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.hasActiveItem
                                      ? (String(root.activeItem.airing_time_local || "--:--")
                                         + " | " + String(root.activeItem.countdown_text || "")
                                         + " | " + String(root.activeItem.episode_progress_text || ""))
                                      : "No active schedule"
                                color: root.textSecondary
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                        }

                        Item { Layout.fillHeight: true }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            visible: root.hasActiveItem

                            GlassSurface {
                                Layout.fillWidth: true
                                height: 26
                                radius: 13
                                variant: "pill"
                                active: true
                                tintColor: root.accentColor
                                hovered: compactWatchMouse.containsMouse
                                pressed: compactWatchMouse.pressed

                                Row {
                                    anchors.centerIn: parent
                                    spacing: 5

                                    SvgIcon {
                                        name: "play"
                                        size: 11
                                        tint: "#F8FAFC"
                                        anchors.verticalCenter: parent.verticalCenter
                                    }

                                    Text {
                                        readonly property string prefLbl: String(root.activeItem.preferred_lang_label || "")
                                        text: prefLbl.length > 0 ? ("Watch (" + prefLbl + ")") : "Watch"
                                        color: root.textPrimary
                                        font.pixelSize: 10
                                        font.bold: true
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                }

                                MouseArea {
                                    id: compactWatchMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable && root.hasActiveItem) {
                                            AnimeService.watchAnime(Number(root.activeItem.mal_id))
                                        }
                                    }
                                }
                                GlassTooltip {
                                    text: Boolean(root.activeItem.has_stream_site)
                                          ? "Open stream page on your configured site"
                                          : "Open MyAnimeList page"
                                    hovered: compactWatchMouse.containsMouse && !compactWatchMouse.pressed
                                }
                            }

                            GlassSurface {
                                width: 52
                                height: 26
                                radius: 13
                                variant: "button"
                                hovered: compactPlusEpMouse.containsMouse
                                pressed: compactPlusEpMouse.pressed

                                Row {
                                    anchors.centerIn: parent
                                    spacing: 3

                                    SvgIcon {
                                        name: "plus"
                                        size: 10
                                        tint: "#FFFFFF"
                                        anchors.verticalCenter: parent.verticalCenter
                                    }

                                    Text {
                                        text: "1"
                                        color: root.textPrimary
                                        font.pixelSize: 10
                                        font.bold: true
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                }

                                MouseArea {
                                    id: compactPlusEpMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable && root.hasActiveItem) {
                                            AnimeService.incrementEpisode(Number(root.activeItem.mal_id))
                                        }
                                    }
                                }
                                GlassTooltip {
                                    text: "Increment watched episode count"
                                    hovered: compactPlusEpMouse.containsMouse && !compactPlusEpMouse.pressed
                                }
                            }
                        }
                    }
                }
            }
        }

        // =====================================================================
        // W2: Rightward/Leftward Mitosis Panel (340 x 280)
        // Exact pixel-locked layout: fixed 24px day bar + scrollable synopsis & list
        // =====================================================================
        Item {
            id: w2PanelClip
            x: glassPanel.effectiveRect2.x
            y: glassPanel.effectiveRect2.y
            width: glassPanel.effectiveRect2.width
            height: glassPanel.effectiveRect2.height
            clip: glassPanel.effectiveChild2Progress < 0.995
            opacity: glassPanel.child2ContentOpacity
            visible: !root.isCompact && glassPanel.effectiveChild2Progress > 0.01

            Item {
                id: w2Panel
                x: root.alignRight ? 0 : (parent.width - 340)
                y: 0
                width: 340
                height: 280

                HoverHandler {
                    id: w2Hover
                    onHoveredChanged: root.updateHoverMitosis()
                }

            // W2 Header (x=14, y=12, w=312, h=24)
            Item {
                x: 14
                y: 12
                width: 312
                height: 24

                SvgIcon {
                    x: 0
                    anchors.verticalCenter: parent.verticalCenter
                    name: "star"
                    size: 13
                    tint: root.accentColor
                }

                Text {
                    x: 19
                    width: root.hasActiveItem ? 212 : 264
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.hasActiveItem
                          ? String(root.activeItem.studio || "Series Details")
                          : "Seasonal Schedule"
                    color: root.textPrimary
                    font.pixelSize: 12
                    font.bold: true
                    elide: Text.ElideRight
                }

                Text {
                    visible: root.hasActiveItem
                    anchors.right: w2CloseBtn.left
                    anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    text: "MAL " + String(root.activeItem.score_text || "--")
                    color: root.accentColor
                    font.pixelSize: 10
                    font.bold: true
                }

                GlassSurface {
                    id: w2CloseBtn
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 22
                    height: 22
                    radius: 11
                    variant: "button"
                    hovered: animeW2CloseMouse.containsMouse
                    pressed: animeW2CloseMouse.pressed

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "close"
                        size: 11
                        tint: "#E2E8F0"
                    }

                    MouseArea {
                        id: animeW2CloseMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root._pinnedW2 = false
                            root.setMitosisOpen(false)
                        }
                    }
                    GlassTooltip {
                        text: "Close seasonal schedule drawer"
                        hovered: animeW2CloseMouse.containsMouse && !animeW2CloseMouse.pressed
                        preferBelow: true
                    }
                }
            }

            // Scrollable Synopsis Box (x=14, y=42, w=312, h=66) - carved recessed well
            GlassSurface {
                x: 14
                y: 42
                width: 312
                height: 66
                radius: 12
                variant: "input"
                recessed: true

                Flickable {
                    id: synopsisFlick
                    anchors.fill: parent
                    anchors.margins: 8
                    contentWidth: width
                    contentHeight: synopsisText.implicitHeight
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true

                    ScrollBar.vertical: ScrollBar {
                        policy: ScrollBar.AsNeeded
                        width: 4
                    }

                    Text {
                        id: synopsisText
                        width: synopsisFlick.width - 6
                        text: root.hasActiveItem
                              ? String(root.activeItem.synopsis || "No synopsis available.")
                              : "Select an anime from your schedule to inspect its synopsis, studio, and stream options."
                        color: root.textSecondary
                        font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }
                }
            }

            // Fixed-Height Seasonal Day Picker Tabs (x=14, y=114, w=312, h=24)
            // 9 buttons x 32px + 8 gaps x 3px = 312px exact (NEVER stretches vertically!)
            Row {
                x: 14
                y: 114
                width: 312
                height: 24
                spacing: 3

                Repeater {
                    model: [
                        { key: "today", label: "TDY" },
                        { key: "monday", label: "MON" },
                        { key: "tuesday", label: "TUE" },
                        { key: "wednesday", label: "WED" },
                        { key: "thursday", label: "THU" },
                        { key: "friday", label: "FRI" },
                        { key: "saturday", label: "SAT" },
                        { key: "sunday", label: "SUN" },
                        { key: "all", label: "ALL" }
                    ]

                    GlassSurface {
                        width: 32
                        height: 24
                        radius: 8
                        readonly property bool activeDay: root.selectedDay === modelData.key
                        variant: "pill"
                        active: activeDay
                        hovered: dayTabMouse.containsMouse
                        pressed: dayTabMouse.pressed

                        Text {
                            anchors.centerIn: parent
                            text: modelData.label
                            color: activeDay ? root.textPrimary : root.textSecondary
                            font.pixelSize: 8
                            font.bold: true
                        }

                        MouseArea {
                            id: dayTabMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    AnimeService.selectDay(modelData.key)
                                }
                            }
                        }
                    }
                }
            }

            // Scrollable Seasonal Day Filtered List (x=10, y=142, w=320, h=128)
            ListView {
                id: dayListView
                x: 10
                y: 142
                width: 320
                height: 128
                topMargin: 4
                bottomMargin: 4
                spacing: 6
                clip: true
                interactive: true
                boundsBehavior: Flickable.StopAtBounds
                model: root.dayItems

                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                    width: 4
                }

                delegate: GlassSurface {
                    x: 4
                    width: dayListView.width - 12
                    height: 34
                    radius: 10
                    readonly property bool isSel: Number(modelData.mal_id) === Number(root.activeItem.mal_id)
                    variant: "card"
                    active: isSel
                    hovered: dayRowMouse.containsMouse
                    pressed: dayRowMouse.pressed

                    Text {
                        x: 8
                        width: 40
                        anchors.verticalCenter: parent.verticalCenter
                        text: String(modelData.airing_time_local || "--:--")
                        color: root.accentColor
                        font.pixelSize: 10
                        font.bold: true
                    }

                    Text {
                        x: 52
                        width: parent.width - 104
                        anchors.verticalCenter: parent.verticalCenter
                        text: String(modelData.title || "")
                        color: root.textPrimary
                        font.pixelSize: 10
                        font.bold: isSel
                        elide: Text.ElideRight
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Ep " + String(modelData.num_episodes_watched || 0)
                        color: root.textSecondary
                        font.pixelSize: 9
                    }

                    MouseArea {
                        id: dayRowMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                AnimeService.selectAnime(Number(modelData.mal_id))
                            }
                        }
                    }
                }

                Text {
                    anchors.centerIn: parent
                    visible: dayListView.count === 0
                    text: root.selectedDay === "all"
                          ? "No anime in list"
                          : "No currently airing anime on this day"
                    color: root.textMuted
                    font.pixelSize: 10
                }
            }
            }
        }
    }
}
