// Widget 05: Market Graphs, Confluence Setup Radar & Native Trade Journal
// Surface: 1356x930 (top-right aligned union)
// Passive W1: 480x310 (R:25px) | Expanded 2xW x 3xH: 960x930 (R:25px)
// Compact W1c: 454x96 (R:15px, Pad:16px) | Left Mitosis W2: 380x420 (16px left of main card)
// Strictly pure ASCII - Vector SVG icons via SvgIcon + unified GlassSurface controls.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    implicitWidth: 1356
    implicitHeight: 930
    width: 1356
    height: 930

    readonly property bool svcAvailable: (typeof MarketService !== "undefined" && MarketService !== null)
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens && ThemeTokens.accentColor)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color bullColor: isLightMode ? "#047857" : "#16A34A"
    readonly property color bearColor: isLightMode ? "#B91C1C" : "#DC2626"
    readonly property color bullText: isLightMode ? "#047857" : "#4ADE80"
    readonly property color bullSoftText: isLightMode ? "#065F46" : "#86EFAC"
    readonly property color bearText: isLightMode ? "#B91C1C" : "#F87171"
    readonly property color bearSoftText: isLightMode ? "#991B1B" : "#FCA5A5"
    readonly property color warnText: isLightMode ? "#B45309" : "#FBBF24"
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"

    readonly property bool isCompact: svcAvailable ? Boolean(MarketService.isCompact) : false
    readonly property bool isExpanded: svcAvailable ? Boolean(MarketService.isExpanded) : false
    readonly property bool mitosisOpen: svcAvailable ? Boolean(MarketService.mitosisOpen) : false

    readonly property string activeSymbol: svcAvailable ? String(MarketService.activeSymbol) : "XAUUSD"
    readonly property string activeTimeframe: svcAvailable ? String(MarketService.activeTimeframe) : "1h"
    readonly property var availableTimeframes: svcAvailable ? MarketService.availableTimeframes : ["30m", "1h", "2h", "4h", "1d"]
    readonly property var symbols: svcAvailable ? MarketService.symbols : []
    readonly property string chartMode: svcAvailable ? String(MarketService.chartMode) : "Candles"
    readonly property var candles: svcAvailable ? MarketService.candles : []
    readonly property int visibleBarCount: svcAvailable ? Number(MarketService.visibleBarCount) : 48
    readonly property string bidText: svcAvailable ? String(MarketService.bidText) : "--"
    readonly property string askText: svcAvailable ? String(MarketService.askText) : "--"
    readonly property string spreadText: svcAvailable ? String(MarketService.spreadText) : "--"
    readonly property var positions: svcAvailable ? MarketService.positions : []
    readonly property var accountSummary: svcAvailable ? MarketService.accountSummary : ({})
    readonly property real totalUnrealizedPnl: svcAvailable ? Number(MarketService.totalUnrealizedPnl) : 0.0
    readonly property string totalUnrealizedPnlText: svcAvailable ? String(MarketService.totalUnrealizedPnlText) : "--"
    readonly property string equityText: svcAvailable ? String(MarketService.equityText) : "--"
    readonly property string marginLevelText: svcAvailable ? String(MarketService.marginLevelText) : "--"
    readonly property string dataSource: svcAvailable ? String(MarketService.dataSource) : "tradingview"
    readonly property string connectionMode: svcAvailable ? String(MarketService.connectionMode) : "CONNECTING"
    readonly property string statusMessage: svcAvailable ? String(MarketService.statusMessage) : "Connecting to TradingView..."
    readonly property bool hasCandles: Boolean(candles && candles.length > 0)
    readonly property string displaySymbol: (dataSource === "ctrader" && activeSymbol.indexOf(":") === -1)
                                            ? ("PEPPERSTONE:" + activeSymbol)
                                            : activeSymbol
    readonly property string quoteText: (bidText !== "--" && askText !== "--" && bidText !== askText)
                                        ? (bidText + " / " + askText)
                                        : bidText

    // Confluence Setup Radar & Native Trade Journal bindings
    readonly property bool showSrZones: svcAvailable ? Boolean(MarketService.showSrZones) : true
    readonly property var activeSetup: svcAvailable ? MarketService.activeSetup : ({})
    readonly property var journalStats: svcAvailable ? MarketService.journalStats : ({})
    readonly property var journalTrades: svcAvailable ? MarketService.journalTrades : []
    readonly property var journalSettings: svcAvailable ? MarketService.journalSettings : ({ start: 10000, risk: 1.0, currency: "EUR", one_r_amount: 100 })
    readonly property var journalDraft: svcAvailable ? MarketService.journalDraft : ({})
    readonly property string journalStatus: svcAvailable ? String(MarketService.journalStatus) : ""
    readonly property var setupOptions: svcAvailable ? MarketService.setupOptions : ["Support / resistance bounce", "Breakout", "Trend pullback", "Range reversal", "News / central bank", "Gut feeling", "Other"]
    readonly property var moodOptions: svcAvailable ? MarketService.moodOptions : ["Calm", "Excited", "Bored", "Anxious", "Revenge (after a loss)", "FOMO"]

    // Expanded cockpit tabs: "radar" | "journal" | "positions"
    property string expandedTab: "radar"
    // Journal sub-view: "log" | "new" | "import"
    property string journalSubTab: "log"
    // Draft form state
    property int formDir: 1
    property int formConf: 3
    property int formSetupIdx: 1
    property int formMoodIdx: 0
    property bool formFollowedRules: true
    property var closingTradeId: 0

    function setKeyboardFocus(active) {
        if (typeof WidgetHost !== "undefined" && WidgetHost) {
            WidgetHost.setKeyboardInteractive(Boolean(active))
        }
    }

    function toneColor(tone) {
        if (tone === "bull") return root.bullText
        if (tone === "bear") return root.bearText
        if (tone === "accent") return root.accentColor
        return root.textMuted
    }

    function applyDraftToForm() {
        var d = root.journalDraft
        if (!d || !d.pair) return
        formPairInput.text = String(d.pair || root.activeSymbol)
        root.formDir = Number(d.dir || 1) >= 0 ? 1 : -1
        formEntryInput.text = String(d.entry || "")
        formStopInput.text = String(d.stop || "")
        formTargetInput.text = String(d.target || "")
        formExitInput.text = ""
        formWhyInput.text = String(d.why || "")
        formLessonInput.text = ""
        root.formConf = Math.max(1, Math.min(5, Number(d.conf || 3)))
        root.formFollowedRules = d.plan !== undefined ? Boolean(d.plan) : true
        var setupStr = String(d.setup || "Breakout")
        for (var i = 0; i < root.setupOptions.length; i++) {
            if (String(root.setupOptions[i]) === setupStr) {
                root.formSetupIdx = i
                break
            }
        }
        root.formMoodIdx = 0
    }

    function openPlanTradeFromSetup() {
        if (root.svcAvailable) {
            MarketService.planTradeFromSetup()
            if (!root.isExpanded) {
                MarketService.setGraphExpanded(true)
            }
        }
        root.applyDraftToForm()
        root.expandedTab = "journal"
        root.journalSubTab = "new"
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_right"
    readonly property bool alignLeft: anchorZone === "top_left" || anchorZone === "left_center" || anchorZone === "bottom_left"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignRight: !alignLeft && !alignCenterX
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int mainW: isCompact ? 454 : (isExpanded ? 960 : 480)
    readonly property int mainH: isCompact ? 96 : (isExpanded ? 930 : 310)
    property real animW: mainW
    property real animH: mainH
    Behavior on animW {
        NumberAnimation { duration: 320; easing.type: Easing.OutCubic }
    }
    Behavior on animH {
        NumberAnimation { duration: 320; easing.type: Easing.OutCubic }
    }

    // Anchor-pinned origin so Market hugs its assigned screen edge and grows inward!
    readonly property int mainX: alignLeft
                                 ? 0
                                 : (alignRight
                                    ? (width - mainW)
                                    : (mitosisOpen ? Math.max(396, Math.round((width - mainW) * 0.5)) : Math.round((width - mainW) * 0.5)))
    readonly property int mainY: alignBottom
                                 ? (height - mainH)
                                 : (alignCenterY ? Math.round((height - mainH) * 0.5) : 0)
    readonly property real centerClosedX: Math.round((width - animW) * 0.5)
    readonly property real centerOpenX: Math.max(396, Math.round((width - animW) * 0.5))
    readonly property int animX: alignLeft
                                 ? 0
                                 : (alignRight
                                    ? Math.round(width - animW)
                                    : Math.round(centerClosedX + (centerOpenX - centerClosedX) * glassPanel.effectiveChild2Progress))
    readonly property int animY: alignBottom
                                 ? Math.round(height - animH)
                                 : (alignCenterY ? Math.round((height - animH) * 0.5) : 0)
    readonly property int animW2X: alignLeft ? Math.round(animX + animW + 16) : Math.round(animX - 16 - 380)
    readonly property int w2Y: alignBottom
                               ? (height - 420)
                               : (alignCenterY ? Math.round((height - 420) * 0.5) : 0)
    readonly property int w2X: alignLeft ? (mainX + mainW + 16) : (mainX - 16 - 380)

    onAnimWChanged: chartCanvas.requestPaint()
    onAnimHChanged: chartCanvas.requestPaint()
    onCandlesChanged: chartCanvas.requestPaint()
    onVisibleBarCountChanged: chartCanvas.requestPaint()
    onChartModeChanged: chartCanvas.requestPaint()
    onShowSrZonesChanged: chartCanvas.requestPaint()
    onActiveSetupChanged: chartCanvas.requestPaint()
    onIsExpandedChanged: chartCanvas.requestPaint()
    onIsCompactChanged: chartCanvas.requestPaint()
    onAccentColorChanged: chartCanvas.requestPaint()
    onIsLightModeChanged: {
        chartCanvas.requestPaint()
        equityCurveCanvas.requestPaint()
    }
    onJournalStatsChanged: equityCurveCanvas.requestPaint()
    onJournalDraftChanged: applyDraftToForm()

    component MarketInput: GlassSurface {
        id: mIn
        property alias text: mField.text
        property string placeholder: ""
        signal submitted(string val)

        height: 26
        radius: 8
        variant: "input"
        recessed: true
        active: mField.activeFocus

        TextInput {
            id: mField
            anchors.fill: parent
            anchors.leftMargin: 8
            anchors.rightMargin: 8
            verticalAlignment: TextInput.AlignVCenter
            color: root.textPrimary
            selectionColor: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.35)
            font.pixelSize: 11
            clip: true
            selectByMouse: true
            onActiveFocusChanged: root.setKeyboardFocus(activeFocus)
            onAccepted: {
                focus = false
                mIn.submitted(text)
            }
            Text {
                anchors.fill: parent
                verticalAlignment: Text.AlignVCenter
                text: mIn.placeholder
                color: root.textMuted
                font.pixelSize: 10
                visible: mField.text.length === 0 && !mField.activeFocus
                elide: Text.ElideRight
            }
        }
    }

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "05_market_portfolio"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.mitosisOpen) ? 1.0 : 0.0

        primaryRect: Qt.rect(root.animX, root.animY, Math.round(root.animW), Math.round(root.animH))
        childRect2: (!root.isCompact && root.mitosisOpen)
                    ? Qt.rect(root.animW2X, root.w2Y, 380, 420)
                    : Qt.rect(0, 0, 0, 0)

        // =====================================================================
        // W2: Dynamic Left/Right Mitosis Watchlist Radar & Account Summary (380x420)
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
                x: root.alignLeft ? (parent.width - 380) : 0
                y: root.alignBottom
                   ? (parent.height - 420)
                   : (root.alignCenterY ? Math.round((parent.height - 420) * 0.5) : 0)
                width: 380
                height: 420

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    SvgIcon {
                        name: "chart_tv"
                        size: 16
                        tint: root.accentColor
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.dataSource === "ctrader" ? "PEPPERSTONE ACCOUNT" : "WATCHLIST & PAPER DESK"
                        color: root.textPrimary
                        font.pixelSize: 12
                        font.bold: true
                        font.letterSpacing: 0.6
                        elide: Text.ElideRight
                    }

                    GlassSurface {
                        Layout.preferredWidth: 26
                        Layout.preferredHeight: 26
                        radius: 13
                        variant: "button"
                        hovered: w2CloseArea.containsMouse
                        pressed: w2CloseArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 13
                            tint: root.textPrimary
                        }

                        MouseArea {
                            id: w2CloseArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.setMitosisOpen(false)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Close watchlist drawer"
                            hovered: w2CloseArea.containsMouse && !w2CloseArea.pressed
                            preferBelow: true
                        }
                    }
                }

                // Account Summary Card (Pepperstone Live OR Paper Journal Account!)
                GlassSurface {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 104
                    radius: 14
                    variant: "card"

                    GridLayout {
                        anchors.fill: parent
                        anchors.margins: 11
                        columns: 2
                        rowSpacing: 6
                        columnSpacing: 12

                        Column {
                            Layout.fillWidth: true
                            Text {
                                text: root.dataSource === "ctrader" ? "EQUITY" : "PAPER BALANCE"
                                color: root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Text {
                                text: root.dataSource === "ctrader"
                                      ? root.equityText
                                      : (Number(root.journalStats.balance || 10000).toFixed(0) + " " + String(root.journalStats.currency || "EUR"))
                                color: root.textPrimary
                                font.pixelSize: 15
                                font.bold: true
                            }
                        }

                        Column {
                            Layout.fillWidth: true
                            Text {
                                text: root.dataSource === "ctrader" ? "MARGIN LEVEL" : "EXPECTANCY"
                                color: root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Text {
                                readonly property real expR: Number(root.journalStats.expectancy_r || 0)
                                text: root.dataSource === "ctrader"
                                      ? root.marginLevelText
                                      : (Number(root.journalStats.closed_count || 0) > 0
                                         ? ((expR >= 0 ? "+" : "") + expR.toFixed(2) + "R")
                                         : "--")
                                color: (root.dataSource === "ctrader" || expR >= 0) ? root.bullText : root.bearText
                                font.pixelSize: 15
                                font.bold: true
                            }
                        }

                        Column {
                            Layout.fillWidth: true
                            Text {
                                text: root.dataSource === "ctrader" ? "UNREALIZED PNL" : "REALIZED PNL"
                                color: root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Text {
                                readonly property real rPnl: Number(root.journalStats.realized_pnl || 0)
                                text: root.dataSource === "ctrader"
                                      ? root.totalUnrealizedPnlText
                                      : ((rPnl >= 0 ? "+" : "") + rPnl.toFixed(0) + " " + String(root.journalStats.currency || "EUR"))
                                color: (root.dataSource === "ctrader" ? root.totalUnrealizedPnl >= 0 : rPnl >= 0) ? root.bullText : root.bearText
                                font.pixelSize: 13
                                font.bold: true
                            }
                        }

                        Column {
                            Layout.fillWidth: true
                            Text {
                                text: root.dataSource === "ctrader" ? "FREE MARGIN" : "WIN RATE | 1R"
                                color: root.textMuted
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Text {
                                text: root.dataSource === "ctrader"
                                      ? (Number(root.accountSummary.free_margin || 0).toFixed(2) + " " + (root.accountSummary.currency || "EUR"))
                                      : (Number(root.journalStats.closed_count || 0) > 0
                                         ? (Number(root.journalStats.win_rate_pct || 0).toFixed(0) + "% | " + Number(root.journalStats.one_r_amount || 100).toFixed(0))
                                         : ("-- | 1R=" + Number(root.journalStats.one_r_amount || 100).toFixed(0)))
                                color: root.textPrimary
                                font.pixelSize: 12
                                font.bold: true
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "WATCHLIST RADAR"
                        color: root.textMuted
                        font.pixelSize: 10
                        font.bold: true
                        font.letterSpacing: 0.6
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: "BO / RET / SUP / RES / SQZ"
                        color: root.textMuted
                        font.pixelSize: 8
                    }
                }

                ListView {
                    id: watchlistView
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 6
                    model: root.symbols

                    delegate: GlassSurface {
                        required property var modelData
                        width: watchlistView.width
                        height: 36
                        radius: 10
                        readonly property bool isSelected: String(modelData.symbol) === root.activeSymbol
                        readonly property string rBadge: String(modelData.radar_badge || "")
                        readonly property string rTone: String(modelData.radar_tone || "neutral")
                        variant: "card"
                        active: isSelected
                        hovered: wlMouse.containsMouse

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 6

                            Text {
                                text: String(modelData.symbol || "")
                                color: root.textPrimary
                                font.pixelSize: 12
                                font.bold: true
                                Layout.preferredWidth: 72
                                elide: Text.ElideRight
                            }

                            GlassSurface {
                                visible: rBadge.length > 0
                                radius: 6
                                implicitWidth: rBadgeTxt.implicitWidth + 8
                                height: 17
                                variant: "pill"
                                tintColor: root.toneColor(rTone)
                                Text {
                                    id: rBadgeTxt
                                    anchors.centerIn: parent
                                    text: rBadge
                                    color: root.toneColor(rTone)
                                    font.pixelSize: 9
                                    font.bold: true
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                readonly property real bVal: Number(modelData.bid || 0)
                                readonly property real aVal: Number(modelData.ask || 0)
                                readonly property int decs: bVal >= 100 ? 2 : 4
                                text: bVal <= 0
                                      ? "--"
                                      : (aVal > 0 && Math.abs(aVal - bVal) > 1e-9
                                         ? (bVal.toFixed(decs) + " / " + aVal.toFixed(decs))
                                         : bVal.toFixed(decs))
                                color: root.textMuted
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }

                            Text {
                                readonly property real chg: Number(modelData.change_pct || 0)
                                text: (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%"
                                color: chg >= 0 ? root.bullText : root.bearText
                                font.pixelSize: 11
                                font.bold: true
                            }
                        }

                        MouseArea {
                            id: wlMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.selectSymbol(String(modelData.symbol))
                                }
                            }
                        }
                    }
                }
            }
            }
        }

        // =====================================================================
        // W1 / W1-EXP: Passive (480x310) & Expanded 2xW x 3xH (960x930)
        // =====================================================================
        Item {
            id: w1Panel
            x: root.animX
            y: root.animY
            width: Math.round(root.animW)
            height: Math.round(root.animH)
            clip: true
            visible: !root.isCompact

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                // Z1: Header Bar (Cluster Pager, Symbol Selector, Bid/Ask, Setup Radar Pill, Status, Actions)
                RowLayout {
                    id: z1Header
                    Layout.fillWidth: true
                    Layout.preferredHeight: 30
                    spacing: 6

                    TopLeftSlotPager {
                        slots: []
                        accentColor: root.accentColor
                    }

                    GlassSurface {
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                        radius: 12
                        variant: "button"
                        hovered: prevSymArea.containsMouse
                        pressed: prevSymArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "chevron_left"
                            size: 13
                            tint: root.textPrimary
                        }
                        MouseArea {
                            id: prevSymArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.cycleSymbol(-1)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Previous symbol"
                            hovered: prevSymArea.containsMouse && !prevSymArea.pressed
                            preferBelow: true
                        }
                    }

                    Text {
                        text: root.displaySymbol
                        color: root.textPrimary
                        font.pixelSize: 13
                        font.bold: true
                    }

                    GlassSurface {
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                        radius: 12
                        variant: "button"
                        hovered: nextSymArea.containsMouse
                        pressed: nextSymArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "chevron_right"
                            size: 13
                            tint: root.textPrimary
                        }
                        MouseArea {
                            id: nextSymArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.cycleSymbol(1)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Next symbol"
                            hovered: nextSymArea.containsMouse && !nextSymArea.pressed
                            preferBelow: true
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.quoteText
                        color: root.textMuted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }

                    // Live Confluence Setup Radar Pill
                    GlassSurface {
                        visible: Boolean(root.activeSetup && root.activeSetup.has_data)
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: setupPillTxt.implicitWidth + 14
                        radius: 12
                        variant: "pill"
                        readonly property string badgeStr: String(root.activeSetup.badge || "")
                        readonly property int scoreVal: Number(root.activeSetup.score || 0)
                        tintColor: root.toneColor(String(root.activeSetup.badge_tone || "neutral"))
                        active: scoreVal >= 3
                        hovered: setupPillMouse.containsMouse

                        Text {
                            id: setupPillTxt
                            anchors.centerIn: parent
                            text: (parent.badgeStr.length > 0 ? (parent.badgeStr + " ") : "RADAR ") + parent.scoreVal + "/5"
                            color: root.toneColor(String(root.activeSetup.badge_tone || "neutral"))
                            font.pixelSize: 10
                            font.bold: true
                        }

                        MouseArea {
                            id: setupPillMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.expandedTab = "radar"
                                if (root.svcAvailable && !root.isExpanded) {
                                    MarketService.setGraphExpanded(true)
                                }
                            }
                        }
                        GlassTooltip {
                            text: String(root.activeSetup.setup_label || "Setup Radar") + " - click for full checklist"
                            hovered: setupPillMouse.containsMouse && !setupPillMouse.pressed
                            preferBelow: true
                        }
                    }

                    // Status / Total Unrealized PNL Pill
                    GlassSurface {
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: upnlLabel.implicitWidth + 14
                        radius: 12
                        variant: "pill"
                        readonly property bool isErr: root.connectionMode === "CONNECTION_ERROR" || root.connectionMode === "SETUP_REQUIRED"
                        readonly property bool isGood: root.dataSource === "ctrader"
                                                       ? (root.totalUnrealizedPnl >= 0 && !isErr)
                                                       : (!isErr && root.hasCandles)
                        tintColor: isErr ? root.bearColor : (isGood ? root.bullColor : Qt.rgba(0, 0, 0, 0))
                        active: isErr || isGood

                        Text {
                            id: upnlLabel
                            anchors.centerIn: parent
                            text: root.dataSource === "ctrader"
                                  ? root.totalUnrealizedPnlText
                                  : ((root.connectionMode === "TRADINGVIEW" || root.connectionMode === "YAHOO_FALLBACK")
                                     ? "LIVE"
                                     : root.connectionMode)
                            color: parent.isErr ? root.bearText : (parent.isGood ? root.bullText : root.textMuted)
                            font.pixelSize: 10
                            font.bold: true
                        }
                    }

                    // TradingView Launcher Button
                    GlassSurface {
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: root.isExpanded ? 114 : 26
                        radius: 12
                        variant: "button"
                        hovered: tvArea.containsMouse
                        pressed: tvArea.pressed

                        Row {
                            anchors.centerIn: parent
                            spacing: 4
                            SvgIcon {
                                name: "external_link"
                                size: 13
                                tint: root.accentColor
                            }
                            Text {
                                visible: root.isExpanded
                                text: "TradingView"
                                color: root.textPrimary
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }

                        MouseArea {
                            id: tvArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.launchTradingView()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Open full chart on TradingView"
                            hovered: tvArea.containsMouse && !tvArea.pressed
                            preferBelow: true
                        }
                    }

                    // Refresh Button
                    GlassSurface {
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                        radius: 12
                        variant: "button"
                        hovered: refArea.containsMouse
                        pressed: refArea.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "refresh"
                            size: 13
                            tint: root.textPrimary
                        }
                        MouseArea {
                            id: refArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.refresh()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Refresh live market quotes"
                            hovered: refArea.containsMouse && !refArea.pressed
                            preferBelow: true
                        }
                    }

                    // Expand / Collapse Button
                    GlassSurface {
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                        radius: 12
                        variant: "button"
                        active: root.isExpanded
                        hovered: expArea.containsMouse
                        pressed: expArea.pressed

                        GlassTooltip {
                            text: root.isExpanded ? "Collapse market view" : "Expand chart, Setup Radar & Trade Journal"
                            hovered: expArea.containsMouse && !expArea.pressed
                            preferBelow: true
                        }

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.isExpanded ? "close" : "expand"
                            size: 13
                            tint: root.textPrimary
                        }
                        MouseArea {
                            id: expArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.toggleGraphExpand()
                                }
                            }
                        }
                    }
                }

                // Z2: Mode Toggle (Candles | Heikin-Ashi) + S/R Zones Toggle + Timeframe Strip
                RowLayout {
                    id: z2Controls
                    Layout.fillWidth: true
                    Layout.preferredHeight: 26
                    spacing: 6

                    GlassSurface {
                        Layout.preferredHeight: 24
                        Layout.preferredWidth: 146
                        radius: 12
                        variant: "input"
                        recessed: true

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 2
                            spacing: 2

                            Repeater {
                                model: ["Candles", "Heikin-Ashi"]
                                delegate: GlassSurface {
                                    required property string modelData
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    radius: 10
                                    readonly property bool activeMode: root.chartMode === modelData
                                    variant: "pill"
                                    active: activeMode
                                    opacityMultiplier: (activeMode || chartModeMouse.containsMouse) ? 1.0 : 0.0

                                    Text {
                                        anchors.centerIn: parent
                                        text: modelData === "Candles" ? "Candles" : "Heikin-Ashi"
                                        color: activeMode ? root.textPrimary : root.textMuted
                                        font.pixelSize: 10
                                        font.bold: activeMode
                                    }

                                    MouseArea {
                                        id: chartModeMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (root.svcAvailable) {
                                                MarketService.setChartMode(modelData)
                                            }
                                        }
                                    }
                                    GlassTooltip {
                                        text: modelData === "Candles" ? "Standard OHLC candlesticks" : "Smoothed Heikin-Ashi trend candles"
                                        hovered: chartModeMouse.containsMouse && !chartModeMouse.pressed
                                        preferBelow: true
                                    }
                                }
                            }
                        }
                    }

                    // S/R Zones Overlay Toggle Pill
                    GlassSurface {
                        Layout.preferredHeight: 22
                        Layout.preferredWidth: srLbl.implicitWidth + 14
                        radius: 11
                        variant: "pill"
                        active: root.showSrZones
                        hovered: srToggleMouse.containsMouse

                        Text {
                            id: srLbl
                            anchors.centerIn: parent
                            text: "S/R"
                            color: root.showSrZones ? root.textPrimary : root.textMuted
                            font.pixelSize: 10
                            font.bold: root.showSrZones
                        }

                        MouseArea {
                            id: srToggleMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.svcAvailable) {
                                    MarketService.toggleSrZones()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Toggle Support/Resistance zone & setup level overlays"
                            hovered: srToggleMouse.containsMouse && !srToggleMouse.pressed
                            preferBelow: true
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Adaptive Timeframe Strip
                    Row {
                        spacing: 4
                        Repeater {
                            model: root.availableTimeframes
                            delegate: GlassSurface {
                                required property string modelData
                                width: 32
                                height: 22
                                radius: 11
                                readonly property bool activeTf: root.activeTimeframe === modelData
                                variant: "pill"
                                active: activeTf
                                hovered: tfMouse.containsMouse

                                Text {
                                    anchors.centerIn: parent
                                    text: modelData
                                    color: activeTf ? root.textPrimary : root.textMuted
                                    font.pixelSize: 10
                                    font.bold: activeTf
                                }

                                MouseArea {
                                    id: tfMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.svcAvailable) {
                                            MarketService.selectTimeframe(modelData)
                                        }
                                    }
                                }
                                GlassTooltip {
                                    text: "Chart timeframe: " + modelData
                                    hovered: tfMouse.containsMouse && !tfMouse.pressed
                                    preferBelow: true
                                }
                            }
                        }
                    }
                }

                // Z3: Candlestick / Heikin-Ashi + Clustered S/R Bands + SL/TP Reference Overlay
                GlassSurface {
                    id: z3ChartContainer
                    Layout.fillWidth: true
                    Layout.fillHeight: root.isExpanded ? false : true
                    Layout.preferredHeight: root.isExpanded ? 410 : 138
                    radius: 14
                    variant: "input"
                    recessed: true
                    clip: true

                    Canvas {
                        id: chartCanvas
                        anchors.fill: parent
                        anchors.margins: 8
                        visible: root.hasCandles
                        renderStrategy: Canvas.Cooperative

                        onWidthChanged: requestPaint()
                        onHeightChanged: requestPaint()
                        Component.onCompleted: requestPaint()

                        onPaint: {
                            var ctx = getContext("2d")
                            var w = width
                            var h = height
                            ctx.clearRect(0, 0, w, h)

                            var raw = root.candles
                            if (!raw || raw.length === 0 || w <= 10 || h <= 10) {
                                return
                            }

                            var count = Math.min(raw.length, Math.max(16, root.visibleBarCount))
                            var startIdx = raw.length - count
                            var bars = raw.slice(startIdx)

                            var minLow = Number(bars[0].low)
                            var maxHigh = Number(bars[0].high)
                            for (var i = 0; i < bars.length; i++) {
                                var lo = Number(bars[i].low)
                                var hi = Number(bars[i].high)
                                if (lo < minLow) minLow = lo
                                if (hi > maxHigh) maxHigh = hi
                            }
                            var span = Math.max(0.00001, maxHigh - minLow)
                            minLow -= span * 0.08
                            maxHigh += span * 0.08
                            span = maxHigh - minLow

                            function priceToY(p) {
                                return h - ((p - minLow) / span) * h
                            }

                            // Subtle horizontal gridlines
                            ctx.strokeStyle = root.isLightMode ? "rgba(15, 23, 42, 0.12)" : "rgba(255, 255, 255, 0.07)"
                            ctx.lineWidth = 1
                            for (var g = 1; g <= 3; g++) {
                                var gy = (h / 4.0) * g
                                ctx.beginPath()
                                ctx.moveTo(0, gy)
                                ctx.lineTo(w, gy)
                                ctx.stroke()
                            }

                            // Clustered Support & Resistance Zone Bands
                            if (root.showSrZones && root.activeSetup && root.activeSetup.sr_zones) {
                                var zones = root.activeSetup.sr_zones
                                for (var z = 0; z < zones.length; z++) {
                                    var zn = zones[z]
                                    var yTop = priceToY(Number(zn.high))
                                    var yBot = priceToY(Number(zn.low))
                                    if (yBot < 0 || yTop > h) continue
                                    var bandY = Math.max(0, yTop)
                                    var bandH = Math.max(3, Math.min(h, yBot) - bandY)
                                    var isRes = String(zn.kind) === "resistance"
                                    ctx.fillStyle = isRes ? (root.isLightMode ? "rgba(185, 28, 28, 0.14)" : "rgba(248, 113, 113, 0.14)") : (root.isLightMode ? "rgba(4, 120, 87, 0.14)" : "rgba(74, 222, 128, 0.14)")
                                    ctx.fillRect(0, bandY, w, bandH)
                                    ctx.strokeStyle = isRes ? (root.isLightMode ? "rgba(185, 28, 28, 0.48)" : "rgba(248, 113, 113, 0.42)") : (root.isLightMode ? "rgba(4, 120, 87, 0.48)" : "rgba(74, 222, 128, 0.42)")
                                    ctx.lineWidth = 1
                                    var yMid = priceToY(Number(zn.mid))
                                    ctx.beginPath()
                                    ctx.moveTo(0, yMid)
                                    ctx.lineTo(w, yMid)
                                    ctx.stroke()
                                }

                                // Setup SL / 2R Target Reference Lines when high-confluence setup active
                                if (Number(root.activeSetup.score || 0) >= 3 && Number(root.activeSetup.direction || 0) !== 0) {
                                    var sl = Number(root.activeSetup.stop_loss || 0)
                                    var tp = Number(root.activeSetup.target_2r || 0)
                                    ctx.setLineDash([4, 4])
                                    if (sl > minLow && sl < maxHigh) {
                                        var ySl = priceToY(sl)
                                        ctx.strokeStyle = root.isLightMode ? "rgba(185, 28, 28, 0.78)" : "rgba(248, 113, 113, 0.72)"
                                        ctx.lineWidth = 1.1
                                        ctx.beginPath()
                                        ctx.moveTo(0, ySl)
                                        ctx.lineTo(w, ySl)
                                        ctx.stroke()
                                    }
                                    if (tp > minLow && tp < maxHigh) {
                                        var yTp = priceToY(tp)
                                        ctx.strokeStyle = root.isLightMode ? "rgba(4, 120, 87, 0.78)" : "rgba(74, 222, 128, 0.72)"
                                        ctx.lineWidth = 1.1
                                        ctx.beginPath()
                                        ctx.moveTo(0, yTp)
                                        ctx.lineTo(w, yTp)
                                        ctx.stroke()
                                    }
                                    ctx.setLineDash([])
                                }
                            }

                            var slotW = w / bars.length
                            var bodyW = Math.max(2, Math.min(10, Math.floor(slotW * 0.72)))

                            for (var j = 0; j < bars.length; j++) {
                                var b = bars[j]
                                var o = Number(b.open)
                                var hi2 = Number(b.high)
                                var lo2 = Number(b.low)
                                var c = Number(b.close)
                                var bull = (c >= o)
                                var col = bull ? "#16A34A" : "#DC2626"

                                var cx = j * slotW + slotW * 0.5
                                var yHigh = priceToY(hi2)
                                var yLow = priceToY(lo2)
                                var yOpen = priceToY(o)
                                var yClose = priceToY(c)

                                // Wick
                                ctx.strokeStyle = col
                                ctx.lineWidth = 1.2
                                ctx.beginPath()
                                ctx.moveTo(cx, yHigh)
                                ctx.lineTo(cx, yLow)
                                ctx.stroke()

                                // Body
                                var topY = Math.min(yOpen, yClose)
                                var bodyH = Math.max(2.0, Math.abs(yClose - yOpen))
                                ctx.fillStyle = col
                                ctx.fillRect(cx - bodyW * 0.5, topY, bodyW, bodyH)
                            }

                            // EMA Overlay Line
                            ctx.strokeStyle = String(root.accentColor)
                            ctx.lineWidth = 1.6
                            ctx.beginPath()
                            var started = false
                            for (var k = 0; k < bars.length; k++) {
                                var emaVal = Number(bars[k].ema)
                                if (!isNaN(emaVal) && emaVal > 0) {
                                    var ex = k * slotW + slotW * 0.5
                                    var ey = priceToY(emaVal)
                                    if (!started) {
                                        ctx.moveTo(ex, ey)
                                        started = true
                                    } else {
                                        ctx.lineTo(ex, ey)
                                    }
                                }
                            }
                            if (started) {
                                ctx.stroke()
                            }
                        }
                    }

                    // Mode / Zoom / RSI badge overlay
                    GlassSurface {
                        visible: root.hasCandles
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.margins: 6
                        height: 18
                        width: modeBadgeText.implicitWidth + 12
                        radius: 9
                        variant: "chip"

                        Text {
                            id: modeBadgeText
                            anchors.centerIn: parent
                            text: root.connectionMode
                                  + " | " + root.visibleBarCount + "b"
                                  + ((root.activeSetup && root.activeSetup.has_data)
                                     ? (" | RSI " + Number(root.activeSetup.rsi || 50).toFixed(0))
                                     : "")
                            color: root.textSecondary
                            font.pixelSize: 9
                            font.bold: true
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                MarketService.toggleGraphExpand()
                            }
                        }
                        onWheel: function(wheel) {
                            if (root.svcAvailable) {
                                MarketService.zoomChart(wheel.angleDelta.y)
                            }
                            wheel.accepted = true
                        }
                    }

                    // Honest status / error panel when no live bars are available
                    Item {
                        id: chartStatusPanel
                        anchors.fill: parent
                        anchors.margins: 12
                        visible: !root.hasCandles

                        Column {
                            anchors.centerIn: parent
                            width: Math.min(parent.width, 320)
                            spacing: 6

                            Row {
                                anchors.horizontalCenter: parent.horizontalCenter
                                spacing: 6

                                SvgIcon {
                                    anchors.verticalCenter: parent.verticalCenter
                                    name: root.connectionMode === "SETUP_REQUIRED" ? "settings_gear" : "info_pulse"
                                    size: 16
                                    tint: root.connectionMode === "CONNECTING" ? root.accentColor : root.bearText
                                }

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: root.connectionMode === "SETUP_REQUIRED"
                                          ? "Connect Market API"
                                          : (root.connectionMode === "CONNECTING" ? "Connecting..." : "Connection Error")
                                    color: root.textPrimary
                                    font.pixelSize: 13
                                    font.bold: true
                                }
                            }

                            Text {
                                width: parent.width
                                horizontalAlignment: Text.AlignHCenter
                                wrapMode: Text.WordWrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                                text: root.statusMessage
                                color: root.textMuted
                                font.pixelSize: 10
                            }

                            GlassSurface {
                                visible: root.connectionMode !== "CONNECTING"
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: retryRow.implicitWidth + 18
                                height: 24
                                radius: 12
                                variant: "button"
                                active: true
                                hovered: retryArea.containsMouse
                                pressed: retryArea.pressed

                                Row {
                                    id: retryRow
                                    anchors.centerIn: parent
                                    spacing: 5
                                    SvgIcon {
                                        anchors.verticalCenter: parent.verticalCenter
                                        name: "refresh"
                                        size: 11
                                        tint: root.textPrimary
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "Retry"
                                        color: root.textPrimary
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                }

                                MouseArea {
                                    id: retryArea
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: function(mouse) {
                                        mouse.accepted = true
                                        if (root.svcAvailable) {
                                            MarketService.refresh()
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // Z4-PASSIVE: Compact Setup Radar & Positions Strip (W1: h=74)
                // =============================================================
                GlassSurface {
                    id: z4PassiveBar
                    visible: !root.isExpanded
                    Layout.fillWidth: true
                    Layout.preferredHeight: 74
                    radius: 12
                    variant: "card"
                    clip: true

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 9
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Text {
                                text: (root.activeSetup && root.activeSetup.has_data)
                                      ? String(root.activeSetup.setup_label || "Setup Radar")
                                      : "Confluence Setup Radar"
                                color: root.textPrimary
                                font.pixelSize: 11
                                font.bold: true
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }

                            Text {
                                visible: Boolean(root.activeSetup && root.activeSetup.has_data)
                                text: "Score " + Number(root.activeSetup.score || 0) + "/5"
                                color: root.toneColor(String(root.activeSetup.badge_tone || "neutral"))
                                font.pixelSize: 10
                                font.bold: true
                            }

                            GlassSurface {
                                Layout.preferredHeight: 20
                                Layout.preferredWidth: planQuickLbl.implicitWidth + 14
                                radius: 10
                                variant: "pill"
                                active: true
                                hovered: quickPlanMouse.containsMouse
                                Text {
                                    id: planQuickLbl
                                    anchors.centerIn: parent
                                    text: "Journal"
                                    color: root.textPrimary
                                    font.pixelSize: 9
                                    font.bold: true
                                }
                                MouseArea {
                                    id: quickPlanMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.openPlanTradeFromSetup()
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: (root.activeSetup && root.activeSetup.summary)
                                  ? String(root.activeSetup.summary)
                                  : "Click chart to open Setup Radar & Paper Trade Journal."
                            color: root.textMuted
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            Text {
                                text: "SL " + String(root.activeSetup.stop_text || "--")
                                color: root.bearText
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Text {
                                text: "2R " + String(root.activeSetup.target_2r_text || "--")
                                color: root.bullText
                                font.pixelSize: 9
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: "Journal: " + Number(root.journalStats.closed_count || 0) + " closed | " + Number(root.journalStats.open_count || 0) + " open"
                                color: root.textMuted
                                font.pixelSize: 9
                            }
                        }
                    }
                }

                // =============================================================
                // Z4-EXPANDED: 3-Tab Trading Cockpit (Setup Radar | Trade Journal | Positions)
                // =============================================================
                GlassSurface {
                    id: z4ExpandedCockpit
                    visible: root.isExpanded
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    radius: 14
                    variant: "card"
                    clip: true

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 8

                        // Cockpit Tab Bar
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Repeater {
                                model: [
                                    { id: "radar", label: "Setup Radar", icon: "sparkle" },
                                    { id: "journal", label: "Trade Journal (" + Number(root.journalStats.total_count || 0) + ")", icon: "document_code" },
                                    { id: "positions", label: "Broker Positions (" + root.positions.length + ")", icon: "chart_tv" }
                                ]
                                delegate: GlassSurface {
                                    required property var modelData
                                    readonly property bool isCur: root.expandedTab === modelData.id
                                    Layout.preferredHeight: 26
                                    Layout.preferredWidth: tabRowInner.implicitWidth + 18
                                    radius: 13
                                    variant: "pill"
                                    active: isCur
                                    hovered: cockpitTabMouse.containsMouse

                                    Row {
                                        id: tabRowInner
                                        anchors.centerIn: parent
                                        spacing: 5
                                        SvgIcon {
                                            name: modelData.icon
                                            size: 12
                                            tint: isCur ? root.accentColor : root.textSecondary
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                        Text {
                                            text: modelData.label
                                            color: isCur ? root.textPrimary : root.textSecondary
                                            font.pixelSize: 10
                                            font.bold: isCur
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }

                                    MouseArea {
                                        id: cockpitTabMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.expandedTab = modelData.id
                                    }
                                }
                            }

                            Item { Layout.fillWidth: true }

                            // 1-Click Plan Trade CTA
                            GlassSurface {
                                visible: root.expandedTab === "radar" && Boolean(root.activeSetup && root.activeSetup.has_data)
                                Layout.preferredHeight: 26
                                Layout.preferredWidth: planCtaRow.implicitWidth + 18
                                radius: 13
                                variant: "button"
                                active: true
                                tintColor: root.accentColor
                                hovered: planCtaMouse.containsMouse
                                pressed: planCtaMouse.pressed

                                Row {
                                    id: planCtaRow
                                    anchors.centerIn: parent
                                    spacing: 5
                                    SvgIcon {
                                        name: "plus"
                                        size: 12
                                        tint: root.textPrimary
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                    Text {
                                        text: "Plan Trade from Setup"
                                        color: root.textPrimary
                                        font.pixelSize: 10
                                        font.bold: true
                                        anchors.verticalCenter: parent.verticalCenter
                                    }
                                }

                                MouseArea {
                                    id: planCtaMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.openPlanTradeFromSetup()
                                }
                            }
                        }

                        // -----------------------------------------------------
                        // TAB A: CONFLUENCE SETUP RADAR
                        // -----------------------------------------------------
                        RowLayout {
                            visible: root.expandedTab === "radar"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 10

                            // Left: Setup Score, Checklist & S/R Zones
                            GlassSurface {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                radius: 12
                                variant: "input"
                                recessed: true

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            text: String(root.activeSetup.setup_label || "Waiting for data")
                                            color: root.textPrimary
                                            font.pixelSize: 13
                                            font.bold: true
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }

                                        GlassSurface {
                                            radius: 8
                                            implicitWidth: biasTxt.implicitWidth + 12
                                            height: 20
                                            variant: "pill"
                                            tintColor: root.toneColor(String(root.activeSetup.badge_tone || "neutral"))
                                            active: Number(root.activeSetup.direction || 0) !== 0
                                            Text {
                                                id: biasTxt
                                                anchors.centerIn: parent
                                                text: String(root.activeSetup.bias || "NEUTRAL")
                                                color: root.toneColor(String(root.activeSetup.badge_tone || "neutral"))
                                                font.pixelSize: 9
                                                font.bold: true
                                            }
                                        }
                                    }

                                    // 0-5 Confluence Bar
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Text {
                                            text: "CONFLUENCE"
                                            color: root.textMuted
                                            font.pixelSize: 9
                                            font.bold: true
                                        }
                                        Row {
                                            spacing: 4
                                            Repeater {
                                                model: 5
                                                delegate: Rectangle {
                                                    required property int index
                                                    readonly property bool lit: index < Number(root.activeSetup.score || 0)
                                                    width: 28
                                                    height: 7
                                                    radius: 3.5
                                                    color: lit
                                                           ? root.toneColor(String(root.activeSetup.badge_tone || "accent"))
                                                           : Qt.rgba(1, 1, 1, 0.12)
                                                }
                                            }
                                        }
                                        Text {
                                            text: Number(root.activeSetup.score || 0) + " / 5"
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                            font.bold: true
                                        }
                                        Item { Layout.fillWidth: true }
                                        Text {
                                            text: "RSI " + Number(root.activeSetup.rsi || 50).toFixed(1)
                                                  + (Boolean(root.activeSetup.squeeze_active) ? (" | SQZ " + Number(root.activeSetup.squeeze_bars || 0) + "b") : "")
                                            color: root.textSecondary
                                            font.pixelSize: 10
                                        }
                                    }

                                    // Plain-English Confluence Checklist (Why enter / Why wait)
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 5
                                        Repeater {
                                            model: (root.activeSetup && root.activeSetup.checklist) ? root.activeSetup.checklist : []
                                            delegate: RowLayout {
                                                required property var modelData
                                                Layout.fillWidth: true
                                                spacing: 7
                                                GlassSurface {
                                                    width: 18
                                                    height: 18
                                                    radius: 9
                                                    variant: "chip"
                                                    tintColor: Boolean(modelData.passed) ? root.bullText : Qt.rgba(0, 0, 0, 0)
                                                    SvgIcon {
                                                        anchors.centerIn: parent
                                                        name: Boolean(modelData.passed) ? "check" : "close"
                                                        size: 10
                                                        tint: Boolean(modelData.passed) ? root.bullText : root.textMuted
                                                    }
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: String(modelData.label || "")
                                                    color: Boolean(modelData.passed) ? root.textPrimary : root.textMuted
                                                    font.pixelSize: 11
                                                    elide: Text.ElideRight
                                                }
                                            }
                                        }
                                    }

                                    Item { Layout.fillHeight: true }

                                    Text {
                                        Layout.fillWidth: true
                                        text: String(root.activeSetup.summary || "")
                                        color: root.accentColor
                                        font.pixelSize: 10
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }

                            // Right: Reference Entry / Stop / Targets + Key S/R Zones
                            GlassSurface {
                                Layout.preferredWidth: 320
                                Layout.fillHeight: true
                                radius: 12
                                variant: "input"
                                recessed: true

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 8

                                    Text {
                                        text: "REFERENCE LEVELS (NON-ADVISORY)"
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        font.bold: true
                                        font.letterSpacing: 0.5
                                    }

                                    GridLayout {
                                        Layout.fillWidth: true
                                        columns: 2
                                        columnSpacing: 8
                                        rowSpacing: 6

                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 44
                                            radius: 9
                                            variant: "card"
                                            Column {
                                                anchors.centerIn: parent
                                                Text { text: "ENTRY REF"; color: root.textMuted; font.pixelSize: 8; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                                Text { text: String(root.activeSetup.entry_text || "--"); color: root.textPrimary; font.pixelSize: 13; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                            }
                                        }
                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 44
                                            radius: 9
                                            variant: "card"
                                            tintColor: root.bearText
                                            Column {
                                                anchors.centerIn: parent
                                                Text { text: "INVALIDATION (SL)"; color: root.bearSoftText; font.pixelSize: 8; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                                Text { text: String(root.activeSetup.stop_text || "--"); color: root.bearText; font.pixelSize: 13; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                            }
                                        }
                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 44
                                            radius: 9
                                            variant: "card"
                                            tintColor: root.bullText
                                            Column {
                                                anchors.centerIn: parent
                                                Text { text: "TARGET 1 (2R)"; color: root.bullSoftText; font.pixelSize: 8; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                                Text { text: String(root.activeSetup.target_2r_text || "--"); color: root.bullText; font.pixelSize: 13; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                            }
                                        }
                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 44
                                            radius: 9
                                            variant: "card"
                                            tintColor: root.bullText
                                            Column {
                                                anchors.centerIn: parent
                                                Text { text: "TARGET 2 (3R)"; color: root.bullSoftText; font.pixelSize: 8; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                                Text { text: String(root.activeSetup.target_3r_text || "--"); color: root.bullText; font.pixelSize: 13; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                            }
                                        }
                                    }

                                    Text {
                                        text: "DETECTED S/R ZONES"
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        font.bold: true
                                        font.letterSpacing: 0.5
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 4
                                        Repeater {
                                            model: (root.activeSetup && root.activeSetup.sr_zones) ? root.activeSetup.sr_zones : []
                                            delegate: GlassSurface {
                                                required property var modelData
                                                readonly property bool isRes: String(modelData.kind) === "resistance"
                                                Layout.fillWidth: true
                                                height: 24
                                                radius: 7
                                                variant: "chip"
                                                tintColor: isRes ? root.bearText : root.bullText
                                                RowLayout {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 8
                                                    anchors.rightMargin: 8
                                                    Text {
                                                        text: isRes ? "RES" : "SUP"
                                                        color: isRes ? root.bearText : root.bullText
                                                        font.pixelSize: 9
                                                        font.bold: true
                                                        Layout.preferredWidth: 28
                                                    }
                                                    Text {
                                                        text: Number(modelData.mid || 0).toFixed(Number(modelData.mid || 0) >= 100 ? 2 : 4)
                                                        color: root.textPrimary
                                                        font.pixelSize: 10
                                                        font.bold: true
                                                        Layout.fillWidth: true
                                                    }
                                                    Text {
                                                        text: Number(modelData.touches || 1) + "t | " + Number(modelData.dist_atr || 0).toFixed(1) + " ATR"
                                                        color: root.textMuted
                                                        font.pixelSize: 9
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    Item { Layout.fillHeight: true }
                                }
                            }
                        }

                        // -----------------------------------------------------
                        // TAB B: NATIVE TRADE JOURNAL (Paper Forex Journal Compatible)
                        // -----------------------------------------------------
                        ColumnLayout {
                            visible: root.expandedTab === "journal"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 8

                            // Journal Sub-Header (Account Hero + Sub-Tabs + Export/Import)
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                Text {
                                    text: Number(root.journalStats.balance || 10000).toFixed(0) + " " + String(root.journalStats.currency || "EUR")
                                    color: root.textPrimary
                                    font.pixelSize: 16
                                    font.bold: true
                                }
                                Text {
                                    readonly property real pnlVal: Number(root.journalStats.realized_pnl || 0)
                                    text: (pnlVal >= 0 ? "+" : "") + pnlVal.toFixed(0)
                                          + " (" + Number(root.journalStats.realized_pnl_pct || 0).toFixed(1) + "%)"
                                          + " | 1R=" + Number(root.journalStats.one_r_amount || 100).toFixed(0)
                                    color: pnlVal >= 0 ? root.bullText : root.bearText
                                    font.pixelSize: 10
                                    font.bold: true
                                }

                                Item { Layout.fillWidth: true }

                                Repeater {
                                    model: [
                                        { id: "log", label: "Overview & Log" },
                                        { id: "new", label: "+ Log Trade" },
                                        { id: "import", label: "Settings / JSON" }
                                    ]
                                    delegate: GlassSurface {
                                        required property var modelData
                                        readonly property bool sel: root.journalSubTab === modelData.id
                                        height: 22
                                        implicitWidth: jSubLbl.implicitWidth + 14
                                        radius: 11
                                        variant: "pill"
                                        active: sel
                                        hovered: jSubMouse.containsMouse
                                        Text {
                                            id: jSubLbl
                                            anchors.centerIn: parent
                                            text: modelData.label
                                            color: sel ? root.textPrimary : root.textSecondary
                                            font.pixelSize: 9
                                            font.bold: sel
                                        }
                                        MouseArea {
                                            id: jSubMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.journalSubTab = modelData.id
                                        }
                                    }
                                }
                            }

                            // SUB-VIEW 1: Overview Metrics + Equity Curve + Edge Breakdown + Trade Log
                            ColumnLayout {
                                visible: root.journalSubTab === "log"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                spacing: 7

                                // 6 Key Behavioral & R-Multiple Metrics
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    Repeater {
                                        model: [
                                            { label: "TRADES", val: Number(root.journalStats.closed_count || 0) + " (" + Number(root.journalStats.open_count || 0) + " open)", col: root.textPrimary },
                                            { label: "WIN RATE", val: Number(root.journalStats.closed_count || 0) > 0 ? (Number(root.journalStats.win_rate_pct || 0).toFixed(0) + "%") : "--", col: root.textPrimary },
                                            { label: "EXPECTANCY", val: Number(root.journalStats.closed_count || 0) > 0 ? ((Number(root.journalStats.expectancy_r || 0) >= 0 ? "+" : "") + Number(root.journalStats.expectancy_r || 0).toFixed(2) + "R") : "--", col: Number(root.journalStats.expectancy_r || 0) >= 0 ? root.bullText : root.bearText },
                                            { label: "MAX DD", val: Number(root.journalStats.closed_count || 0) > 0 ? (Number(root.journalStats.max_drawdown_pct || 0).toFixed(1) + "%") : "--", col: root.warnText },
                                            { label: "RULES KEPT", val: Number(root.journalStats.rules_followed_count || 0) > 0 ? ((Number(root.journalStats.rules_followed_avg_r || 0) >= 0 ? "+" : "") + Number(root.journalStats.rules_followed_avg_r || 0).toFixed(2) + "R") : "--", col: root.bullText },
                                            { label: "RULES BROKEN", val: Number(root.journalStats.rules_broken_count || 0) > 0 ? ((Number(root.journalStats.rules_broken_avg_r || 0) >= 0 ? "+" : "") + Number(root.journalStats.rules_broken_avg_r || 0).toFixed(2) + "R") : "--", col: root.bearText }
                                        ]
                                        delegate: GlassSurface {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            height: 38
                                            radius: 9
                                            variant: "input"
                                            recessed: true
                                            Column {
                                                anchors.centerIn: parent
                                                spacing: 1
                                                Text { text: modelData.label; color: root.textMuted; font.pixelSize: 8; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                                Text { text: modelData.val; color: modelData.col; font.pixelSize: 11; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
                                            }
                                        }
                                    }
                                }

                                // Cumulative R Equity Curve + Setup & Mood Edge Pills
                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 62
                                    spacing: 8

                                    GlassSurface {
                                        Layout.preferredWidth: 260
                                        Layout.fillHeight: true
                                        radius: 10
                                        variant: "input"
                                        recessed: true

                                        Text {
                                            x: 8
                                            y: 4
                                            text: "CUMULATIVE R CURVE"
                                            color: root.textMuted
                                            font.pixelSize: 8
                                            font.bold: true
                                        }

                                        Canvas {
                                            id: equityCurveCanvas
                                            anchors.fill: parent
                                            anchors.topMargin: 16
                                            anchors.leftMargin: 8
                                            anchors.rightMargin: 8
                                            anchors.bottomMargin: 6
                                            onWidthChanged: requestPaint()
                                            onHeightChanged: requestPaint()
                                            onPaint: {
                                                var ctx = getContext("2d")
                                                ctx.clearRect(0, 0, width, height)
                                                var pts = (root.journalStats && root.journalStats.equity_curve) ? root.journalStats.equity_curve : []
                                                if (!pts || pts.length < 2) {
                                                    ctx.strokeStyle = root.isLightMode ? "rgba(15, 23, 42, 0.20)" : "rgba(255,255,255,0.16)"
                                                    ctx.beginPath()
                                                    ctx.moveTo(0, height * 0.5)
                                                    ctx.lineTo(width, height * 0.5)
                                                    ctx.stroke()
                                                    return
                                                }
                                                var minR = 0.0
                                                var maxR = 0.0
                                                for (var i = 0; i < pts.length; i++) {
                                                    var rv = Number(pts[i].r_cum || 0)
                                                    if (rv < minR) minR = rv
                                                    if (rv > maxR) maxR = rv
                                                }
                                                var rng = Math.max(1.0, maxR - minR)
                                                minR -= rng * 0.12
                                                maxR += rng * 0.12
                                                rng = maxR - minR
                                                var zeroY = height - ((0 - minR) / rng) * height
                                                ctx.strokeStyle = root.isLightMode ? "rgba(15, 23, 42, 0.20)" : "rgba(255,255,255,0.16)"
                                                ctx.lineWidth = 1
                                                ctx.beginPath()
                                                ctx.moveTo(0, zeroY)
                                                ctx.lineTo(width, zeroY)
                                                ctx.stroke()

                                                var lastR = Number(pts[pts.length - 1].r_cum || 0)
                                                ctx.strokeStyle = (lastR >= 0 ? root.bullText : root.bearText).toString()
                                                ctx.lineWidth = 2
                                                ctx.beginPath()
                                                for (var j = 0; j < pts.length; j++) {
                                                    var px = (j / Math.max(1, pts.length - 1)) * width
                                                    var py = height - ((Number(pts[j].r_cum || 0) - minR) / rng) * height
                                                    if (j === 0) ctx.moveTo(px, py)
                                                    else ctx.lineTo(px, py)
                                                }
                                                ctx.stroke()
                                            }
                                        }
                                    }

                                    // Setup & Mood Edge Breakdown Strip
                                    GlassSurface {
                                        Layout.fillWidth: true
                                        Layout.fillHeight: true
                                        radius: 10
                                        variant: "input"
                                        recessed: true

                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.margins: 7
                                            spacing: 4

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 5
                                                Text { text: "SETUP EDGE:"; color: root.textMuted; font.pixelSize: 8; font.bold: true }
                                                Repeater {
                                                    model: (root.journalStats && root.journalStats.setup_breakdown) ? root.journalStats.setup_breakdown.slice(0, 3) : []
                                                    delegate: GlassSurface {
                                                        required property var modelData
                                                        height: 18
                                                        implicitWidth: sEdgeTxt.implicitWidth + 10
                                                        radius: 6
                                                        variant: "chip"
                                                        tintColor: Number(modelData.avg_r) >= 0 ? root.bullText : root.bearText
                                                        Text {
                                                            id: sEdgeTxt
                                                            anchors.centerIn: parent
                                                            text: String(modelData.name).slice(0, 14) + " " + (Number(modelData.avg_r) >= 0 ? "+" : "") + Number(modelData.avg_r).toFixed(1) + "R"
                                                            color: Number(modelData.avg_r) >= 0 ? root.bullText : root.bearText
                                                            font.pixelSize: 8
                                                            font.bold: true
                                                        }
                                                    }
                                                }
                                                Text {
                                                    visible: !root.journalStats.setup_breakdown || root.journalStats.setup_breakdown.length === 0
                                                    text: "Close trades to reveal your best setups"
                                                    color: root.textMuted
                                                    font.pixelSize: 9
                                                }
                                            }

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 5
                                                Text { text: "MOOD EDGE:"; color: root.textMuted; font.pixelSize: 8; font.bold: true }
                                                Repeater {
                                                    model: (root.journalStats && root.journalStats.mood_breakdown) ? root.journalStats.mood_breakdown.slice(0, 4) : []
                                                    delegate: GlassSurface {
                                                        required property var modelData
                                                        height: 18
                                                        implicitWidth: mEdgeTxt.implicitWidth + 10
                                                        radius: 6
                                                        variant: "chip"
                                                        tintColor: Number(modelData.avg_r) >= 0 ? root.bullText : root.bearText
                                                        Text {
                                                            id: mEdgeTxt
                                                            anchors.centerIn: parent
                                                            text: String(modelData.name).slice(0, 11) + " " + (Number(modelData.avg_r) >= 0 ? "+" : "") + Number(modelData.avg_r).toFixed(1) + "R"
                                                            color: Number(modelData.avg_r) >= 0 ? root.bullText : root.bearText
                                                            font.pixelSize: 8
                                                            font.bold: true
                                                        }
                                                    }
                                                }
                                                Text {
                                                    visible: !root.journalStats.mood_breakdown || root.journalStats.mood_breakdown.length === 0
                                                    text: "Track Calm vs FOMO / Revenge impact"
                                                    color: root.textMuted
                                                    font.pixelSize: 9
                                                }
                                            }
                                        }
                                    }
                                }

                                // Scrollable Trade Log
                                ListView {
                                    id: journalListView
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    clip: true
                                    spacing: 5
                                    model: root.journalTrades

                                    delegate: GlassSurface {
                                        required property var modelData
                                        readonly property bool isOpen: Boolean(modelData.is_open)
                                        readonly property real rVal: Number(modelData.r_multiple || 0)
                                        width: journalListView.width
                                        height: (String(modelData.why || "").length > 0 || String(modelData.lesson || "").length > 0) ? 54 : 38
                                        radius: 10
                                        variant: "card"
                                        tintColor: isOpen ? root.accentColor : (rVal > 0 ? root.bullText : root.bearText)

                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.leftMargin: 9
                                            anchors.rightMargin: 9
                                            anchors.topMargin: 5
                                            anchors.bottomMargin: 5
                                            spacing: 2

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 6

                                                Text {
                                                    text: String(modelData.pair || "") + " " + String(modelData.dir_label || "")
                                                    color: root.textPrimary
                                                    font.pixelSize: 11
                                                    font.bold: true
                                                }
                                                Text {
                                                    text: String(modelData.setup || "") + " | " + String(modelData.mood || "") + " | C" + Number(modelData.conf || 3) + "/5"
                                                    color: root.textMuted
                                                    font.pixelSize: 9
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                                Text {
                                                    visible: !Boolean(modelData.plan)
                                                    text: "BROKE RULES"
                                                    color: root.bearText
                                                    font.pixelSize: 8
                                                    font.bold: true
                                                }
                                                Text {
                                                    text: String(modelData.r_text || "OPEN") + (Boolean(modelData.has_r) ? (" (" + String(modelData.pnl_text) + ")") : "")
                                                    color: Boolean(modelData.has_r) ? (rVal >= 0 ? root.bullText : root.bearText) : root.accentColor
                                                    font.pixelSize: 10
                                                    font.bold: true
                                                }

                                                // Close @ Market button for open trades
                                                GlassSurface {
                                                    visible: isOpen
                                                    height: 20
                                                    implicitWidth: closeMktTxt.implicitWidth + 10
                                                    radius: 7
                                                    variant: "button"
                                                    active: true
                                                    hovered: closeMktMouse.containsMouse
                                                    Text {
                                                        id: closeMktTxt
                                                        anchors.centerIn: parent
                                                        text: "Close @ Mkt"
                                                        color: root.textPrimary
                                                        font.pixelSize: 9
                                                        font.bold: true
                                                    }
                                                    MouseArea {
                                                        id: closeMktMouse
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: {
                                                            if (root.svcAvailable) {
                                                                MarketService.closeJournalTradeAtMarket(modelData.id)
                                                            }
                                                        }
                                                    }
                                                }

                                                GlassSurface {
                                                    width: 20
                                                    height: 20
                                                    radius: 7
                                                    variant: "button"
                                                    hovered: delTradeMouse.containsMouse
                                                    SvgIcon {
                                                        anchors.centerIn: parent
                                                        name: "trash"
                                                        size: 11
                                                        tint: root.bearSoftText
                                                    }
                                                    MouseArea {
                                                        id: delTradeMouse
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: {
                                                            if (root.svcAvailable) {
                                                                MarketService.deleteJournalTrade(modelData.id)
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.date_text || "")
                                                      + " | E:" + modelData.entry
                                                      + " SL:" + modelData.stop
                                                      + (modelData.target ? (" TP:" + modelData.target) : "")
                                                      + (String(modelData.why || "").length > 0 ? (" | Why: " + String(modelData.why)) : "")
                                                color: root.textSecondary
                                                font.pixelSize: 9
                                                elide: Text.ElideRight
                                            }
                                        }
                                    }

                                    Text {
                                        visible: root.journalTrades.length === 0
                                        anchors.centerIn: parent
                                        text: "No trades logged yet. Click 'Plan Trade from Setup' or '+ Log Trade' to start."
                                        color: root.textMuted
                                        font.pixelSize: 11
                                    }
                                }
                            }

                            // SUB-VIEW 2: Plan / Log Trade Form
                            ColumnLayout {
                                visible: root.journalSubTab === "new"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                spacing: 7

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    MarketInput { id: formPairInput; Layout.preferredWidth: 110; placeholder: "Pair (XAUUSD)"; text: root.activeSymbol }
                                    GlassSurface {
                                        height: 26
                                        Layout.preferredWidth: 64
                                        radius: 8
                                        variant: "pill"
                                        active: root.formDir > 0
                                        tintColor: root.bullText
                                        Text { anchors.centerIn: parent; text: "LONG"; color: root.formDir > 0 ? root.bullText : root.textMuted; font.pixelSize: 10; font.bold: true }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.formDir = 1 }
                                    }
                                    GlassSurface {
                                        height: 26
                                        Layout.preferredWidth: 64
                                        radius: 8
                                        variant: "pill"
                                        active: root.formDir < 0
                                        tintColor: root.bearText
                                        Text { anchors.centerIn: parent; text: "SHORT"; color: root.formDir < 0 ? root.bearText : root.textMuted; font.pixelSize: 10; font.bold: true }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.formDir = -1 }
                                    }
                                    MarketInput { id: formEntryInput; Layout.fillWidth: true; placeholder: "Entry price" }
                                    MarketInput { id: formStopInput; Layout.fillWidth: true; placeholder: "Stop-loss" }
                                    MarketInput { id: formTargetInput; Layout.fillWidth: true; placeholder: "Target (opt)" }
                                    MarketInput { id: formExitInput; Layout.fillWidth: true; placeholder: "Exit (blank=open)" }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text { text: "Setup:"; color: root.textMuted; font.pixelSize: 10 }
                                    GlassSurface {
                                        height: 24
                                        Layout.preferredWidth: 196
                                        radius: 8
                                        variant: "button"
                                        hovered: setupCycleMouse.containsMouse
                                        Text {
                                            anchors.centerIn: parent
                                            width: parent.width - 12
                                            elide: Text.ElideRight
                                            horizontalAlignment: Text.AlignHCenter
                                            text: String(root.setupOptions[root.formSetupIdx % root.setupOptions.length])
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                        }
                                        MouseArea {
                                            id: setupCycleMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.formSetupIdx = (root.formSetupIdx + 1) % root.setupOptions.length
                                        }
                                    }

                                    Text { text: "Mood:"; color: root.textMuted; font.pixelSize: 10 }
                                    GlassSurface {
                                        height: 24
                                        Layout.preferredWidth: 140
                                        radius: 8
                                        variant: "button"
                                        hovered: moodCycleMouse.containsMouse
                                        Text {
                                            anchors.centerIn: parent
                                            width: parent.width - 12
                                            elide: Text.ElideRight
                                            horizontalAlignment: Text.AlignHCenter
                                            text: String(root.moodOptions[root.formMoodIdx % root.moodOptions.length])
                                            color: root.textPrimary
                                            font.pixelSize: 10
                                        }
                                        MouseArea {
                                            id: moodCycleMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.formMoodIdx = (root.formMoodIdx + 1) % root.moodOptions.length
                                        }
                                    }

                                    Text { text: "Conf:"; color: root.textMuted; font.pixelSize: 10 }
                                    Repeater {
                                        model: 5
                                        delegate: GlassSurface {
                                            required property int index
                                            width: 22
                                            height: 22
                                            radius: 7
                                            variant: "pill"
                                            active: root.formConf === (index + 1)
                                            Text { anchors.centerIn: parent; text: String(index + 1); color: root.textPrimary; font.pixelSize: 10; font.bold: true }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.formConf = index + 1 }
                                        }
                                    }

                                    Item { Layout.fillWidth: true }

                                    GlassSurface {
                                        height: 24
                                        implicitWidth: rulesLbl.implicitWidth + 14
                                        radius: 8
                                        variant: "pill"
                                        active: root.formFollowedRules
                                        tintColor: root.formFollowedRules ? root.bullText : root.bearText
                                        Text {
                                            id: rulesLbl
                                            anchors.centerIn: parent
                                            text: root.formFollowedRules ? "Rules Followed" : "Broke Rules"
                                            color: root.formFollowedRules ? root.bullText : root.bearText
                                            font.pixelSize: 9
                                            font.bold: true
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.formFollowedRules = !root.formFollowedRules
                                        }
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    MarketInput { id: formWhyInput; Layout.fillWidth: true; placeholder: "Why this trade? (chart structure, confluence)" }
                                    MarketInput { id: formLessonInput; Layout.fillWidth: true; placeholder: "Lesson / review note (optional)" }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: {
                                            var e = parseFloat(formEntryInput.text)
                                            var s = parseFloat(formStopInput.text)
                                            var t = parseFloat(formTargetInput.text)
                                            if (isNaN(e) || isNaN(s)) return root.journalStatus.length > 0 ? root.journalStatus : "Enter entry, stop-loss and optional target to preview R:R."
                                            if ((e - s) * root.formDir <= 0) return "WARNING: Stop-loss is on the wrong side of entry!"
                                            var risk = Math.abs(e - s)
                                            if (!isNaN(t)) {
                                                if ((t - e) * root.formDir <= 0) return "WARNING: Target is on the wrong side of entry!"
                                                var rr = Math.abs(t - e) / risk
                                                return "Valid plan | Risk: " + risk.toFixed(4) + " | Reward:Risk = " + rr.toFixed(2) + "R"
                                            }
                                            return "Valid plan | Risk distance: " + risk.toFixed(4)
                                        }
                                        color: root.textSecondary
                                        font.pixelSize: 10
                                        elide: Text.ElideRight
                                    }

                                    GlassSurface {
                                        height: 28
                                        implicitWidth: 108
                                        radius: 14
                                        variant: "button"
                                        active: true
                                        tintColor: root.accentColor
                                        hovered: saveTradeMouse.containsMouse
                                        pressed: saveTradeMouse.pressed
                                        Text { anchors.centerIn: parent; text: "Save Trade"; color: root.textPrimary; font.pixelSize: 11; font.bold: true }
                                        MouseArea {
                                            id: saveTradeMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.svcAvailable) {
                                                    MarketService.saveJournalTrade(
                                                        formPairInput.text,
                                                        root.formDir,
                                                        formEntryInput.text,
                                                        formStopInput.text,
                                                        formTargetInput.text,
                                                        formExitInput.text,
                                                        String(root.setupOptions[root.formSetupIdx % root.setupOptions.length]),
                                                        root.formConf,
                                                        String(root.moodOptions[root.formMoodIdx % root.moodOptions.length]),
                                                        formWhyInput.text,
                                                        formLessonInput.text,
                                                        root.formFollowedRules
                                                    )
                                                    root.journalSubTab = "log"
                                                }
                                            }
                                        }
                                    }
                                }

                                Item { Layout.fillHeight: true }
                            }

                            // SUB-VIEW 3: Paper Account Settings + paper-forex-journal-v1 Import/Export
                            ColumnLayout {
                                visible: root.journalSubTab === "import"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                spacing: 8

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text { text: "Starting Balance:"; color: root.textSecondary; font.pixelSize: 10 }
                                    MarketInput { id: jStartInput; Layout.preferredWidth: 100; text: String(root.journalSettings.start || 10000) }
                                    Text { text: "Risk / Trade (%):"; color: root.textSecondary; font.pixelSize: 10 }
                                    MarketInput { id: jRiskInput; Layout.preferredWidth: 70; text: String(root.journalSettings.risk || 1.0) }
                                    GlassSurface {
                                        height: 26
                                        implicitWidth: 88
                                        radius: 9
                                        variant: "button"
                                        active: true
                                        hovered: saveJSetMouse.containsMouse
                                        Text { anchors.centerIn: parent; text: "Apply"; color: root.textPrimary; font.pixelSize: 10; font.bold: true }
                                        MouseArea {
                                            id: saveJSetMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.svcAvailable) {
                                                    MarketService.updateJournalSettings(jStartInput.text, jRiskInput.text, String(root.journalSettings.currency || "EUR"))
                                                }
                                            }
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                    GlassSurface {
                                        height: 26
                                        implicitWidth: 86
                                        radius: 9
                                        variant: "button"
                                        hovered: expJsonMouse.containsMouse
                                        Text { anchors.centerIn: parent; text: "Export JSON"; color: root.textPrimary; font.pixelSize: 9; font.bold: true }
                                        MouseArea {
                                            id: expJsonMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: { if (root.svcAvailable) MarketService.exportJournalJson() }
                                        }
                                    }
                                    GlassSurface {
                                        height: 26
                                        implicitWidth: 80
                                        radius: 9
                                        variant: "button"
                                        hovered: expCsvMouse.containsMouse
                                        Text { anchors.centerIn: parent; text: "Export CSV"; color: root.textPrimary; font.pixelSize: 9; font.bold: true }
                                        MouseArea {
                                            id: expCsvMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: { if (root.svcAvailable) MarketService.exportJournalCsv() }
                                        }
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    MarketInput {
                                        id: jImportInput
                                        Layout.fillWidth: true
                                        placeholder: "Paste paper-forex-journal-v1 JSON or local .json file path to import..."
                                    }
                                    GlassSurface {
                                        height: 26
                                        implicitWidth: 96
                                        radius: 9
                                        variant: "button"
                                        active: true
                                        hovered: impJsonMouse.containsMouse
                                        Text { anchors.centerIn: parent; text: "Import JSON"; color: root.textPrimary; font.pixelSize: 10; font.bold: true }
                                        MouseArea {
                                            id: impJsonMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.svcAvailable) {
                                                    MarketService.importJournalJson(jImportInput.text)
                                                    jImportInput.text = ""
                                                }
                                            }
                                        }
                                    }
                                }

                                Text {
                                    visible: root.journalStatus.length > 0
                                    text: root.journalStatus
                                    color: root.accentColor
                                    font.pixelSize: 10
                                }

                                Item { Layout.fillHeight: true }
                            }
                        }

                        // -----------------------------------------------------
                        // TAB C: BROKER POSITIONS (Pepperstone cTrader)
                        // -----------------------------------------------------
                        ColumnLayout {
                            visible: root.expandedTab === "positions"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text { text: "SYMBOL"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 90 }
                                Text { text: "SIDE"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 54 }
                                Text { text: "LOTS"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 54 }
                                Text { text: "ENTRY"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 90 }
                                Text { text: "BID / ASK"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.fillWidth: true }
                                Text { text: "SL / TP"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 140 }
                                Text { text: "SWAP"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 64 }
                                Text { text: "MARGIN"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 74 }
                                Text { text: "uPNL"; color: root.textMuted; font.pixelSize: 10; font.bold: true; Layout.preferredWidth: 86; horizontalAlignment: Text.AlignRight }
                            }

                            ListView {
                                id: positionsList
                                visible: root.positions.length > 0
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 3
                                model: root.positions

                                delegate: RowLayout {
                                    required property var modelData
                                    width: positionsList.width
                                    height: 26
                                    spacing: 6

                                    readonly property real pnlVal: Number(modelData.unrealized_pnl || 0)

                                    Text { text: String(modelData.symbol || ""); color: root.textPrimary; font.pixelSize: 11; font.bold: true; Layout.preferredWidth: 90 }
                                    Text { text: String(modelData.side || ""); color: String(modelData.side) === "BUY" ? root.bullText : root.bearText; font.pixelSize: 11; font.bold: true; Layout.preferredWidth: 54 }
                                    Text { text: Number(modelData.lots || 0).toFixed(2); color: root.textPrimary; font.pixelSize: 11; Layout.preferredWidth: 54 }
                                    Text { text: Number(modelData.entry_price || 0).toFixed(2); color: root.textMuted; font.pixelSize: 11; Layout.preferredWidth: 90 }
                                    Text { Layout.fillWidth: true; text: Number(modelData.bid || 0).toFixed(2) + " / " + Number(modelData.ask || 0).toFixed(2); color: root.textMuted; font.pixelSize: 11; elide: Text.ElideRight }
                                    Text { text: (modelData.sl ? Number(modelData.sl).toFixed(1) : "-") + " / " + (modelData.tp ? Number(modelData.tp).toFixed(1) : "-"); color: root.textMuted; font.pixelSize: 11; Layout.preferredWidth: 140 }
                                    Text { text: Number(modelData.swap || 0).toFixed(2); color: root.textMuted; font.pixelSize: 11; Layout.preferredWidth: 64 }
                                    Text { text: Number(modelData.margin || 0).toFixed(2); color: root.textMuted; font.pixelSize: 11; Layout.preferredWidth: 74 }
                                    Text { text: (pnlVal >= 0 ? "+" : "") + pnlVal.toFixed(2); color: pnlVal >= 0 ? root.bullText : root.bearText; font.pixelSize: 11; font.bold: true; Layout.preferredWidth: 86; horizontalAlignment: Text.AlignRight }
                                }
                            }

                            Item {
                                visible: root.positions.length === 0
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                Text {
                                    anchors.centerIn: parent
                                    text: root.dataSource === "ctrader"
                                          ? "No open Pepperstone broker positions"
                                          : "Using TradingView feed - track paper positions in the Trade Journal tab."
                                    color: root.textMuted
                                    font.pixelSize: 11
                                }
                            }
                        }
                    }
                }
            }
        }

        // =====================================================================
        // W1c: Compact Over-Window Mini Mode (454x96, R:15px, Pad:16px)
        // Strict Spec Rule: NO candle or timeframe labels in W1c!
        // =====================================================================
        Item {
            id: w1cPanel
            x: root.mainX
            y: root.mainY
            width: 454
            height: 96
            visible: root.isCompact

            RowLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 12

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            text: root.displaySymbol
                            color: root.textPrimary
                            font.pixelSize: 12
                            font.bold: true
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.quoteText
                            color: root.textMuted
                            font.pixelSize: 11
                            elide: Text.ElideRight
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Text {
                            text: root.dataSource === "ctrader"
                                  ? ("Equity " + root.equityText)
                                  : "Source: TradingView"
                            color: root.textMuted
                            font.pixelSize: 11
                        }

                        Text {
                            text: root.dataSource === "ctrader"
                                  ? ("uPNL " + root.totalUnrealizedPnlText)
                                  : root.connectionMode
                            color: root.dataSource === "ctrader"
                                   ? (root.totalUnrealizedPnl >= 0 ? root.bullText : root.bearText)
                                   : root.textMuted
                            font.pixelSize: 11
                            font.bold: true
                        }
                    }
                }

                GlassSurface {
                    Layout.preferredHeight: 32
                    Layout.preferredWidth: 116
                    radius: 12
                    variant: "button"
                    hovered: w1cTvArea.containsMouse
                    pressed: w1cTvArea.pressed

                    Row {
                        anchors.centerIn: parent
                        spacing: 6
                        SvgIcon {
                            name: "external_link"
                            size: 14
                            tint: root.accentColor
                        }
                        Text {
                            text: "TradingView"
                            color: root.textPrimary
                            font.pixelSize: 11
                            font.bold: true
                        }
                    }

                    MouseArea {
                        id: w1cTvArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (root.svcAvailable) {
                                MarketService.launchTradingView()
                            }
                        }
                    }
                    GlassTooltip {
                        text: "Open full chart on TradingView"
                        hovered: w1cTvArea.containsMouse && !w1cTvArea.pressed
                    }
                }
            }
        }
    }
}
