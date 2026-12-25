// Widget 08: Mailbox & Desktop Notifications (W1 520x340, W1c 442x100, Right Mitosis W2 380x340)
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    implicitWidth: 916
    implicitHeight: 340
    width: 916
    height: 340

    readonly property bool svcAvailable: (typeof MailboxService !== "undefined" && MailboxService !== null)
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"

    readonly property bool isCompact: svcAvailable ? Boolean(MailboxService.isCompact) : false
    readonly property bool readerOpen: svcAvailable ? Boolean(MailboxService.readerOpen) : false
    readonly property bool replyOpen: svcAvailable ? Boolean(MailboxService.replyOpen) : false
    readonly property bool focusDnd: svcAvailable ? Boolean(MailboxService.focusDnd) : false
    readonly property bool setupRequired: svcAvailable ? Boolean(MailboxService.setupRequired) : true
    readonly property string activeTab: svcAvailable ? String(MailboxService.activeTab) : "all"
    readonly property string accountStatus: svcAvailable ? String(MailboxService.accountStatus) : "SETUP_REQUIRED"
    readonly property string statusMessage: svcAvailable ? String(MailboxService.statusMessage) : ""
    readonly property string googleStatus: svcAvailable ? String(MailboxService.googleStatus) : ""
    readonly property int totalUnread: svcAvailable ? Number(MailboxService.totalUnreadCount) : 0
    readonly property int unreadMail: svcAvailable ? Number(MailboxService.unreadMailCount) : 0
    readonly property int unreadAlerts: svcAvailable ? Number(MailboxService.unreadAlertCount) : 0
    readonly property var mailItems: svcAvailable ? MailboxService.mailItems : []
    readonly property var alertItems: svcAvailable ? MailboxService.alertItems : []
    readonly property var selectedMail: svcAvailable ? MailboxService.selectedMail : ({})
    readonly property var selectedMailImages: svcAvailable ? MailboxService.selectedMailImages : []
    readonly property bool selectedMailHasImages: svcAvailable ? Boolean(MailboxService.selectedMailHasImages) : false
    readonly property int selectedMailImageCount: svcAvailable ? Number(MailboxService.selectedMailImageCount) : 0
    readonly property bool selectedMailShowImages: svcAvailable ? Boolean(MailboxService.selectedMailShowImages) : false
    readonly property bool selectedMailSenderTrusted: svcAvailable ? Boolean(MailboxService.selectedMailSenderTrusted) : false
    readonly property var defaultPagerSlots: [
        { widget_id: "02_anime_planning", active: false, has_pulse: false, urgent: false },
        { widget_id: "03_osu_profile", active: false, has_pulse: false, urgent: false },
        { widget_id: "04_steam_releases", active: false, has_pulse: false, urgent: false },
        { widget_id: "08_mailbox_notifications", active: true, has_pulse: false, urgent: false }
    ]
    readonly property var pagerSlots: (svcAvailable && MailboxService.pagerSlots && MailboxService.pagerSlots.length > 0)
                                      ? MailboxService.pagerSlots
                                      : defaultPagerSlots

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_left"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1X: alignRight ? 396 : (alignCenterX ? Math.round(198 * (1.0 - glassPanel.mitosisProgress)) : 0)
    readonly property int w1cX: alignRight ? 474 : (alignCenterX ? 237 : 0)
    readonly property int w1cY: alignBottom ? 240 : (alignCenterY ? 120 : 0)
    readonly property int w2X: alignRight ? 0 : (w1X + 536)

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "08_mailbox_notifications"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.readerOpen) ? 1.0 : 0.0
        primaryRect: root.isCompact ? Qt.rect(root.w1cX, root.w1cY, 442, 100) : Qt.rect(root.w1X, 0, 520, 340)
        childRect2: (!root.isCompact && root.readerOpen) ? Qt.rect(root.w2X, 0, 380, 340) : Qt.rect(0, 0, 0, 0)

        // =====================================================================
        // W1: Expanded Wallpaper Mode (520 x 340, R = 25px)
        // =====================================================================
        Item {
            id: w1Panel
            x: root.w1X
            y: 0
            width: 520
            height: 340
            visible: !root.isCompact

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                // Z1: Pager pill + Category tabs + Google Sign-In + DND & Refresh controls (488 x 40)
                RowLayout {
                    id: headerBar
                    Layout.fillWidth: true
                    Layout.preferredHeight: 38
                    spacing: 5

                    TopLeftSlotPager {
                        id: slotPager
                        slots: root.pagerSlots
                        accentColor: root.accentColor
                        onSlotSelected: function(widgetId) {
                            if (root.svcAvailable) {
                                MailboxService.selectSlot(widgetId)
                            }
                        }
                        onCycleRequested: function(delta) {
                            if (root.svcAvailable) {
                                MailboxService.cycleSlot(delta)
                            }
                        }
                    }

                    // Segmented Tabs: All | Mail | Alerts
                    GlassSurface {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 28
                        radius: 14
                        variant: "input"
                        recessed: true

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 3
                            spacing: 3

                            Repeater {
                                model: [
                                    { key: "all", label: "ALL", icon: "mail" },
                                    { key: "mail", label: "MAIL (" + root.unreadMail + ")", icon: "mail" },
                                    { key: "alerts", label: "ALERTS (" + root.unreadAlerts + ")", icon: "bell" }
                                ]

                                GlassSurface {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    radius: 11
                                    variant: "pill"
                                    active: root.activeTab === modelData.key
                                    hovered: tabMouse.containsMouse
                                    opacityMultiplier: (root.activeTab === modelData.key || tabMouse.containsMouse) ? 1.0 : 0.0

                                    Row {
                                        anchors.centerIn: parent
                                        spacing: 3

                                        SvgIcon {
                                            name: modelData.icon
                                            size: 11
                                            tint: (root.activeTab === modelData.key) ? "#FFFFFF" : "#CBD5E1"
                                            anchors.verticalCenter: parent.verticalCenter
                                        }

                                        Text {
                                            text: modelData.label
                                            color: (root.activeTab === modelData.key) ? root.textPrimary : root.textSecondary
                                            font.pixelSize: 9
                                            font.bold: true
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: tabMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                MailboxService.selectTab(modelData.key)
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: modelData.key === "all"
                                              ? "Show both inbox mail and desktop notifications"
                                              : (modelData.key === "mail"
                                                 ? "Show primary inbox emails only"
                                                 : "Show desktop notifications only")
                                        hovered: tabMouse.containsMouse && !tabMouse.pressed
                                        preferBelow: true
                                    }
                                }
                            }
                        }
                    }

                    // Gmail status / Sign in with Google header pill
                    GlassSurface {
                        readonly property bool isBrowserBridge: root.googleStatus === "BROWSER_BRIDGE" || root.accountStatus === "BROWSER_BRIDGE"
                        Layout.preferredWidth: googleHeaderRow.implicitWidth + 14
                        Layout.preferredHeight: 28
                        radius: 14
                        variant: "pill"
                        active: root.googleStatus === "READY" || isBrowserBridge
                        hovered: gmailHeaderMouse.containsMouse
                        pressed: gmailHeaderMouse.pressed

                        Row {
                            id: googleHeaderRow
                            anchors.centerIn: parent
                            spacing: 4

                            SvgIcon {
                                name: "mail"
                                size: 11
                                tint: "#F8FAFC"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: parent.parent.isBrowserBridge ? "Gmail" : "Sign in with Google (Gmail)"
                                color: root.textPrimary
                                font.pixelSize: 9
                                font.bold: true
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            SvgIcon {
                                name: "external_link"
                                size: 10
                                tint: root.accentColor
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        MouseArea {
                            id: gmailHeaderMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    if (parent.isBrowserBridge) {
                                        MailboxService.openMailUrl("https://mail.google.com/mail/u/0/#inbox")
                                    } else {
                                        MailboxService.signInWithGoogle()
                                    }
                                }
                            }
                        }
                        GlassTooltip {
                            text: parent.isBrowserBridge ? "Open Gmail Primary Inbox in browser" : "Connect Google account for Gmail sync"
                            hovered: gmailHeaderMouse.containsMouse && !gmailHeaderMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Pomodoro-synced Focus DND toggle
                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 14
                        variant: "button"
                        active: root.focusDnd
                        tintColor: root.focusDnd ? "#EF4444" : Qt.rgba(0, 0, 0, 0)
                        hovered: mailDndMouse.containsMouse
                        pressed: mailDndMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.focusDnd ? "bell_off" : "bell"
                            size: 14
                            tint: root.focusDnd ? "#FCA5A5" : "#E2E8F0"
                        }

                        MouseArea {
                            id: mailDndMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.toggleDnd()
                                }
                            }
                        }
                        GlassTooltip {
                            text: root.focusDnd ? "Alerts muted (click to unmute)" : "Mute desktop alert popups"
                            hovered: mailDndMouse.containsMouse && !mailDndMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Manual IMAP refresh
                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 14
                        variant: "button"
                        hovered: mailRefreshMouse.containsMouse
                        pressed: mailRefreshMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 14
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: mailRefreshMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh inbox & notifications"
                            hovered: mailRefreshMouse.containsMouse && !mailRefreshMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                // Z2: Priority Mailbox Stream (or SETUP_REQUIRED state)
                Item {
                    id: mailZone
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: root.activeTab === "all" || root.activeTab === "mail"

                    // Empty / SETUP_REQUIRED state
                    GlassSurface {
                        anchors.fill: parent
                        radius: 14
                        visible: root.mailItems.length === 0
                        variant: "card"

                        Column {
                            anchors.centerIn: parent
                            spacing: 8
                            width: parent.width - 40

                            SvgIcon {
                                anchors.horizontalCenter: parent.horizontalCenter
                                name: root.setupRequired ? "lock_vault" : "mail"
                                size: 24
                                tint: root.setupRequired ? root.accentColor : "#94A3B8"
                            }

                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: root.setupRequired ? "SETUP_REQUIRED" : "Inbox Clear"
                                color: root.textPrimary
                                font.pixelSize: 13
                                font.bold: true
                            }

                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: parent.width
                                horizontalAlignment: Text.AlignHCenter
                                wrapMode: Text.Wrap
                                text: root.statusMessage.length > 0
                                      ? root.statusMessage
                                      : (root.setupRequired
                                         ? "Reload the browser companion extension while signed into Gmail, or store IMAP credentials in KWallet."
                                         : "No unread messages right now.")
                                color: root.textSecondary
                                font.pixelSize: 11
                            }

                            GlassSurface {
                                anchors.horizontalCenter: parent.horizontalCenter
                                visible: root.setupRequired
                                width: googleSetupRow.implicitWidth + 24
                                height: 30
                                radius: 15
                                variant: "pill"
                                active: true
                                tintColor: root.accentColor
                                hovered: googleSetupMa.containsMouse
                                pressed: googleSetupMa.pressed

                                Row {
                                    id: googleSetupRow
                                    anchors.centerIn: parent
                                    spacing: 6

                                    SvgIcon {
                                        name: "mail"
                                        size: 13
                                        tint: "#F8FAFC"
                                        anchors.verticalCenter: parent.verticalCenter
                                    }

                                    Text {
                                        text: "Sign in with Google (Gmail)"
                                        color: root.textPrimary
                                        font.pixelSize: 11
                                        font.bold: true
                                        anchors.verticalCenter: parent.verticalCenter
                                    }

                                    SvgIcon {
                                        name: "external_link"
                                        size: 12
                                        tint: "#F8FAFC"
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                }

                                MouseArea {
                                    id: googleSetupMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable) {
                                            MailboxService.signInWithGoogle()
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Mail rows
                    ListView {
                        id: mailList
                        anchors.fill: parent
                        anchors.leftMargin: -4
                        anchors.rightMargin: -4
                        topMargin: 3
                        bottomMargin: 3
                        visible: root.mailItems.length > 0
                        clip: true
                        spacing: 7
                        model: root.mailItems

                        delegate: GlassSurface {
                            x: 4
                            width: mailList.width - 8
                            height: 48
                            radius: 12
                            variant: "card"
                            active: root.readerOpen && root.selectedMail.uid === modelData.uid
                            hovered: mailRowMa.containsMouse
                            pressed: mailRowMa.pressed
                            tintColor: modelData.urgent ? "#EF4444" : Qt.rgba(0, 0, 0, 0)

                            MouseArea {
                                id: mailRowMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable) {
                                        MailboxService.openMail(modelData.uid, modelData.account_id)
                                    }
                                }
                            }

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 10
                                spacing: 10

                                Rectangle {
                                    width: 8
                                    height: 8
                                    radius: 4
                                    color: modelData.urgent
                                           ? "#EF4444"
                                           : (modelData.unread ? root.accentColor : Qt.rgba(1.0, 1.0, 1.0, 0.20))
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.sender || ""
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.bold: Boolean(modelData.unread)
                                            elide: Text.ElideRight
                                        }

                                        Text {
                                            text: modelData.relative_time || ""
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.subject || ""
                                        color: root.textSecondary
                                        font.pixelSize: 11
                                        elide: Text.ElideRight
                                    }
                                }

                                // Mark Read SVG button
                                GlassSurface {
                                    width: 24
                                    height: 24
                                    radius: 12
                                    variant: "button"
                                    hovered: rowMarkReadMouse.containsMouse
                                    pressed: rowMarkReadMouse.pressed

                                    SvgIcon {
                                        anchors.centerIn: parent
                                        name: "check"
                                        size: 13
                                        tint: "#E2E8F0"
                                    }

                                    MouseArea {
                                        id: rowMarkReadMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: function(mouse) {
                                            mouse.accepted = true
                                            if (root.svcAvailable) {
                                                MailboxService.markMailRead(modelData.uid, modelData.account_id)
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Mark email as read"
                                        hovered: rowMarkReadMouse.containsMouse && !rowMarkReadMouse.pressed
                                    }
                                }

                                // Archive SVG button
                                GlassSurface {
                                    width: 24
                                    height: 24
                                    radius: 12
                                    variant: "button"
                                    hovered: rowArchiveMouse.containsMouse
                                    pressed: rowArchiveMouse.pressed
                                    tintColor: rowArchiveMouse.containsMouse ? "#EF4444" : Qt.rgba(0, 0, 0, 0)

                                    SvgIcon {
                                        anchors.centerIn: parent
                                        name: "trash"
                                        size: 13
                                        tint: "#FCA5A5"
                                    }

                                    MouseArea {
                                        id: rowArchiveMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: function(mouse) {
                                            mouse.accepted = true
                                            if (root.svcAvailable) {
                                                MailboxService.archiveMail(modelData.uid, modelData.account_id)
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Archive email"
                                        hovered: rowArchiveMouse.containsMouse && !rowArchiveMouse.pressed
                                    }
                                }
                            }
                        }
                    }
                }

                // Z3: Live Desktop Notification Cards (full-width style-aware GlassSurface rows, single-line elided)
                Item {
                    id: alertZone
                    Layout.fillWidth: true
                    Layout.preferredHeight: (root.activeTab === "alerts") ? 260 : 90
                    Layout.fillHeight: (root.activeTab === "alerts")
                    visible: root.activeTab === "all" || root.activeTab === "alerts"

                    GlassSurface {
                        anchors.fill: parent
                        radius: 12
                        visible: root.alertItems.length === 0
                        variant: "card"

                        Row {
                            anchors.centerIn: parent
                            spacing: 8

                            SvgIcon {
                                name: root.focusDnd ? "bell_off" : "bell"
                                size: 14
                                tint: "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: root.focusDnd
                                      ? "Focus DND active - non-critical alerts archived silently"
                                      : "No recent desktop notifications"
                                color: root.textSecondary
                                font.pixelSize: 11
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }

                    ListView {
                        id: alertGrid
                        anchors.fill: parent
                        anchors.leftMargin: -4
                        anchors.rightMargin: -4
                        topMargin: 3
                        bottomMargin: 3
                        visible: root.alertItems.length > 0
                        clip: true
                        spacing: 6
                        model: root.alertItems

                        delegate: GlassSurface {
                            x: 4
                            width: alertGrid.width - 8
                            height: 40
                            radius: 11
                            variant: "card"
                            tintColor: modelData.is_critical ? "#EF4444" : Qt.rgba(0, 0, 0, 0)
                            hovered: alertRowHover.hovered

                            HoverHandler { id: alertRowHover }

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 8
                                spacing: 8

                                SvgIcon {
                                    name: "bell"
                                    size: 13
                                    tint: modelData.is_critical ? "#EF4444" : root.accentColor
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 40
                                    spacing: 0

                                    Text {
                                        Layout.fillWidth: true
                                        text: String((modelData.app_name || "App") + " - " + (modelData.summary || "")).replace(/[\r\n]+/g, " ")
                                        color: root.textPrimary
                                        font.pixelSize: 10
                                        font.bold: true
                                        maximumLineCount: 1
                                        elide: Text.ElideRight
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.body || modelData.relative_time || "").replace(/[\r\n]+/g, " ")
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        maximumLineCount: 1
                                        elide: Text.ElideRight
                                    }
                                }

                                GlassSurface {
                                    width: 20
                                    height: 20
                                    radius: 10
                                    variant: "button"
                                    hovered: dismissAlertMouse.containsMouse
                                    pressed: dismissAlertMouse.pressed

                                    SvgIcon {
                                        anchors.centerIn: parent
                                        name: "close"
                                        size: 10
                                        tint: "#CBD5E1"
                                    }

                                    MouseArea {
                                        id: dismissAlertMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                MailboxService.dismissNotification(modelData.id)
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: "Dismiss notification"
                                        hovered: dismissAlertMouse.containsMouse && !dismissAlertMouse.pressed
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // =====================================================================
        // W1c: Compact Over-Window Mini Mode (442 x 100, R = 15px, Pad = 16px)
        // =====================================================================
        Item {
            id: w1cPanel
            x: root.w1cX
            y: root.w1cY
            width: 442
            height: 100
            visible: root.isCompact

            RowLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 12

                // 68x68 blue unread badge
                GlassSurface {
                    Layout.preferredWidth: 68
                    Layout.preferredHeight: 68
                    radius: 14
                    variant: "card"
                    active: true
                    tintColor: "#2563EB"

                    Column {
                        anchors.centerIn: parent
                        spacing: 2

                        SvgIcon {
                            anchors.horizontalCenter: parent.horizontalCenter
                            name: "mail"
                            size: 20
                            tint: "#FFFFFF"
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: String(root.totalUnread)
                            color: root.textPrimary
                            font.pixelSize: 16
                            font.bold: true
                        }
                    }
                }

                // Latest mail or alert preview
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3

                    Text {
                        Layout.fillWidth: true
                        text: {
                            if (root.mailItems.length > 0) {
                                return root.mailItems[0].sender || "Inbox"
                            }
                            if (root.alertItems.length > 0) {
                                return root.alertItems[0].app_name || "Alert"
                            }
                            return root.setupRequired ? "SETUP_REQUIRED" : "Mailbox Clear"
                        }
                        color: root.textPrimary
                        font.pixelSize: 13
                        font.bold: true
                        elide: Text.ElideRight
                    }

                    Text {
                        Layout.fillWidth: true
                        text: {
                            if (root.mailItems.length > 0) {
                                return root.mailItems[0].subject || ""
                            }
                            if (root.alertItems.length > 0) {
                                return root.alertItems[0].summary || ""
                            }
                            return root.setupRequired ? "Connect Gmail via extension" : "No unread messages"
                        }
                        color: root.textSecondary
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }

                // Quick Reply & Dismiss buttons
                Row {
                    spacing: 6

                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        variant: "button"
                        hovered: compactReplyMouse.containsMouse
                        pressed: compactReplyMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "reply"
                            size: 14
                            tint: "#FFFFFF"
                        }

                        MouseArea {
                            id: compactReplyMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.setCompact(false)
                                    if (root.mailItems.length > 0) {
                                        MailboxService.openMail(root.mailItems[0].uid, root.mailItems[0].account_id)
                                        MailboxService.setReplyOpen(true)
                                    }
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Expand & quick-reply to latest mail"
                            hovered: compactReplyMouse.containsMouse && !compactReplyMouse.pressed
                        }
                    }

                    GlassSurface {
                        width: 30
                        height: 30
                        radius: 15
                        variant: "button"
                        hovered: compactDismissMouse.containsMouse
                        pressed: compactDismissMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 14
                            tint: "#CBD5E1"
                        }

                        MouseArea {
                            id: compactDismissMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    if (root.alertItems.length > 0) {
                                        MailboxService.dismissNotification(root.alertItems[0].id)
                                    } else if (root.mailItems.length > 0) {
                                        MailboxService.markMailRead(root.mailItems[0].uid, root.mailItems[0].account_id)
                                    }
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Dismiss latest alert or mark mail read"
                            hovered: compactDismissMouse.containsMouse && !compactDismissMouse.pressed
                        }
                    }
                }
            }
        }

        // =====================================================================
        // W2: Dynamic Left/Right Mitosis Email Body Reader (380 x 340)
        // =====================================================================
        Item {
            id: w2ReaderClip
            x: glassPanel.effectiveRect2.x
            y: glassPanel.effectiveRect2.y
            width: glassPanel.effectiveRect2.width
            height: glassPanel.effectiveRect2.height
            clip: glassPanel.effectiveChild2Progress < 0.995
            opacity: glassPanel.child2ContentOpacity
            visible: !root.isCompact && glassPanel.effectiveChild2Progress > 0.01

            Item {
                id: w2Reader
                x: root.alignRight ? 0 : (parent.width - 380)
                y: 0
                width: 380
                height: 340

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                // Reader header + quick actions
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2

                        Text {
                            Layout.fillWidth: true
                            text: root.selectedMail.subject || "(No Subject)"
                            color: root.textPrimary
                            font.pixelSize: 13
                            font.bold: true
                            elide: Text.ElideRight
                        }

                        Text {
                            Layout.fillWidth: true
                            text: (root.selectedMail.sender || "") +
                                  (root.selectedMail.sender_email ? (" <" + root.selectedMail.sender_email + ">") : "")
                            color: root.textMuted
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                    }

                    // Show / Hide Inline Images (always visible in reader toolbar)
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        variant: "button"
                        active: root.selectedMailHasImages && root.selectedMailShowImages
                        hovered: readerShowImgMouse.containsMouse
                        pressed: readerShowImgMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "image"
                            size: 13
                            tint: root.selectedMailHasImages
                                  ? (root.selectedMailShowImages ? "#FFFFFF" : root.accentColor)
                                  : "#94A3B8"
                        }

                        MouseArea {
                            id: readerShowImgMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.toggleSelectedMailImages()
                                }
                            }
                        }
                        GlassTooltip {
                            text: root.selectedMailHasImages
                                  ? (root.selectedMailShowImages ? "Hide email images" : ("Show " + root.selectedMailImageCount + " email image(s)"))
                                  : "Open full email in browser to view images"
                            hovered: readerShowImgMouse.containsMouse && !readerShowImgMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Open in Browser (for Gmail Bridge or web-linked emails)
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        visible: Boolean(root.selectedMail.web_url && String(root.selectedMail.web_url).length > 0)
                        variant: "button"
                        active: true
                        hovered: readerOpenUrlMouse.containsMouse
                        pressed: readerOpenUrlMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "external_link"
                            size: 13
                            tint: "#FFFFFF"
                        }

                        MouseArea {
                            id: readerOpenUrlMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.openMailUrl(String(root.selectedMail.web_url || ""))
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Open email in browser"
                            hovered: readerOpenUrlMouse.containsMouse && !readerOpenUrlMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Mark Read
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        variant: "button"
                        hovered: readerMarkReadMouse.containsMouse
                        pressed: readerMarkReadMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "check"
                            size: 13
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: readerMarkReadMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable && root.selectedMail.uid) {
                                    MailboxService.markMailRead(root.selectedMail.uid, root.selectedMail.account_id || "")
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Mark email as read"
                            hovered: readerMarkReadMouse.containsMouse && !readerMarkReadMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Reply toggle
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        variant: "button"
                        active: root.replyOpen
                        hovered: readerReplyMouse.containsMouse
                        pressed: readerReplyMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "reply"
                            size: 13
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: readerReplyMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MailboxService.setReplyOpen(!root.replyOpen)
                                }
                            }
                        }
                        GlassTooltip {
                            text: root.replyOpen ? "Close quick reply" : "Reply to email"
                            hovered: readerReplyMouse.containsMouse && !readerReplyMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Archive
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        variant: "button"
                        hovered: readerArchiveMouse.containsMouse
                        pressed: readerArchiveMouse.pressed
                        tintColor: readerArchiveMouse.containsMouse ? "#EF4444" : Qt.rgba(0, 0, 0, 0)

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "trash"
                            size: 13
                            tint: "#FCA5A5"
                        }

                        MouseArea {
                            id: readerArchiveMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable && root.selectedMail.uid) {
                                    MailboxService.archiveMail(root.selectedMail.uid, root.selectedMail.account_id || "")
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Archive email"
                            hovered: readerArchiveMouse.containsMouse && !readerArchiveMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Close reader
                    GlassSurface {
                        width: 26
                        height: 26
                        radius: 13
                        variant: "button"
                        hovered: readerCloseMouse.containsMouse
                        pressed: readerCloseMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 13
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: readerCloseMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.setKeyboardInteractive(false)
                                }
                                if (root.svcAvailable) {
                                    MailboxService.closeReader()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Close email reader"
                            hovered: readerCloseMouse.containsMouse && !readerCloseMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                // Email body reading pane inside carved recessed GlassSurface well (crisp & readable!)
                GlassSurface {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    radius: 14
                    variant: "input"
                    recessed: true

                    Flickable {
                        id: mailBodyFlick
                        anchors.fill: parent
                        anchors.margins: 12
                        clip: true
                        contentWidth: width
                        contentHeight: mailBodyColumn.implicitHeight + 12
                        boundsBehavior: Flickable.StopAtBounds

                        ScrollBar.vertical: ScrollBar {
                            policy: mailBodyFlick.contentHeight > mailBodyFlick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
                        }

                        Column {
                            id: mailBodyColumn
                            width: Math.max(40, mailBodyFlick.width - 10)
                            spacing: 10

                            // Privacy gate banner when mail has images not yet authorized for this sender
                            GlassSurface {
                                width: parent.width
                                visible: root.selectedMailHasImages && !root.selectedMailShowImages
                                height: imgGateCol.implicitHeight + 16
                                radius: 11
                                variant: "card"
                                active: true

                                Column {
                                    id: imgGateCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.margins: 8
                                    spacing: 6

                                    Text {
                                        width: parent.width
                                        text: root.selectedMailImageCount + (root.selectedMailImageCount === 1 ? " image hidden for privacy" : " images hidden for privacy")
                                        color: root.textSecondary
                                        font.pixelSize: 10
                                        font.bold: true
                                        wrapMode: Text.WordWrap
                                    }

                                    Row {
                                        spacing: 6

                                        GlassSurface {
                                            height: 24
                                            width: showImgLbl.implicitWidth + 16
                                            radius: 12
                                            variant: "pill"
                                            active: true
                                            tintColor: root.accentColor
                                            hovered: showImgMa.containsMouse
                                            pressed: showImgMa.pressed

                                            Text {
                                                id: showImgLbl
                                                anchors.centerIn: parent
                                                text: "Display images"
                                                color: root.textPrimary
                                                font.pixelSize: 10
                                                font.bold: true
                                            }

                                            MouseArea {
                                                id: showImgMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    if (root.svcAvailable) {
                                                        MailboxService.showSelectedMailImages()
                                                    }
                                                }
                                            }
                                        }

                                        GlassSurface {
                                            visible: Boolean(root.selectedMail.sender_email && String(root.selectedMail.sender_email).indexOf("@") >= 0)
                                            height: 24
                                            width: trustSenderLbl.implicitWidth + 16
                                            radius: 12
                                            variant: "pill"
                                            hovered: trustMa.containsMouse
                                            pressed: trustMa.pressed

                                            Text {
                                                id: trustSenderLbl
                                                anchors.centerIn: parent
                                                text: "Always allow sender"
                                                color: root.textSecondary
                                                font.pixelSize: 10
                                                font.bold: true
                                            }

                                            MouseArea {
                                                id: trustMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    if (root.svcAvailable) {
                                                        MailboxService.toggleTrustSelectedSenderImages()
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Multi-line wrapped email text (preserves explicit newlines)
                            Text {
                                id: mailBodyText
                                width: parent.width
                                text: String(root.selectedMail.body || root.selectedMail.preview || "")
                                textFormat: Text.PlainText
                                color: "#F1F5F9"
                                font.pixelSize: 12
                                lineHeight: 1.4
                                wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            }

                            // Inline images (rendered ONLY when user clicked Display or sender is authorized)
                            Column {
                                width: parent.width
                                visible: root.selectedMailHasImages && root.selectedMailShowImages
                                spacing: 8

                                Row {
                                    width: parent.width
                                    spacing: 6

                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.selectedMailSenderTrusted ? "Images authorized for sender" : "Images shown for this email"
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        font.bold: true
                                    }

                                    GlassSurface {
                                        visible: Boolean(root.selectedMail.sender_email && String(root.selectedMail.sender_email).indexOf("@") >= 0)
                                        height: 20
                                        width: trustToggleLbl.implicitWidth + 12
                                        radius: 10
                                        variant: "pill"
                                        active: root.selectedMailSenderTrusted
                                        hovered: trustToggleMa.containsMouse
                                        pressed: trustToggleMa.pressed

                                        Text {
                                            id: trustToggleLbl
                                            anchors.centerIn: parent
                                            text: root.selectedMailSenderTrusted ? "Revoke auto-show" : "Always allow sender"
                                            color: root.textPrimary
                                            font.pixelSize: 9
                                            font.bold: true
                                        }

                                        MouseArea {
                                            id: trustToggleMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.svcAvailable) {
                                                    MailboxService.toggleTrustSelectedSenderImages()
                                                }
                                            }
                                        }
                                    }
                                }

                                Repeater {
                                    model: root.selectedMailShowImages ? root.selectedMailImages : []

                                    GlassSurface {
                                        width: mailBodyColumn.width
                                        height: mailImg.status === Image.Ready
                                                ? Math.max(48, Math.min(180, mailImg.paintedHeight + 8))
                                                : 56
                                        radius: 10
                                        variant: "card"

                                        Image {
                                            id: mailImg
                                            anchors.fill: parent
                                            anchors.margins: 4
                                            source: root.selectedMailShowImages ? String(modelData || "") : ""
                                            fillMode: Image.PreserveAspectFit
                                            asynchronous: true
                                            cache: true
                                        }

                                        Text {
                                            anchors.centerIn: parent
                                            visible: mailImg.status === Image.Loading
                                            text: "Loading image..."
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }

                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                var u = String(modelData || "")
                                                if (root.svcAvailable && (u.indexOf("https://") === 0 || u.indexOf("http://") === 0)) {
                                                    MailboxService.openMailUrl(u)
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // Inline Quick-Reply Composer
                GlassSurface {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 44
                    visible: root.replyOpen
                    radius: 12
                    variant: "input"
                    recessed: true
                    active: replyInput.activeFocus

                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 6
                        spacing: 6

                        TextField {
                            id: replyInput
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            placeholderText: "Quick reply..."
                            color: root.textPrimary
                            placeholderTextColor: "#94A3B8"
                            background: Item {}
                            onActiveFocusChanged: {
                                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.setKeyboardInteractive(activeFocus)
                                }
                            }
                            onAccepted: {
                                if (root.svcAvailable && text.length > 0) {
                                    MailboxService.sendReply(text)
                                    text = ""
                                }
                            }
                        }

                        GlassSurface {
                            width: 30
                            height: 30
                            radius: 15
                            variant: "button"
                            active: true
                            tintColor: root.accentColor
                            hovered: sendReplyMa.containsMouse
                            pressed: sendReplyMa.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "send"
                                size: 14
                                tint: "#F8FAFC"
                            }

                            MouseArea {
                                id: sendReplyMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.svcAvailable && replyInput.text.length > 0) {
                                        MailboxService.sendReply(replyInput.text)
                                        replyInput.text = ""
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
