// Widget 07 - AI Companion (W1 405x720, W2 480x720, W3 405x110, W1c 368x112).
// Surface size: 901x846 (405 + 16 + 480 x 720 + 16 + 110).
// Pure Vector SVG icons only - zero special Unicode icon glyphs.
import QtQuick
import QtQuick.Effects
import "../../core/ui"

Item {
    id: root

    width: 901
    height: 846
    implicitWidth: 901
    implicitHeight: 846

    readonly property var bridge: (typeof AiCompanionBridge !== "undefined" && AiCompanionBridge)
                                  ? AiCompanionBridge
                                  : null
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#E8C02E")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#E2E8F0"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property color inputFillColor: (typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.aiInputFill
                                            : Qt.rgba(24 / 255.0, 24 / 255.0, 42 / 255.0, 218 / 255.0)
    readonly property color inputOutlineColor: (typeof ThemeTokens !== "undefined" && ThemeTokens)
                                               ? ThemeTokens.aiInputOutline
                                               : Qt.rgba(165 / 255.0, 180 / 255.0, 252 / 255.0, 1.0)

    readonly property bool isCompact: bridge ? bridge.isCompact : false
    readonly property bool artifactOpen: bridge ? bridge.artifactOpen : false
    readonly property bool telemetryOpen: bridge ? bridge.telemetryOpen : false
    readonly property string artifactTitle: bridge ? bridge.artifactTitle : "Artifact & Code Drawer"
    readonly property string artifactMarkdown: bridge ? bridge.artifactMarkdown : ""
    readonly property string artifactHtml: bridge ? bridge.artifactHtml : ""
    readonly property string artifactPrimaryLink: bridge ? bridge.artifactPrimaryLink : ""
    property bool artifactShowRaw: false
    readonly property string currentEmote: bridge ? bridge.currentEmote : "neutral"
    readonly property var chatMessages: bridge ? bridge.chatMessages : []
    readonly property var telemetry: bridge ? bridge.telemetry : ({
        "active_model": "Qwen2.5-3B-Instruct-IQ3_M.gguf",
        "vram_mb": 1150,
        "vram_total_mb": 4096,
        "dream_state": "IDLE (14B mmap)",
        "pending_turns": 0,
        "mic_mode": "ptt",
        "mic_active": false,
        "mic_state": "off",
        "mic_level": 0.0,
        "mic_error": "",
        "discord_broadcast": false,
        "cloud_jobs": [],
        "status_label": "STANDBY"
    })
    readonly property bool micActive: Boolean(telemetry && telemetry.mic_active)
    readonly property string micState: {
        var st = (telemetry && telemetry.mic_state) ? String(telemetry.mic_state) : ""
        if (st.length > 0) return st
        return micActive ? "listening" : "off"
    }
    readonly property bool micBusy: micActive || micState === "transcribing"
    readonly property real micLevel: Math.max(0.0, Math.min(1.0, Number((telemetry && telemetry.mic_level) || 0.0)))
    readonly property color micTintColor: {
        if (micState === "hearing") return "#34D399"
        if (micState === "transcribing") return "#FBBF24"
        if (micState === "loading") return "#A5B4FC"
        if (micState === "error") return "#F87171"
        if (micActive) return root.accentColor
        return "#CBD5E1"
    }
    readonly property string micPlaceholderText: {
        if (micState === "transcribing") return "Transcribing voice..."
        if (micState === "loading") return "Loading speech model..."
        if (micState === "hearing") return "Hearing voice... speak freely"
        if (micState === "error") return "Mic unavailable - check Audio Settings"
        if (micActive) return "Listening... speak now"
        return "Message AI companion..."
    }
    readonly property color micPlaceholderColor: {
        if (micState === "hearing") return "#6EE7B7"
        if (micState === "transcribing") return "#FDE68A"
        if (micState === "loading") return "#C7D2FE"
        if (micState === "error") return "#FCA5A5"
        if (micActive) return Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.88)
        return Qt.rgba(1, 1, 1, 0.42)
    }
    readonly property var activeCloudJob: {
        var jobs = telemetry && telemetry.cloud_jobs ? telemetry.cloud_jobs : []
        return (jobs && jobs.length > 0) ? jobs[0] : null
    }

    property bool telemetryPinned: false

    function setTelemetryOpenState(openState) {
        if (root.bridge && root.bridge.setTelemetryOpen) {
            root.bridge.setTelemetryOpen(openState)
        } else if (root.bridge && root.telemetryOpen !== openState) {
            root.bridge.toggleTelemetry()
        }
    }

    function updateTelemetryHover() {
        if (root.isCompact) {
            return
        }
        var hovering = telemBtnHover.hovered || telemGapHover.hovered || w3Hover.hovered
        if (hovering) {
            telemetryCloseTimer.stop()
            if (!root.telemetryOpen) {
                root.setTelemetryOpenState(true)
            }
        } else if (!root.telemetryPinned && root.telemetryOpen) {
            telemetryCloseTimer.restart()
        }
    }

    Timer {
        id: telemetryCloseTimer
        interval: 180
        repeat: false
        onTriggered: {
            var hovering = telemBtnHover.hovered || telemGapHover.hovered || w3Hover.hovered
            if (!hovering && !root.telemetryPinned && !root.isCompact && root.telemetryOpen) {
                root.setTelemetryOpenState(false)
            }
        }
    }

    onIsCompactChanged: {
        if (isCompact) {
            root.telemetryPinned = false
            telemetryCloseTimer.stop()
            if (root.telemetryOpen) {
                root.setTelemetryOpenState(false)
            }
        }
    }

    function submitPrompt() {
        var text = promptInput.text.trim()
        if (!text) {
            return
        }
        if (root.bridge) {
            root.bridge.sendUserMessage(text)
        }
        promptInput.text = ""
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "left_center"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1X: alignRight ? 496 : (alignCenterX ? Math.round(248 * (1.0 - glass.effectiveChild2Progress)) : 0)
    readonly property int w1Y: alignBottom ? 126 : 0
    readonly property int w1cX: alignRight ? 533 : (alignCenterX ? 266 : 0)
    readonly property int w1cY: alignBottom ? 734 : (alignCenterY ? 367 : 0)
    readonly property int w2X: alignRight ? 0 : (w1X + 421)
    readonly property int w3Y: alignBottom ? 0 : 736

    RefractivePanel {
        id: glass
        anchors.fill: parent
        isCompact: root.isCompact
        primaryRect: root.isCompact ? Qt.rect(root.w1cX, root.w1cY, 368, 112) : Qt.rect(root.w1X, root.w1Y, 405, 720)
        childRect2: (!root.isCompact && root.artifactOpen) ? Qt.rect(root.w2X, root.w1Y, 480, 720) : Qt.rect(0, 0, 0, 0)
        childRect3: (!root.isCompact && root.telemetryOpen) ? Qt.rect(root.w1X, root.w3Y, 405, 110) : Qt.rect(0, 0, 0, 0)
        mitosisProgress: (!root.isCompact && (root.artifactOpen || root.telemetryOpen)) ? 1.0 : 0.0

        // =================================================================
        // W1 - Full-Height Frameless Glass Companion (405x720, R=25px)
        // =================================================================
        Item {
            id: mainPanel
            x: root.w1X
            y: root.w1Y
            width: 405
            height: 720
            visible: !root.isCompact

            // Dynamic cluster pager pill (auto-visible only when grouped with 1+ other widgets)
            TopLeftSlotPager {
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.topMargin: 12
                anchors.rightMargin: 12
                z: 20
                slots: []
                accentColor: root.accentColor
            }

            // Rounded corner clip mask for full-height Z1 character stage
            Rectangle {
                id: w1CornerMask
                anchors.fill: stageWrapper
                radius: glass.cornerRadius
                visible: false
                layer.enabled: true
            }

            // Z1: Full-height Track 2 24fps PNGTuber Stage (no inner box)
            Item {
                id: stageWrapper
                anchors.fill: parent
                z: 1
                layer.enabled: true
                layer.effect: MultiEffect {
                    maskEnabled: true
                    maskSource: w1CornerMask
                }

                PNGTuberStage {
                    id: pngTuberStage
                    anchors.fill: parent
                }
            }

            // Top 28px alpha fade mask preserving strict Y=280px Bust Clearance
            Rectangle {
                id: chatFadeMask
                x: 16
                y: 280
                width: 373
                height: 352
                visible: false
                layer.enabled: true
                gradient: Gradient {
                    GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, 0.0) }
                    GradientStop { position: 0.08; color: Qt.rgba(1, 1, 1, 1.0) }
                    GradientStop { position: 1.0; color: Qt.rgba(1, 1, 1, 1.0) }
                }
            }

            // Z2: Transparent Floating Chat Stream (Y: 280..632, zero chat-box bg)
            Item {
                id: chatStreamContainer
                x: 16
                y: 280
                width: 373
                height: 352
                z: 2
                layer.enabled: true
                layer.effect: MultiEffect {
                    maskEnabled: true
                    maskSource: chatFadeMask
                }

                ListView {
                    id: chatListView
                    anchors.fill: parent
                    clip: true
                    spacing: 4
                    topMargin: 24
                    bottomMargin: 6
                    model: root.chatMessages
                    boundsBehavior: Flickable.StopAtBounds

                    onCountChanged: {
                        Qt.callLater(function() {
                            if (chatListView.count > 0) {
                                chatListView.positionViewAtEnd()
                            }
                        })
                    }

                    delegate: GlassChatBubble {
                        width: chatListView.width
                        role: modelData.role || "assistant"
                        messageText: modelData.text || ""
                        emote: modelData.emote || "neutral"
                        hasArtifact: Boolean(modelData.hasArtifact)
                        artifactTitle: modelData.artifactTitle || ""
                        artifactMarkdown: modelData.artifactMd || ""

                        onCopyRequested: function(txt) {
                            if (root.bridge) {
                                root.bridge.copyToClipboard(txt)
                            }
                        }
                        onExpandArtifactRequested: function(md, title) {
                            if (root.bridge) {
                                root.bridge.openArtifact(md, title)
                            }
                        }
                    }
                }
            }

            // Z3: Floating Translucent Glass Input Dock (Y: 644..704, R=18px)
            GlassSurface {
                id: inputDock
                x: 16
                y: 644
                width: 373
                height: 60
                radius: 18
                z: 3
                variant: "input"
                recessed: true
                active: promptInput.activeFocus
                borderColorOverride: promptInput.activeFocus
                                     ? Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.78)
                                     : Qt.rgba(root.inputOutlineColor.r, root.inputOutlineColor.g, root.inputOutlineColor.b, 0.42)

                Row {
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 10
                    spacing: 8

                    // Mic toggle button with live state & audio level feedback
                    GlassSurface {
                        id: micButton
                        width: 36
                        height: 36
                        radius: 12
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.micActive || root.micState === "transcribing" || root.micState === "error"
                        tintColor: active ? root.micTintColor : Qt.rgba(0, 0, 0, 0)
                        hovered: micHover.containsMouse
                        pressed: micHover.pressed

                        // Subtle animated halo ring while listening / hearing / transcribing
                        Rectangle {
                            anchors.centerIn: parent
                            width: parent.width + 6 + (root.micState === "hearing" ? Math.round(root.micLevel * 6) : 0)
                            height: parent.height + 6 + (root.micState === "hearing" ? Math.round(root.micLevel * 6) : 0)
                            radius: Math.min(15 * micButton.hostInnerRadiusScale, width * 0.5)
                            color: "transparent"
                            border.width: 1.5
                            border.color: root.micTintColor
                            visible: root.micActive || root.micState === "transcribing"
                            opacity: 0.45

                            SequentialAnimation on opacity {
                                running: root.micActive || root.micState === "transcribing"
                                loops: Animation.Infinite
                                NumberAnimation { to: 0.12; duration: root.micState === "transcribing" ? 420 : 750; easing.type: Easing.InOutSine }
                                NumberAnimation { to: 0.58; duration: root.micState === "transcribing" ? 420 : 750; easing.type: Easing.InOutSine }
                            }
                        }

                        SvgIcon {
                            anchors.centerIn: parent
                            anchors.verticalCenterOffset: root.micActive ? -2 : 0
                            name: root.micBusy ? "mic" : "mic_off"
                            size: 16
                            tint: root.micTintColor
                        }

                        // Live microphone input level bar at bottom of mic button
                        Rectangle {
                            visible: root.micActive || root.micState === "transcribing"
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 4
                            width: 24
                            height: 3
                            radius: Math.min(1.5 * micButton.hostInnerRadiusScale, 1.5)
                            color: Qt.rgba(1, 1, 1, 0.18)

                            Rectangle {
                                anchors.left: parent.left
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                radius: Math.min(1.5 * micButton.hostInnerRadiusScale, 1.5)
                                color: root.micTintColor
                                width: root.micState === "transcribing"
                                       ? parent.width
                                       : Math.max(3, Math.round(parent.width * Math.max(0.12, root.micLevel)))
                                Behavior on width {
                                    NumberAnimation { duration: 90; easing.type: Easing.OutQuad }
                                }
                            }
                        }

                        MouseArea {
                            id: micHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge) {
                                    root.bridge.toggleMic()
                                }
                            }
                        }

                        GlassTooltip {
                            text: root.micActive
                                  ? "Stop voice input (sends current speech)"
                                  : "Toggle live voice input (Whisper STT)"
                            hovered: micHover.containsMouse && !micHover.pressed
                        }
                    }

                    // Prompt text input
                    Item {
                        width: parent.width - 36 - 36 - 36 - 24
                        height: 40
                        anchors.verticalCenter: parent.verticalCenter

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            text: root.micPlaceholderText
                            color: root.micPlaceholderColor
                            font.pixelSize: 13
                            elide: Text.ElideRight
                            visible: promptInput.text.length === 0
                        }

                        TextInput {
                            id: promptInput
                            anchors.fill: parent
                            verticalAlignment: TextInput.AlignVCenter
                            color: root.textPrimary
                            selectionColor: root.accentColor
                            font.pixelSize: 13
                            clip: true
                            onAccepted: root.submitPrompt()
                            onActiveFocusChanged: {
                                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.setKeyboardInteractive(activeFocus)
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                propagateComposedEvents: true
                                onPressed: function(mouse) {
                                    if (typeof WidgetHost !== "undefined" && WidgetHost) {
                                        WidgetHost.setKeyboardInteractive(true)
                                        WidgetHost.requestActivate()
                                    }
                                    promptInput.forceActiveFocus()
                                    mouse.accepted = false
                                }
                            }
                        }
                    }

                    // Send button
                    GlassSurface {
                        width: 36
                        height: 36
                        radius: 12
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        tintColor: Qt.rgba(165 / 255.0, 180 / 255.0, 252 / 255.0, 1.0)
                        hovered: sendHover.containsMouse
                        pressed: sendHover.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "send"
                            size: 16
                            tint: "#E0E7FF"
                        }

                        MouseArea {
                            id: sendHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.submitPrompt()
                        }

                        GlassTooltip {
                            text: "Send message"
                            hovered: sendHover.containsMouse && !sendHover.pressed
                        }
                    }

                    // Subtle W3 Process Telemetry hover-expand trigger button
                    GlassSurface {
                        width: 36
                        height: 36
                        radius: 12
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: root.telemetryOpen
                        hovered: telemBtnHover.hovered
                        pressed: telemHover.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "cpu_telemetry"
                            size: 16
                            tint: root.telemetryOpen ? root.accentColor : "#CBD5E1"
                        }

                        HoverHandler {
                            id: telemBtnHover
                            onHoveredChanged: root.updateTelemetryHover()
                        }

                        MouseArea {
                            id: telemHover
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.telemetryPinned = !root.telemetryPinned
                                root.setTelemetryOpenState(root.telemetryPinned)
                            }
                        }

                        GlassTooltip {
                            text: root.telemetryPinned
                                  ? "Unpin & hide AI telemetry"
                                  : "AI model, VRAM & voice telemetry (click to pin)"
                            hovered: telemBtnHover.hovered
                        }
                    }
                }
            }
        }

        // =================================================================
        // W2 - Dynamic Left/Right Mitosis Artifact & Code Drawer (480x720)
        // =================================================================
        Item {
            id: artifactDrawerClip
            x: glass.effectiveRect2.x
            y: glass.effectiveRect2.y
            width: glass.effectiveRect2.width
            height: glass.effectiveRect2.height
            clip: glass.effectiveChild2Progress < 0.995
            opacity: glass.child2ContentOpacity
            visible: !root.isCompact && glass.effectiveChild2Progress > 0.01

            Item {
                id: artifactDrawer
                x: root.alignRight ? 0 : (parent.width - 480)
                y: 0
                width: 480
                height: 720

                Column {
                    anchors.fill: parent
                    anchors.margins: 18
                    spacing: 12

                // Drawer header
                Row {
                    width: parent.width
                    height: 32
                    spacing: 10

                    SvgIcon {
                        name: "document_code"
                        size: 18
                        tint: "#A5B4FC"
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    Text {
                        width: parent.width - 18 - (root.artifactPrimaryLink !== "" ? 58 : 0) - 52 - 64 - (root.artifactPrimaryLink !== "" ? 50 : 40)
                        text: root.artifactTitle
                        color: root.textPrimary
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    // Open linked file/URL directly (e.g. generated HTML preview)
                    GlassSurface {
                        visible: root.artifactPrimaryLink !== ""
                        width: 54
                        height: 28
                        radius: 8
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "pill"
                        active: true
                        hovered: openLinkHover.containsMouse
                        pressed: openLinkHover.pressed

                        Text {
                            anchors.centerIn: parent
                            text: "Open"
                            color: root.textPrimary
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            id: openLinkHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge && root.artifactPrimaryLink !== "") {
                                    root.bridge.openLink(root.artifactPrimaryLink)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Open linked file in browser or app"
                            hovered: openLinkHover.containsMouse && !openLinkHover.pressed
                            preferBelow: true
                        }
                    }

                    // Toggle Rendered Markdown vs Raw Source
                    GlassSurface {
                        width: 48
                        height: 28
                        radius: 8
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "pill"
                        active: root.artifactShowRaw
                        tintColor: root.artifactShowRaw ? Qt.rgba(165 / 255.0, 180 / 255.0, 252 / 255.0, 1.0) : Qt.rgba(0, 0, 0, 0)
                        hovered: rawToggleHover.containsMouse
                        pressed: rawToggleHover.pressed

                        Text {
                            anchors.centerIn: parent
                            text: root.artifactShowRaw ? "Rich" : "Raw"
                            color: root.textSecondary
                            font.pixelSize: 10
                            font.weight: Font.Medium
                        }

                        MouseArea {
                            id: rawToggleHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.artifactShowRaw = !root.artifactShowRaw
                        }
                        GlassTooltip {
                            text: root.artifactShowRaw ? "Switch to formatted view" : "View raw markdown source"
                            hovered: rawToggleHover.containsMouse && !rawToggleHover.pressed
                            preferBelow: true
                        }
                    }

                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 8
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: copyDrawerHover.containsMouse
                        pressed: copyDrawerHover.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "copy"
                            size: 14
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: copyDrawerHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge) {
                                    root.bridge.copyToClipboard(root.artifactMarkdown)
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Copy artifact to clipboard"
                            hovered: copyDrawerHover.containsMouse && !copyDrawerHover.pressed
                            preferBelow: true
                        }
                    }

                    GlassSurface {
                        width: 28
                        height: 28
                        radius: 8
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        hovered: closeDrawerHover.containsMouse
                        pressed: closeDrawerHover.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 14
                            tint: "#E2E8F0"
                        }

                        MouseArea {
                            id: closeDrawerHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge) {
                                    root.bridge.toggleArtifactDrawer()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Close artifact drawer"
                            hovered: closeDrawerHover.containsMouse && !closeDrawerHover.pressed
                            preferBelow: true
                        }
                    }
                }

                // Markdown / Code viewer container
                GlassSurface {
                    width: parent.width
                    height: parent.height - 44
                    radius: 14
                    variant: "input"
                    recessed: true
                    borderColorOverride: Qt.rgba(165 / 255.0, 180 / 255.0, 252 / 255.0, 0.30)

                    Flickable {
                        anchors.fill: parent
                        anchors.margins: 12
                        contentWidth: width
                        contentHeight: artifactEdit.implicitHeight + 12
                        clip: true

                        TextEdit {
                            id: artifactEdit
                            width: parent.width
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.Wrap
                            textFormat: root.artifactShowRaw ? TextEdit.PlainText : TextEdit.RichText
                            text: root.artifactShowRaw ? root.artifactMarkdown : root.artifactHtml
                            color: root.textSecondary
                            font.family: root.artifactShowRaw ? "monospace" : ""
                            font.pixelSize: 12
                            onLinkActivated: function(link) {
                                if (root.bridge) {
                                    root.bridge.openLink(link)
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                acceptedButtons: Qt.NoButton
                                cursorShape: artifactEdit.hoveredLink !== "" ? Qt.PointingHandCursor : Qt.IBeamCursor
                            }
                        }
                    }
                }
            }
            }
        }

        // Invisible hover bridge spanning W1 edge and 16px W3 gap (flips UPWARD on bottom zones)
        Item {
            id: telemGapBridge
            x: root.w1X
            y: root.alignBottom ? 108 : 692
            width: 405
            height: 46
            z: 5
            visible: !root.isCompact && root.telemetryOpen

            HoverHandler {
                id: telemGapHover
                onHoveredChanged: root.updateTelemetryHover()
            }
        }

        // =================================================================
        // W3 - Dynamic Upward/Downward Mitosis Process Telemetry (405x110)
        // =================================================================
        Item {
            id: telemetryPanelClip
            x: glass.effectiveRect3.x
            y: glass.effectiveRect3.y
            width: glass.effectiveRect3.width
            height: glass.effectiveRect3.height
            clip: glass.effectiveChild3Progress < 0.995
            opacity: glass.child3ContentOpacity
            visible: !root.isCompact && glass.effectiveChild3Progress > 0.01

            Item {
                id: telemetryPanel
                x: 0
                y: root.alignBottom ? 0 : (parent.height - 110)
                width: 405
                height: 110

                HoverHandler {
                    id: w3Hover
                    onHoveredChanged: root.updateTelemetryHover()
                }

            Column {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 8

                // Row 1: Local Model + Free VRAM
                Row {
                    width: parent.width
                    height: 20
                    spacing: 8

                    SvgIcon {
                        name: "cpu_telemetry"
                        size: 13
                        tint: "#A5B4FC"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: root.telemetry.active_model || "Qwen 3.5 4B"
                        color: root.textPrimary
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        width: 225
                        elide: Text.ElideRight
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: (root.telemetry.vram_mb || 0) + " / " + (root.telemetry.vram_total_mb || 4096) + " MB"
                        color: root.textMuted
                        font.pixelSize: 11
                        horizontalAlignment: Text.AlignRight
                        width: parent.width - 225 - 21
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }

                // Row 2: Voice Mode + Memory State
                Row {
                    width: parent.width
                    height: 20
                    spacing: 8

                    SvgIcon {
                        name: root.micBusy ? "mic" : "mic_off"
                        size: 13
                        tint: (root.micBusy || root.micState === "error") ? root.micTintColor : "#94A3B8"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: String(root.telemetry.mic_mode || "vad").toUpperCase()
                              + " " + (root.micState !== "off" ? root.micState : "ready")
                        color: root.textSecondary
                        font.pixelSize: 11
                        width: 170
                        elide: Text.ElideRight
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: "Memory: " + (root.telemetry.dream_state || "Idle")
                        color: root.textMuted
                        font.pixelSize: 11
                        horizontalAlignment: Text.AlignRight
                        width: parent.width - 170 - 21
                        elide: Text.ElideRight
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }

                // Row 3: Cloud Job Status + Cancel (only highlights when active)
                Row {
                    width: parent.width
                    height: 20
                    spacing: 8

                    SvgIcon {
                        name: "info_pulse"
                        size: 13
                        tint: root.activeCloudJob ? root.accentColor : "#64748B"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: root.activeCloudJob
                              ? ("Cloud: " + (root.activeCloudJob.label || root.activeCloudJob.tool_name))
                              : "Cloud: Idle"
                        color: root.activeCloudJob ? "#FDE68A" : root.textMuted
                        font.pixelSize: 11
                        width: parent.width - 21 - (root.activeCloudJob ? 24 : 0)
                        elide: Text.ElideRight
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    GlassSurface {
                        visible: root.activeCloudJob !== null
                        width: 18
                        height: 18
                        radius: 6
                        anchors.verticalCenter: parent.verticalCenter
                        variant: "button"
                        active: cancelHover.containsMouse
                        tintColor: cancelHover.containsMouse ? "#EF4444" : Qt.rgba(0, 0, 0, 0)
                        hovered: cancelHover.containsMouse
                        pressed: cancelHover.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 10
                            tint: "#FECACA"
                        }

                        MouseArea {
                            id: cancelHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge && root.activeCloudJob) {
                                    root.bridge.cancelCloudJob(String(root.activeCloudJob.job_id || ""))
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Cancel running cloud job"
                            hovered: cancelHover.containsMouse && !cancelHover.pressed
                        }
                    }
                }
            }
            }
        }

        // =================================================================
        // W1c - Compact Over-Window Mini Mode (368x112, R=15px, Pad=16px)
        // =================================================================
        Item {
            id: compactPanel
            x: root.w1cX
            y: root.w1cY
            width: 368
            height: 112
            visible: root.isCompact

            Row {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 12

                // Circular cropped live avatar bust
                Item {
                    width: 76
                    height: 76
                    anchors.verticalCenter: parent.verticalCenter

                    Rectangle {
                        id: bustCircleMask
                        anchors.fill: parent
                        radius: 38
                        visible: false
                        layer.enabled: true
                    }

                    Item {
                        anchors.fill: parent
                        layer.enabled: true
                        layer.effect: MultiEffect {
                            maskEnabled: true
                            maskSource: bustCircleMask
                        }

                        PNGTuberStage {
                            x: -36
                            y: -6
                            width: 148
                            height: 263
                            showDebugBadge: false
                        }
                    }

                    Rectangle {
                        anchors.fill: parent
                        radius: 38
                        color: "transparent"
                        border.width: 1.5
                        border.color: Qt.rgba(160 / 255.0, 156 / 255.0, 240 / 255.0, 0.85)
                    }
                }

                // Concise status & active emote
                Column {
                    width: parent.width - 76 - 12 - 76 - 12
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4

                    Text {
                        width: parent.width
                        text: root.telemetry.status_label || "READY"
                        color: root.accentColor
                        font.pixelSize: 12
                        font.weight: Font.Bold
                        elide: Text.ElideRight
                    }

                    Text {
                        visible: root.currentEmote !== "neutral"
                        width: parent.width
                        text: root.currentEmote.toUpperCase()
                        color: root.textSecondary
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                }

                    // Compact controls: mic.svg + sparkle.svg (expand)
                Row {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8

                    GlassSurface {
                        width: 34
                        height: 34
                        radius: 10
                        variant: "button"
                        active: root.micActive || root.micState === "transcribing" || root.micState === "error"
                        tintColor: active ? root.micTintColor : Qt.rgba(0, 0, 0, 0)
                        hovered: compactMicMouse.containsMouse
                        pressed: compactMicMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: root.micBusy ? "mic" : "mic_off"
                            size: 16
                            tint: (root.micBusy || root.micState === "error") ? root.micTintColor : "#E2E8F0"
                        }

                        MouseArea {
                            id: compactMicMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge) {
                                    root.bridge.toggleMic()
                                }
                            }
                        }
                        GlassTooltip {
                            text: root.micActive
                                  ? "Stop voice input"
                                  : "Toggle live voice input (Whisper STT)"
                            hovered: compactMicMouse.containsMouse && !compactMicMouse.pressed
                        }
                    }

                    GlassSurface {
                        width: 34
                        height: 34
                        radius: 10
                        variant: "button"
                        tintColor: Qt.rgba(160 / 255.0, 156 / 255.0, 240 / 255.0, 1.0)
                        hovered: compactExpandMouse.containsMouse
                        pressed: compactExpandMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "sparkle"
                            size: 16
                            tint: "#E0E7FF"
                        }

                        MouseArea {
                            id: compactExpandMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.bridge) {
                                    root.bridge.toggleCompact()
                                }
                            }
                        }
                        GlassTooltip {
                            text: "Expand full AI companion view"
                            hovered: compactExpandMouse.containsMouse && !compactExpandMouse.pressed
                        }
                    }
                }
            }
        }
    }
}
