// Widget 00: Shapeless First-Run Setup Wizard (6 Guided Sheets, Pure ASCII)
import QtQuick
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    width: 980
    height: 680
    implicitWidth: 980
    implicitHeight: 680

    readonly property bool hasSvc: (typeof SetupService !== "undefined" && SetupService !== null)
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor : "#e8c02e")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property color okGreen: "#22C55E"
    readonly property color warnAmber: "#F59E0B"
    readonly property color lockRed: "#F87171"

    property int currentStep: 0
    property bool showAdvancedTheme: false
    property string selectedWidgetId: "01_clock_pomodoro"

    readonly property var stepDefs: [
        { id: "basics", title: "Basics & KDE", subtitle: "KWin glass & extension", icon: "sparkle" },
        { id: "ai", title: "AI & Hardware", subtitle: "Tiers & cloud offload", icon: "cpu_telemetry" },
        { id: "theme", title: "Theme & Style", subtitle: "Presets & corners", icon: "sparkle" },
        { id: "widgets", title: "Widgets & Layout", subtitle: "Dev preset or custom", icon: "expand_drawer" },
        { id: "behavior", title: "Hotspots & Keys", subtitle: "Summon & fullscreen", icon: "keyboard" },
        { id: "apis", title: "Connected APIs", subtitle: "Enabled widget keys", icon: "lock_vault" }
    ]

    readonly property var anchorZoneDefs: [
        { id: "top_left", label: "Top-Left" },
        { id: "top_center", label: "Top-Center" },
        { id: "top_right", label: "Top-Right" },
        { id: "left_center", label: "Left-Center" },
        { id: "center", label: "Center" },
        { id: "right_center", label: "Right-Center" },
        { id: "bottom_left", label: "Bottom-Left" },
        { id: "bottom_center", label: "Bottom-Center" },
        { id: "bottom_right", label: "Bottom-Right" }
    ]

    function widgetsInZone(zoneId) {
        var list = root.hasSvc ? (SetupService.widgetEntries || []) : []
        var out = []
        for (var i = 0; i < list.length; i++) {
            if (list[i].enabled && String(list[i].anchor) === zoneId) {
                out.push(list[i])
            }
        }
        return out
    }

    function setKeyboardFocus(active) {
        if (typeof WidgetHost !== "undefined" && WidgetHost && typeof WidgetHost.setKeyboardInteractive === "function") {
            WidgetHost.setKeyboardInteractive(Boolean(active))
        }
    }

    component WizardPill: GlassSurface {
        id: wp
        property string label: ""
        property string iconName: ""
        property bool primary: false
        property bool enabledBtn: true
        signal clicked()

        implicitWidth: wpRow.implicitWidth + 20
        implicitHeight: 30
        height: 30
        radius: 15
        variant: "pill"
        active: primary
        hovered: wpMa.containsMouse && enabledBtn
        pressed: wpMa.pressed && enabledBtn
        opacity: enabledBtn ? 1.0 : 0.45

        RowLayout {
            id: wpRow
            anchors.centerIn: parent
            spacing: 6
            SvgIcon {
                visible: wp.iconName.length > 0
                name: wp.iconName.length > 0 ? wp.iconName : "check"
                size: 13
                tint: wp.primary ? root.accentColor : root.textPrimary
            }
            Text {
                text: wp.label
                color: root.textPrimary
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
        }
        MouseArea {
            id: wpMa
            anchors.fill: parent
            enabled: wp.enabledBtn
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: wp.clicked()
        }
    }

    RefractivePanel {
        id: wizardGlass
        anchors.fill: parent
        widgetId: "00_setup_wizard"
        primaryRect: Qt.rect(0, 0, parent.width, parent.height)

        RowLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 16

            // Left Step Navigation Rail
            GlassSurface {
                Layout.preferredWidth: 224
                Layout.fillHeight: true
                radius: 16
                variant: "card"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        MouseArea {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 38
                            onPressed: {
                                if (typeof WidgetHost !== "undefined" && WidgetHost && typeof WidgetHost.startSystemMove === "function") {
                                    WidgetHost.startSystemMove()
                                }
                            }
                            RowLayout {
                                anchors.fill: parent
                                spacing: 9
                                Image {
                                    source: (typeof AppPaths !== "undefined" && AppPaths)
                                            ? ("file://" + AppPaths.brandingDir + "/shapeless_logo.svg")
                                            : ""
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    Text {
                                        text: "Shapeless Setup"
                                        color: root.textPrimary
                                        font.pixelSize: 14
                                        font.bold: true
                                    }
                                    Text {
                                        text: "Step " + (root.currentStep + 1) + " of " + root.stepDefs.length
                                        color: root.textMuted
                                        font.pixelSize: 10
                                    }
                                }
                            }
                        }
                    }

                    Repeater {
                        model: root.stepDefs
                        delegate: GlassSurface {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            implicitHeight: 48
                            Layout.preferredHeight: 48
                            height: 48
                            radius: 12
                            variant: "button"
                            active: root.currentStep === index
                            hovered: navMa.containsMouse
                            pressed: navMa.pressed

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 9

                                GlassSurface {
                                    Layout.preferredWidth: 24
                                    Layout.preferredHeight: 24
                                    Layout.alignment: Qt.AlignVCenter
                                    width: 24
                                    height: 24
                                    radius: 12
                                    variant: "pill"
                                    active: root.currentStep >= index
                                    Text {
                                        anchors.centerIn: parent
                                        text: String(index + 1)
                                        color: root.currentStep >= index ? root.accentColor : root.textMuted
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Layout.alignment: Qt.AlignVCenter
                                    spacing: 1
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.title
                                        color: root.currentStep === index ? root.textPrimary : root.textSecondary
                                        font.pixelSize: 11
                                        font.weight: root.currentStep === index ? Font.Bold : Font.Medium
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.subtitle
                                        color: root.textMuted
                                        font.pixelSize: 9
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                            MouseArea {
                                id: navMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.currentStep = index
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }

                    Text {
                        Layout.fillWidth: true
                        visible: root.hasSvc && String(SetupService.statusBanner || "").length > 0
                        text: root.hasSvc ? String(SetupService.statusBanner || "") : ""
                        color: root.accentColor
                        font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }

                    WizardPill {
                        Layout.fillWidth: true
                        label: "Skip Setup"
                        onClicked: { if (root.hasSvc) SetupService.skipSetup() }
                    }
                }
            }

            // Right Content Sheet + Footer
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12

                // Top Drag Header
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    MouseArea {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 34
                        onPressed: {
                            if (typeof WidgetHost !== "undefined" && WidgetHost && typeof WidgetHost.startSystemMove === "function") {
                                WidgetHost.startSystemMove()
                            }
                        }
                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 1
                            Text {
                                text: root.stepDefs[root.currentStep].title
                                color: root.textPrimary
                                font.pixelSize: 17
                                font.bold: true
                            }
                            Text {
                                text: root.stepDefs[root.currentStep].subtitle
                                color: root.textMuted
                                font.pixelSize: 11
                            }
                        }
                    }

                    WizardPill {
                        label: "Refresh"
                        iconName: "refresh"
                        onClicked: { if (root.hasSvc) SetupService.refreshEnvironment() }
                    }
                }

                // Scrollable Sheet Viewport
                Flickable {
                    id: sheetFlick
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: width
                    contentHeight: sheetStack.implicitHeight + 16
                    boundsBehavior: Flickable.StopAtBounds

                    ColumnLayout {
                        id: sheetStack
                        width: sheetFlick.width - 6
                        spacing: 12

                        // =================================================
                        // SHEET 0: BASICS, KWIN PLUGIN & BROWSER EXTENSION
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 0
                            Layout.fillWidth: true
                            spacing: 10

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: envCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: envCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 8

                                    Text {
                                        text: "KDE Plasma 6 Environment Check"
                                        color: root.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        readonly property var env: root.hasSvc ? SetupService.envInfo : ({})
                                        text: "Desktop: " + (env.desktop || "KDE") + " | Session: " + (env.session_type || "wayland") + " | KWin: " + (env.kwin_version || "Detected")
                                        color: root.textSecondary
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: kwinCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: kwinCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text {
                                            Layout.fillWidth: true
                                            text: "KWin 6 Native Liquid Glass Plugin"
                                            color: root.textPrimary
                                            font.pixelSize: 13
                                            font.bold: true
                                        }
                                        Text {
                                            readonly property var env: root.hasSvc ? SetupService.envInfo : ({})
                                            text: env.plugin_installed
                                                  ? (env.abi_mismatch ? "REBUILD NEEDED" : "INSTALLED")
                                                  : "NOT INSTALLED"
                                            color: env.plugin_installed
                                                   ? (env.abi_mismatch ? root.warnAmber : root.okGreen)
                                                   : root.warnAmber
                                            font.pixelSize: 10
                                            font.bold: true
                                        }
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Compiles and loads the native 144 Hz compositor glass & refraction effect. Without it, Shapeless falls back cleanly to client-side GLSL shaders."
                                        color: root.textMuted
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        WizardPill {
                                            label: (root.hasSvc && SetupService.pluginInstallBusy)
                                                   ? "Installing..."
                                                   : "Build & Install KWin Plugin"
                                            iconName: "sparkle"
                                            primary: true
                                            enabledBtn: !(root.hasSvc && SetupService.pluginInstallBusy)
                                            onClicked: { if (root.hasSvc) SetupService.installKwinPlugin(true) }
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        visible: root.hasSvc && String(SetupService.pluginInstallStatus || "").length > 0
                                        readonly property string statusTxt: root.hasSvc ? String(SetupService.pluginInstallStatus || "") : ""
                                        text: statusTxt
                                        color: statusTxt.indexOf("failed") >= 0 || statusTxt.indexOf("error") >= 0
                                               ? root.lockRed
                                               : (statusTxt.indexOf("installed and loaded") >= 0 ? root.okGreen : root.textSecondary)
                                        font.pixelSize: 10
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: extCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: extCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 8

                                    Text {
                                        text: "Chromium / Brave / Vivaldi Extension (YouTube & Gmail Bridge)"
                                        color: root.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "1. Click Open Extension Folder below. 2. Open chrome://extensions and enable Developer Mode. 3. Click Load Unpacked and select the folder."
                                        color: root.textMuted
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                    }
                                    RowLayout {
                                        spacing: 10
                                        WizardPill {
                                            label: "Open Extension Folder"
                                            iconName: "expand_drawer"
                                            primary: true
                                            onClicked: { if (root.hasSvc) SetupService.openExtensionFolder() }
                                        }
                                        WizardPill {
                                            readonly property bool autoOn: root.hasSvc && Boolean(SetupService.envInfo.autostart_enabled)
                                            label: autoOn ? "Autostart on Login: ON" : "Enable Autostart on Login"
                                            iconName: "check"
                                            primary: autoOn
                                            onClicked: { if (root.hasSvc) SetupService.setAutostart(!autoOn) }
                                        }
                                    }
                                }
                            }
                        }

                        // =================================================
                        // SHEET 1: HARDWARE-GATED AI TIERS & AGY CLOUD
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 1
                            Layout.fillWidth: true
                            spacing: 10

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: aiToggleCol.implicitHeight + 20
                                radius: 14
                                variant: "card"
                                active: root.hasSvc && SetupService.aiFeaturesEnabled

                                RowLayout {
                                    id: aiToggleCol
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 10

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2

                                        Text {
                                            text: "Integrated AI Features"
                                            color: root.textPrimary
                                            font.pixelSize: 13
                                            font.bold: true
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: (root.hasSvc && SetupService.aiFeaturesEnabled)
                                                  ? "Enable or disable local AI models, voice, memory, and the AI Companion widget."
                                                  : "Disabled: zero AI footprint, skips all models and hides the AI Companion widget."
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            wrapMode: Text.WordWrap
                                        }
                                    }

                                    WizardPill {
                                        readonly property bool on: root.hasSvc && SetupService.aiFeaturesEnabled
                                        label: on ? "AI Features: ON" : "AI Features: OFF"
                                        primary: on
                                        onClicked: {
                                            if (root.hasSvc) SetupService.setAiFeaturesEnabled(!on)
                                        }
                                    }
                                }
                            }

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: hwRow.implicitHeight + 20
                                radius: 12
                                variant: "input"
                                recessed: true

                                RowLayout {
                                    id: hwRow
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 12
                                    readonly property var hw: root.hasSvc ? SetupService.hardwareInfo : ({})

                                    Text {
                                        Layout.fillWidth: true
                                        text: "Detected Hardware: " + (hw.cpu_cores || 0) + " CPU cores | "
                                              + Number(hw.ram_total_gb || 0).toFixed(1) + " GB RAM | "
                                              + (hw.gpu_name || "No GPU") + " (" + Number(hw.vram_total_gb || 0).toFixed(1) + " GB VRAM) | "
                                              + Number(hw.disk_free_gb || 0).toFixed(1) + " GB free disk"
                                        color: root.textSecondary
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }

                            Repeater {
                                model: root.hasSvc ? SetupService.aiTiers : []
                                delegate: GlassSurface {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: tierCol.implicitHeight + 22
                                    radius: 14
                                    variant: "card"
                                    active: root.hasSvc && SetupService.selectedAiTier === String(modelData.tier_id)
                                    opacity: modelData.available ? 1.0 : 0.56

                                    ColumnLayout {
                                        id: tierCol
                                        anchors.fill: parent
                                        anchors.margins: 11
                                        spacing: 5

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                text: String(modelData.name || "")
                                                color: root.textPrimary
                                                font.pixelSize: 13
                                                font.bold: true
                                            }
                                            GlassSurface {
                                                visible: Boolean(modelData.recommended)
                                                height: 18
                                                width: recLbl.implicitWidth + 12
                                                radius: 9
                                                variant: "pill"
                                                active: true
                                                Text {
                                                    id: recLbl
                                                    anchors.centerIn: parent
                                                    text: "RECOMMENDED"
                                                    color: root.accentColor
                                                    font.pixelSize: 8
                                                    font.bold: true
                                                }
                                            }
                                            Item { Layout.fillWidth: true }
                                            Text {
                                                text: modelData.available
                                                      ? ("RAM ~" + modelData.ram_footprint_gb + " GB | VRAM ~" + modelData.vram_footprint_gb + " GB | Disk ~" + modelData.disk_footprint_gb + " GB")
                                                      : "LOCKED"
                                                color: modelData.available ? root.textSecondary : root.lockRed
                                                font.pixelSize: 10
                                                font.bold: !modelData.available
                                            }
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.subtitle || "")
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            wrapMode: Text.WordWrap
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            visible: !modelData.available && String(modelData.lock_reason || "").length > 0
                                            text: "Hardware requirement not met: " + String(modelData.lock_reason || "")
                                            color: root.lockRed
                                            font.pixelSize: 10
                                            wrapMode: Text.WordWrap
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            visible: modelData.available && String(modelData.tier_id) === "strong_hybrid"
                                            text: "Smart Split: " + modelData.gpu_share_pct + "% GPU (" + modelData.gpu_layers + " layers) / " + modelData.cpu_share_pct + "% CPU (" + modelData.cpu_threads + " threads)"
                                            color: root.accentColor
                                            font.pixelSize: 10
                                            font.bold: true
                                        }
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: modelData.available ? Qt.PointingHandCursor : Qt.ForbiddenCursor
                                        onClicked: {
                                            if (root.hasSvc) SetupService.selectAiTier(String(modelData.tier_id))
                                        }
                                    }
                                }
                            }

                            // Cloud Offloading (agy CLI) Assistant Card
                            GlassSurface {
                                visible: root.hasSvc && SetupService.selectedAiTier !== "none"
                                Layout.fillWidth: true
                                implicitHeight: agyCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: agyCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Cloud Offloading Assistant (agy CLI Bridge)"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.bold: true
                                        }
                                        WizardPill {
                                            readonly property bool on: root.hasSvc && SetupService.cloudOffloadEnabled
                                            label: on ? "Cloud Offload: ON" : "Cloud Offload: OFF"
                                            primary: on
                                            onClicked: { if (root.hasSvc) SetupService.setCloudOffloadEnabled(!on) }
                                        }
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        readonly property var st: root.hasSvc ? SetupService.agyStatus : ({})
                                        text: st.installed
                                              ? ("Found '" + st.binary + "' at " + st.path + (st.test_message ? (" - " + st.test_message) : ""))
                                              : "agy CLI not detected in PATH. Use 'Connect Terminal' to install/authenticate, or leave Cloud Offload off for 100% local mode."
                                        color: (st.test_ok ? root.okGreen : (st.installed ? root.textSecondary : root.warnAmber))
                                        font.pixelSize: 10
                                        wrapMode: Text.WordWrap
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        WizardPill {
                                            label: "Connect Terminal (agy)"
                                            iconName: "keyboard"
                                            onClicked: { if (root.hasSvc) SetupService.openAgyTerminal() }
                                        }
                                        WizardPill {
                                            label: (root.hasSvc && SetupService.agyStatus.testing) ? "Testing..." : "Test Connection"
                                            iconName: "check"
                                            primary: true
                                            onClicked: { if (root.hasSvc) SetupService.testAgyBridge() }
                                        }
                                    }
                                }
                            }
                        }

                        // =================================================
                        // SHEET 2: THEME PRESETS, QUICK STYLE & ADVANCED
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 2
                            Layout.fillWidth: true
                            spacing: 12

                            GridLayout {
                                Layout.fillWidth: true
                                columns: 2
                                columnSpacing: 10
                                rowSpacing: 10

                                Repeater {
                                    model: root.hasSvc ? SetupService.availableUiStyles : []
                                    delegate: GlassSurface {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        implicitHeight: 74
                                        radius: 14
                                        variant: "card"
                                        active: root.hasSvc && SetupService.uiStyle === String(modelData.id)
                                        hovered: stMa.containsMouse

                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.margins: 11
                                            spacing: 3
                                            Text {
                                                text: String(modelData.name || "")
                                                color: root.textPrimary
                                                font.pixelSize: 13
                                                font.bold: true
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.description || "")
                                                color: root.textMuted
                                                font.pixelSize: 10
                                                wrapMode: Text.WordWrap
                                                maximumLineCount: 2
                                                elide: Text.ElideRight
                                            }
                                        }
                                        MouseArea {
                                            id: stMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.hasSvc) SetupService.setAppearanceParam("ui_style", String(modelData.id))
                                            }
                                        }
                                    }
                                }
                            }

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: qStyleCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: qStyleCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 10

                                    Text {
                                        text: "Quick Geometry & Colors"
                                        color: root.textPrimary
                                        font.pixelSize: 12
                                        font.bold: true
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text { text: "Corners:"; color: root.textSecondary; font.pixelSize: 11 }
                                        WizardPill {
                                            label: "Square (0 px)"
                                            primary: root.hasSvc && SetupService.wallpaperRadiusPx === 0
                                            onClicked: { if (root.hasSvc) SetupService.applyQuickCorner(0) }
                                        }
                                        WizardPill {
                                            label: "Crisp (8 px)"
                                            primary: root.hasSvc && SetupService.wallpaperRadiusPx === 8
                                            onClicked: { if (root.hasSvc) SetupService.applyQuickCorner(8) }
                                        }
                                        WizardPill {
                                            label: "Rounded (16 px)"
                                            primary: root.hasSvc && SetupService.wallpaperRadiusPx === 16
                                            onClicked: { if (root.hasSvc) SetupService.applyQuickCorner(16) }
                                        }
                                        WizardPill {
                                            label: "Soft (25 px)"
                                            primary: root.hasSvc && SetupService.wallpaperRadiusPx === 25
                                            onClicked: { if (root.hasSvc) SetupService.applyQuickCorner(25) }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text { text: "Accent:"; color: root.textSecondary; font.pixelSize: 11 }
                                        WizardPill {
                                            label: "KDE System"
                                            primary: root.hasSvc && SetupService.accentOverrideHex === ""
                                            onClicked: { if (root.hasSvc) SetupService.setAppearanceParam("accent_override_hex", "") }
                                        }
                                        Repeater {
                                            model: ["#e8c02e", "#38bdf8", "#a78bfa", "#34d399", "#fb7185"]
                                            delegate: Rectangle {
                                                required property string modelData
                                                Layout.preferredWidth: 22
                                                Layout.preferredHeight: 22
                                                Layout.alignment: Qt.AlignVCenter
                                                width: 22
                                                height: 22
                                                radius: 11
                                                color: modelData
                                                border.width: (root.hasSvc && SetupService.accentOverrideHex.toLowerCase() === modelData) ? 2 : 1
                                                border.color: "#FFFFFF"
                                                MouseArea {
                                                    anchors.fill: parent
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: { if (root.hasSvc) SetupService.setAppearanceParam("accent_override_hex", modelData) }
                                                }
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        WizardPill {
                                            label: root.showAdvancedTheme ? "Hide Advanced" : "Advanced..."
                                            onClicked: root.showAdvancedTheme = !root.showAdvancedTheme
                                        }
                                    }

                                    RowLayout {
                                        visible: root.showAdvancedTheme
                                        Layout.fillWidth: true
                                        spacing: 8
                                        WizardPill {
                                            readonly property bool neuro: root.hasSvc && SetupService.neuroEdgeEnabled
                                            label: neuro ? "Soft Neumorphic Edges: ON" : "Soft Neumorphic Edges: OFF"
                                            primary: neuro
                                            onClicked: { if (root.hasSvc) SetupService.setAppearanceParam("neuro_edge_enabled", !neuro) }
                                        }
                                        WizardPill {
                                            label: "Low Transparency"
                                            primary: root.hasSvc && SetupService.surfaceOpacity >= 0.55
                                            onClicked: { if (root.hasSvc) SetupService.setAppearanceParam("surface_opacity", 0.65) }
                                        }
                                        WizardPill {
                                            label: "Clear Glass"
                                            primary: root.hasSvc && SetupService.surfaceOpacity <= 0.25
                                            onClicked: { if (root.hasSvc) SetupService.setAppearanceParam("surface_opacity", 0.18) }
                                        }
                                    }
                                }
                            }
                        }

                        // =================================================
                        // SHEET 3: WIDGETS & LAYOUT PRESETS (DEV / CUSTOM)
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 3
                            Layout.fillWidth: true
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text { text: "Layout Preset:"; color: root.textSecondary; font.pixelSize: 11 }
                                WizardPill {
                                    label: "Dev (Intended Layout)"
                                    primary: root.hasSvc && SetupService.layoutPreset === "dev"
                                    onClicked: { if (root.hasSvc) SetupService.applyLayoutPreset("dev") }
                                }
                                WizardPill {
                                    label: "Minimal"
                                    primary: root.hasSvc && SetupService.layoutPreset === "minimal"
                                    onClicked: { if (root.hasSvc) SetupService.applyLayoutPreset("minimal") }
                                }
                                WizardPill {
                                    label: "Productivity"
                                    primary: root.hasSvc && SetupService.layoutPreset === "productivity"
                                    onClicked: { if (root.hasSvc) SetupService.applyLayoutPreset("productivity") }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                // Widget Toggle List
                                ColumnLayout {
                                    Layout.preferredWidth: 320
                                    Layout.minimumWidth: 320
                                    Layout.maximumWidth: 320
                                    Layout.alignment: Qt.AlignTop
                                    spacing: 6
                                    Repeater {
                                        model: root.hasSvc ? SetupService.widgetEntries : []
                                        delegate: GlassSurface {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            implicitHeight: 46
                                            Layout.preferredHeight: 46
                                            height: 46
                                            radius: 10
                                            variant: "button"
                                            active: root.selectedWidgetId === String(modelData.id)

                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 10
                                                anchors.rightMargin: 10
                                                spacing: 8
                                                ColumnLayout {
                                                    Layout.fillWidth: true
                                                    Layout.minimumWidth: 0
                                                    Layout.alignment: Qt.AlignVCenter
                                                    spacing: 1
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: String(modelData.name) + (modelData.is_core ? "" : " (Optional)")
                                                        color: root.textPrimary
                                                        font.pixelSize: 11
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: String(modelData.anchor_label)
                                                        color: root.textMuted
                                                        font.pixelSize: 9
                                                        elide: Text.ElideRight
                                                    }
                                                }
                                                WizardPill {
                                                    Layout.preferredWidth: 54
                                                    Layout.minimumWidth: 54
                                                    Layout.maximumWidth: 54
                                                    Layout.preferredHeight: 28
                                                    Layout.alignment: Qt.AlignVCenter
                                                    implicitHeight: 28
                                                    height: 28
                                                    radius: 14
                                                    label: modelData.enabled ? "ON" : "OFF"
                                                    primary: Boolean(modelData.enabled)
                                                    onClicked: {
                                                        if (root.hasSvc) SetupService.setWidgetEnabled(String(modelData.id), !Boolean(modelData.enabled))
                                                    }
                                                }
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                z: -1
                                                onClicked: root.selectedWidgetId = String(modelData.id)
                                            }
                                        }
                                    }
                                }

                                // Interactive 3x3 Screen Anchor Map
                                GlassSurface {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 330
                                    Layout.alignment: Qt.AlignTop
                                    radius: 14
                                    variant: "input"
                                    recessed: true

                                    Grid {
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        columns: 3
                                        rows: 3
                                        spacing: 6

                                        Repeater {
                                            model: root.anchorZoneDefs
                                            delegate: GlassSurface {
                                                required property var modelData
                                                width: (parent.width - 12) / 3
                                                height: (parent.height - 12) / 3
                                                radius: 10
                                                variant: "card"
                                                hovered: zMa.containsMouse

                                                ColumnLayout {
                                                    anchors.fill: parent
                                                    anchors.margins: 6
                                                    spacing: 3
                                                    Text {
                                                        text: modelData.label
                                                        color: root.textMuted
                                                        font.pixelSize: 9
                                                        font.bold: true
                                                    }
                                                    Repeater {
                                                        model: root.widgetsInZone(String(modelData.id))
                                                        delegate: Text {
                                                            required property var modelData
                                                            Layout.fillWidth: true
                                                            text: "* " + String(modelData.name)
                                                            color: root.textPrimary
                                                            font.pixelSize: 9
                                                            elide: Text.ElideRight
                                                        }
                                                    }
                                                    Item { Layout.fillHeight: true }
                                                }
                                                MouseArea {
                                                    id: zMa
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: {
                                                        if (root.hasSvc && root.selectedWidgetId.length > 0) {
                                                            SetupService.setWidgetAnchor(root.selectedWidgetId, String(modelData.id))
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // =================================================
                        // SHEET 4: HOTSPOTS & SHORTCUTS
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 4
                            Layout.fillWidth: true
                            spacing: 10

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: behCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: behCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 10

                                    Text {
                                        text: "Hotspot & Fullscreen Guardrails"
                                        color: root.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                    }

                                    RowLayout {
                                        spacing: 8
                                        Text { text: "Hover Dwell:"; color: root.textSecondary; font.pixelSize: 11 }
                                        WizardPill {
                                            label: "Instant (80 ms)"
                                            primary: root.hasSvc && SetupService.hotspotDwellMs <= 90
                                            onClicked: { if (root.hasSvc) SetupService.setSpatialRule("hotspot_dwell_ms", 80) }
                                        }
                                        WizardPill {
                                            label: "Balanced (140 ms)"
                                            primary: root.hasSvc && SetupService.hotspotDwellMs > 90 && SetupService.hotspotDwellMs <= 180
                                            onClicked: { if (root.hasSvc) SetupService.setSpatialRule("hotspot_dwell_ms", 140) }
                                        }
                                        WizardPill {
                                            label: "Deliberate (240 ms)"
                                            primary: root.hasSvc && SetupService.hotspotDwellMs > 180
                                            onClicked: { if (root.hasSvc) SetupService.setSpatialRule("hotspot_dwell_ms", 240) }
                                        }
                                    }

                                    RowLayout {
                                        spacing: 8
                                        WizardPill {
                                            readonly property bool on: root.hasSvc && SetupService.fullscreenGamingHide
                                            label: on ? "Hide in Fullscreen Games: ON" : "Hide in Fullscreen Games: OFF"
                                            primary: on
                                            onClicked: { if (root.hasSvc) SetupService.setSpatialRule("fullscreen_gaming_hide", !on) }
                                        }
                                        WizardPill {
                                            readonly property bool on: root.hasSvc && SetupService.autoTuckEnabled
                                            label: on ? "Auto-Tuck on Overlap: ON" : "Auto-Tuck on Overlap: OFF"
                                            primary: on
                                            onClicked: { if (root.hasSvc) SetupService.setSpatialRule("auto_tuck_enabled", !on) }
                                        }
                                    }
                                }
                            }

                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: kbCol.implicitHeight + 24
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: kbCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 6

                                    Text {
                                        text: "Default KDE Global Shortcuts"
                                        color: root.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                    }
                                    Repeater {
                                        model: root.hasSvc ? SetupService.keybindEntries : []
                                        delegate: RowLayout {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.label)
                                                color: root.textSecondary
                                                font.pixelSize: 11
                                            }
                                            Text {
                                                text: String(modelData.shortcut)
                                                color: root.accentColor
                                                font.pixelSize: 11
                                                font.bold: true
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // =================================================
                        // SHEET 5: DYNAMIC API CONNECTIONS
                        // =================================================
                        ColumnLayout {
                            visible: root.currentStep === 5
                            Layout.fillWidth: true
                            spacing: 10

                            GlassSurface {
                                visible: !root.hasSvc || SetupService.activeApiCards.length === 0
                                Layout.fillWidth: true
                                implicitHeight: 90
                                radius: 14
                                variant: "card"
                                Text {
                                    anchors.centerIn: parent
                                    text: "All of your enabled widgets work out of the box - no API keys required!"
                                    color: root.okGreen
                                    font.pixelSize: 12
                                    font.bold: true
                                }
                            }

                            Repeater {
                                model: root.hasSvc ? SetupService.activeApiCards : []
                                delegate: GlassSurface {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: apiCardCol.implicitHeight + 24
                                    radius: 14
                                    variant: "card"

                                    ColumnLayout {
                                        id: apiCardCol
                                        anchors.fill: parent
                                        anchors.margins: 12
                                        spacing: 8

                                        Text {
                                            text: String(modelData.title)
                                            color: root.textPrimary
                                            font.pixelSize: 13
                                            font.bold: true
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.subtitle || "")
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            wrapMode: Text.WordWrap
                                        }

                                        Repeater {
                                            model: modelData.fields || []
                                            delegate: RowLayout {
                                                id: apiFieldRow
                                                required property var modelData
                                                readonly property string parentWidgetId: apiCardCol.parent.modelData.widget_id
                                                Layout.fillWidth: true
                                                spacing: 8

                                                Text {
                                                    Layout.preferredWidth: 165
                                                    text: String(apiFieldRow.modelData.label)
                                                    color: root.textSecondary
                                                    font.pixelSize: 11
                                                    elide: Text.ElideRight
                                                }

                                                GlassSurface {
                                                    Layout.fillWidth: true
                                                    implicitHeight: 28
                                                    Layout.preferredHeight: 28
                                                    Layout.alignment: Qt.AlignVCenter
                                                    height: 28
                                                    radius: 8
                                                    variant: "input"
                                                    recessed: true
                                                    active: fieldInput.activeFocus

                                                    TextInput {
                                                        id: fieldInput
                                                        anchors.fill: parent
                                                        anchors.leftMargin: 8
                                                        anchors.rightMargin: 8
                                                        verticalAlignment: TextInput.AlignVCenter
                                                        color: root.textPrimary
                                                        font.pixelSize: 11
                                                        clip: true
                                                        echoMode: apiFieldRow.modelData.type === "password" ? TextInput.Password : TextInput.Normal
                                                        onActiveFocusChanged: root.setKeyboardFocus(activeFocus)
                                                        Text {
                                                            anchors.fill: parent
                                                            verticalAlignment: Text.AlignVCenter
                                                            text: String(apiFieldRow.modelData.placeholder || "")
                                                            color: root.textMuted
                                                            font.pixelSize: 10
                                                            visible: fieldInput.text.length === 0 && !fieldInput.activeFocus
                                                            elide: Text.ElideRight
                                                        }
                                                    }
                                                }

                                                WizardPill {
                                                    label: "Save"
                                                    primary: fieldInput.text.length > 0
                                                    onClicked: {
                                                        if (root.hasSvc && fieldInput.text.length > 0) {
                                                            SetupService.saveApiField(
                                                                apiFieldRow.parentWidgetId,
                                                                String(apiFieldRow.modelData.key),
                                                                fieldInput.text,
                                                                Boolean(apiFieldRow.modelData.secret)
                                                            )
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

                // Bottom Stepper Footer
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    WizardPill {
                        label: "Back"
                        enabledBtn: root.currentStep > 0
                        onClicked: { if (root.currentStep > 0) root.currentStep -= 1 }
                    }
                    Item { Layout.fillWidth: true }
                    WizardPill {
                        visible: root.currentStep < root.stepDefs.length - 1
                        label: "Next"
                        primary: true
                        onClicked: root.currentStep += 1
                    }
                    WizardPill {
                        visible: root.currentStep === root.stepDefs.length - 1
                        label: "Finish & Launch Shapeless"
                        iconName: "check"
                        primary: true
                        onClicked: { if (root.hasSvc) SetupService.finishSetup() }
                    }
                }
            }
        }
    }
}
