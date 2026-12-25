// Widget 09: Settings Hub (980x680 Resizable Center Overlay)
// Pure Vector SVG icons only via SvgIcon (zero special Unicode icon glyphs).
import QtQuick
import QtQuick.Layouts
import "../../core/ui"

Item {
    id: root

    width: 980
    height: 680
    implicitWidth: 980
    implicitHeight: 680

    readonly property bool hasService: (typeof SettingsService !== "undefined" && SettingsService !== null)
    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")
    readonly property real innerRadiusScale: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.effectiveInnerRadiusScale !== undefined)
                                             ? Math.max(0.0, Math.min(1.5, Number(WidgetHost.effectiveInnerRadiusScale)))
                                             : (root.hasService ? SettingsService.effectiveInnerRadiusScale : 1.0)
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#CBD5E1"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property color surfaceCard: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.055) : Qt.rgba(1.0, 1.0, 1.0, 0.055)
    readonly property color surfaceCardHover: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.095) : Qt.rgba(1.0, 1.0, 1.0, 0.085)
    readonly property color surfaceInput: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.08) : Qt.rgba(0.04, 0.05, 0.10, 0.34)
    readonly property color surfaceBorder: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.18) : Qt.rgba(1.0, 1.0, 1.0, 0.14)
    readonly property color okGreen: isLightMode ? "#047857" : "#22C55E"
    readonly property color warnAmber: isLightMode ? "#B45309" : "#F59E0B"

    property int currentTab: 0
    property bool legacyAccountsExpanded: false
    property bool aiAdvancedExpanded: false
    property bool systemTechExpanded: false
    property real statusPulse: 0.0
    readonly property bool aiEnabled: root.hasService ? SettingsService.aiFeaturesEnabled : true

    readonly property var navItems: [
        { id: "appearance", title: "Appearance", icon: "sparkle", tip: "Glass optics, accent color, corners, and UI scale" },
        { id: "widgets", title: "Widgets", icon: "expand_drawer", tip: "Enable or disable individual widgets and auto-display schedules" },
        { id: "schedules", title: "Behavior", icon: "clock_schedule", tip: "Edge hotspots, fullscreen rules, and auto-tuck behavior" },
        { id: "keybinds", title: "Shortcuts", icon: "keyboard", tip: "Global KDE keyboard shortcuts for summoning widgets" },
        { id: "accounts", title: "Accounts & Media", icon: "lock_vault", tip: "Audio devices, media sync, and service accounts" },
        { id: "ai_companion", title: "AI Companion", icon: "cpu_telemetry", tip: "Local LLM models, voice TTS, and Discord voice chat" },
        { id: "diagnostics", title: "System", icon: "info_pulse", tip: "Window tracker status, logs, and daemon diagnostics" }
    ]

    function setKeyboardFocus(active) {
        if (typeof WidgetHost !== "undefined" && WidgetHost) {
            WidgetHost.setKeyboardInteractive(Boolean(active))
        }
    }

    Connections {
        target: root.hasService ? SettingsService : null
        function onStatusMessageChanged() {
            statusPulseAnim.restart()
        }
    }

    SequentialAnimation {
        id: statusPulseAnim
        NumberAnimation { target: root; property: "statusPulse"; to: 1.0; duration: 150; easing.type: Easing.OutCubic }
        PauseAnimation { duration: 900 }
        NumberAnimation { target: root; property: "statusPulse"; to: 0.0; duration: 420; easing.type: Easing.InOutCubic }
    }

    // =========================================================================
    // Reusable Style-Aware Glass & Neumorphic Controls (GlassSurface backed)
    // =========================================================================

    component GlassToggle: GlassSurface {
        id: toggleRoot
        property bool checked: false
        property string tooltip: ""
        signal toggled(bool newValue)

        width: 48
        height: 26
        radius: 13
        opacity: toggleRoot.enabled ? 1.0 : 0.45
        Behavior on opacity { NumberAnimation { duration: 140 } }
        variant: "input"
        recessed: true
        active: checked
        hovered: toggleMouse.containsMouse
        pressed: toggleMouse.pressed
        // Tint directly on the carved recessed groove so the Gaussian inset shadow sculpts
        // over the active accent fill (true Soft UI toggle, never a flat sticker overlay!)
        tintColor: checked
                   ? Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.72)
                   : Qt.rgba(0, 0, 0, 0)

        GlassSurface {
            id: toggleThumb
            width: toggleMouse.pressed ? 21 : 19
            height: 19
            radius: 9.5
            y: 3.5
            x: toggleRoot.checked ? (toggleRoot.width - width - 3.5) : 3.5
            variant: "button"
            recessed: false
            hovered: toggleMouse.containsMouse
            tintColor: (toggleRoot.neuroAmount > 0.05)
                       ? Qt.rgba(1.0, 1.0, 1.0, toggleRoot.checked ? 0.16 : 0.06)
                       : Qt.rgba(1.0, 1.0, 1.0, 0.85)
            Behavior on x { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
            Behavior on width { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }

            // Crisp bright inner core only when non-neumorphic; delicate specular dot in neumorphism
            Rectangle {
                anchors.centerIn: parent
                width: (toggleRoot.neuroAmount > 0.05) ? 6 : (parent.width - 2)
                height: width
                radius: Math.min((width / 2) * toggleThumb.hostInnerRadiusScale, width / 2)
                color: (toggleRoot.neuroAmount > 0.05 && toggleRoot.checked)
                       ? root.accentColor
                       : (root.isLightMode ? "#334155" : "#F8FAFC")
                opacity: (toggleRoot.neuroAmount > 0.05) ? (toggleRoot.checked ? 0.90 : (root.isLightMode ? 0.55 : 0.25)) : 0.90
                Behavior on opacity { NumberAnimation { duration: 160 } }
                Behavior on width { NumberAnimation { duration: 160 } }
            }
        }

        MouseArea {
            id: toggleMouse
            anchors.fill: parent
            hoverEnabled: true
            preventStealing: true
            cursorShape: toggleRoot.enabled ? Qt.PointingHandCursor : Qt.ForbiddenCursor
            onClicked: toggleRoot.toggled(!toggleRoot.checked)
        }

        GlassTooltip {
            text: toggleRoot.tooltip
            hovered: toggleMouse.containsMouse && !toggleMouse.pressed
        }
    }

    component GlassInput: GlassSurface {
        id: inputBox
        property string sourceText: ""
        property alias text: inputField.text
        property string placeholder: ""
        property bool secret: false
        property bool commitOnFocusLoss: false
        property bool _dirty: false
        signal edited(string value)
        signal acceptedValue(string value)

        onSourceTextChanged: {
            if (!inputField.activeFocus && inputField.text !== sourceText) {
                inputField.text = sourceText
                _dirty = false
            }
        }
        Component.onCompleted: {
            if (sourceText.length > 0 && inputField.text.length === 0) {
                inputField.text = sourceText
            }
        }

        height: 30
        radius: 9
        variant: "input"
        recessed: true
        active: inputField.activeFocus
        hovered: inputHover.hovered

        HoverHandler { id: inputHover }

        TextInput {
            id: inputField
            anchors.fill: parent
            anchors.leftMargin: 10
            anchors.rightMargin: 10
            verticalAlignment: TextInput.AlignVCenter
            color: root.textPrimary
            selectionColor: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.35)
            font.pixelSize: 12
            clip: true
            selectByMouse: true
            echoMode: inputBox.secret ? TextInput.Password : TextInput.Normal
            onActiveFocusChanged: {
                root.setKeyboardFocus(activeFocus)
                if (!activeFocus && inputBox.commitOnFocusLoss && inputBox._dirty) {
                    inputBox._dirty = false
                    inputBox.acceptedValue(text)
                }
            }
            onTextEdited: {
                inputBox._dirty = true
                inputBox.edited(text)
            }
            onAccepted: {
                inputBox._dirty = false
                focus = false
                inputBox.acceptedValue(text)
            }

            Text {
                anchors.fill: parent
                verticalAlignment: Text.AlignVCenter
                text: inputBox.placeholder
                color: root.textMuted
                font.pixelSize: 11
                visible: inputField.text.length === 0 && !inputField.activeFocus
                elide: Text.ElideRight
            }
        }
    }

    component ColorPickerButton: GlassSurface {
        id: cpBtn
        property string colorHex: "#e8c02e"
        property string tooltip: "Open color picker"
        property bool pickerActive: false
        signal triggered(var anchorItem)

        Layout.preferredWidth: 28
        Layout.preferredHeight: 28
        implicitWidth: 28
        implicitHeight: 28
        radius: 9
        variant: "button"
        active: pickerActive
        hovered: cpBtnMouse.containsMouse
        pressed: cpBtnMouse.pressed
        scale: cpBtnMouse.pressed ? 0.94 : 1.0
        Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }

        Rectangle {
            anchors.centerIn: parent
            width: 16
            height: 16
            radius: Math.min(5 * cpBtn.hostInnerRadiusScale, width / 2)
            color: (cpBtn.colorHex && cpBtn.colorHex.length === 7 && cpBtn.colorHex.charAt(0) === "#")
                   ? cpBtn.colorHex
                   : root.accentColor
            border.width: 1
            border.color: Qt.rgba(1.0, 1.0, 1.0, 0.42)
        }

        MouseArea {
            id: cpBtnMouse
            anchors.fill: parent
            hoverEnabled: true
            preventStealing: true
            cursorShape: Qt.PointingHandCursor
            onClicked: cpBtn.triggered(cpBtn)
        }

        GlassTooltip {
            text: cpBtn.tooltip
            hovered: cpBtnMouse.containsMouse && !cpBtnMouse.pressed && !cpBtn.pickerActive
        }
    }

    component ActionPill: GlassSurface {
        id: pillBtn
        property string label: "Save"
        property string iconName: ""
        property bool primary: false
        property bool compact: false
        property string tooltip: ""
        signal clicked()

        implicitWidth: pillRow.implicitWidth + (compact ? 14 : 20)
        implicitHeight: compact ? 26 : 29
        height: compact ? 26 : 29
        radius: height / 2
        scale: pillMouse.pressed ? 0.95 : 1.0
        variant: "pill"
        active: primary
        hovered: pillMouse.containsMouse
        pressed: pillMouse.pressed

        Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }

        RowLayout {
            id: pillRow
            anchors.centerIn: parent
            spacing: 5

            SvgIcon {
                name: pillBtn.iconName.length > 0 ? pillBtn.iconName : "check"
                size: pillBtn.compact ? 12 : 13
                tint: pillBtn.primary ? root.accentColor : root.textPrimary
                visible: pillBtn.iconName.length > 0
            }
            Text {
                text: pillBtn.label
                color: root.textPrimary
                font.pixelSize: pillBtn.compact ? 10 : 11
                font.weight: Font.DemiBold
                visible: pillBtn.label.length > 0
            }
        }

        MouseArea {
            id: pillMouse
            anchors.fill: parent
            hoverEnabled: true
            preventStealing: true
            cursorShape: Qt.PointingHandCursor
            onClicked: pillBtn.clicked()
        }

        GlassTooltip {
            text: pillBtn.tooltip
            hovered: pillMouse.containsMouse && !pillMouse.pressed
        }
    }

    // Unified fully draggable glass slider with preventStealing & animated thumb
    component GlassSlider: RowLayout {
        id: sliderRow
        property string label: ""
        property string iconName: ""
        property string tooltip: ""
        property real value: 0.0
        property real minValue: 0.0
        property real maxValue: 1.0
        property real step: 0.01
        property string valueText: ""
        property int labelWidth: 148
        property int valueWidth: 56
        property bool showStepButtons: true
        property bool enabledControl: true
        signal valueEdited(real newValue)

        property bool _dragging: false
        property real _liveValue: value
        readonly property real shownValue: _dragging ? _liveValue : value
        readonly property real ratio: {
            var span = Math.max(0.00001, maxValue - minValue)
            return Math.max(0.0, Math.min(1.0, (shownValue - minValue) / span))
        }

        function snapValue(raw) {
            var clamped = Math.max(minValue, Math.min(maxValue, raw))
            if (step > 0) {
                var steps = Math.round((clamped - minValue) / step)
                clamped = minValue + steps * step
                clamped = Math.max(minValue, Math.min(maxValue, clamped))
                // Avoid floating-point tails like 0.30000000000000004
                clamped = Math.round(clamped * 10000) / 10000
            }
            return clamped
        }

        Layout.fillWidth: true
        spacing: 8
        opacity: enabledControl ? 1.0 : 0.48
        Behavior on opacity { NumberAnimation { duration: 150 } }

        RowLayout {
            Layout.fillWidth: false
            Layout.preferredWidth: sliderRow.labelWidth
            Layout.minimumWidth: sliderRow.labelWidth
            Layout.maximumWidth: sliderRow.labelWidth
            spacing: 6
            visible: sliderRow.label.length > 0

            SvgIcon {
                name: sliderRow.iconName.length > 0 ? sliderRow.iconName : "volume"
                size: 14
                tint: root.textSecondary
                visible: sliderRow.iconName.length > 0
            }
            Text {
                Layout.fillWidth: true
                text: sliderRow.label
                color: root.textSecondary
                font.pixelSize: 11
                elide: Text.ElideRight

                HoverHandler {
                    id: sliderLabelHover
                }
                GlassTooltip {
                    text: sliderRow.tooltip
                    hovered: sliderLabelHover.hovered
                }
            }
        }

        Item {
            id: trackHitbox
            objectName: "glassSliderTrack"
            Layout.fillWidth: true
            Layout.minimumWidth: 260
            Layout.preferredHeight: 24
            height: 24

            // Track background (deeply carved recessed groove in Neumorphism / sleek track in Glassy)
            GlassSurface {
                id: trackBg
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width
                height: (trackBg.neuroAmount > 0.05) ? 10 : 6
                radius: height / 2
                variant: "input"
                recessed: true

                // Active accent bar nestled inside the carved channel
                Rectangle {
                    id: trackFill
                    anchors.verticalCenter: parent.verticalCenter
                    x: (trackBg.neuroAmount > 0.05) ? 2 : 0
                    height: Math.max(4, parent.height - ((trackBg.neuroAmount > 0.05) ? 4 : 0))
                    radius: Math.min((height / 2) * trackBg.hostInnerRadiusScale, height / 2)
                    width: Math.max(height, (parent.width - x * 2) * sliderRow.ratio)
                    color: root.accentColor
                    opacity: (trackBg.neuroAmount > 0.05) ? 0.86 : 1.0

                    Behavior on width {
                        enabled: !sliderRow._dragging
                        NumberAnimation { duration: 110; easing.type: Easing.OutCubic }
                    }
                }
            }

            // Soft accent hover halo
            Rectangle {
                id: thumbHalo
                width: sliderRow._dragging ? 24 : (sliderMouse.containsMouse ? 20 : 0)
                height: width
                radius: Math.min((width / 2) * thumbKnob.hostInnerRadiusScale, width / 2)
                anchors.centerIn: thumbKnob
                color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.20)
                Behavior on width { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
            }

            // Style-aware draggable thumb knob (sculpted raised neumorphic sphere vs crisp glass dot)
            GlassSurface {
                id: thumbKnob
                width: (thumbKnob.neuroAmount > 0.05)
                       ? (sliderRow._dragging ? 20 : (sliderMouse.containsMouse ? 19 : 17))
                       : (sliderRow._dragging ? 15 : (sliderMouse.containsMouse ? 14 : 12))
                height: width
                radius: width / 2
                anchors.verticalCenter: parent.verticalCenter
                x: Math.max(0, Math.min(parent.width - width, parent.width * sliderRow.ratio - width / 2))
                variant: "button"
                recessed: false
                hovered: sliderMouse.containsMouse
                pressed: sliderRow._dragging
                tintColor: (thumbKnob.neuroAmount > 0.05)
                           ? Qt.rgba(1.0, 1.0, 1.0, 0.14)
                           : Qt.rgba(1.0, 1.0, 1.0, 0.92)
                borderColorOverride: (thumbKnob.neuroAmount > 0.05) ? Qt.rgba(0, 0, 0, 0) : root.accentColor
                borderWidthOverride: (thumbKnob.neuroAmount > 0.05) ? 0.0 : 2.0

                Behavior on width { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                Behavior on x {
                    enabled: !sliderRow._dragging
                    NumberAnimation { duration: 110; easing.type: Easing.OutCubic }
                }

                // Tactile accent center pip in neumorphism / crisp white cap in classic glass
                Rectangle {
                    anchors.centerIn: parent
                    width: (thumbKnob.neuroAmount > 0.05) ? 6 : (parent.width - 4)
                    height: width
                    radius: Math.min((width / 2) * thumbKnob.hostInnerRadiusScale, width / 2)
                    color: (thumbKnob.neuroAmount > 0.05) ? root.accentColor : "#FFFFFF"
                    opacity: (thumbKnob.neuroAmount > 0.05) ? 0.92 : 0.95
                }
            }

            MouseArea {
                id: sliderMouse
                anchors.fill: parent
                enabled: sliderRow.enabledControl
                hoverEnabled: true
                preventStealing: true
                cursorShape: Qt.PointingHandCursor

                function commitFromMouse(mx) {
                    if (width <= 0) return
                    var r = Math.max(0.0, Math.min(1.0, mx / width))
                    var snapped = sliderRow.snapValue(sliderRow.minValue + r * (sliderRow.maxValue - sliderRow.minValue))
                    if (!sliderRow._dragging || Math.abs(snapped - sliderRow._liveValue) > 0.00001) {
                        sliderRow._liveValue = snapped
                        sliderRow.valueEdited(snapped)
                    }
                }

                onPressed: function(mouse) {
                    sliderRow._dragging = true
                    sliderRow._liveValue = sliderRow.value
                    commitFromMouse(mouse.x)
                }
                onPositionChanged: function(mouse) {
                    if (pressed) {
                        commitFromMouse(mouse.x)
                    }
                }
                onReleased: {
                    sliderRow._dragging = false
                }
                onCanceled: {
                    sliderRow._dragging = false
                }
            }
        }

        // Compact "-" step pill (style-aware GlassSurface)
        GlassSurface {
            visible: sliderRow.showStepButtons
            width: 24
            height: 24
            radius: 12
            scale: minusMouse.pressed ? 0.90 : 1.0
            variant: "button"
            hovered: minusMouse.containsMouse
            pressed: minusMouse.pressed
            Behavior on scale { NumberAnimation { duration: 80 } }

            Text {
                anchors.centerIn: parent
                text: "-"
                color: root.textPrimary
                font.pixelSize: 13
                font.weight: Font.Bold
            }
            MouseArea {
                id: minusMouse
                anchors.fill: parent
                enabled: sliderRow.enabledControl
                hoverEnabled: true
                preventStealing: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    var nv = sliderRow.snapValue(sliderRow.value - sliderRow.step)
                    sliderRow.valueEdited(nv)
                }
            }
        }

        Text {
            Layout.preferredWidth: sliderRow.valueWidth
            horizontalAlignment: Text.AlignHCenter
            text: sliderRow.valueText.length > 0 ? sliderRow.valueText : Number(sliderRow.shownValue).toFixed(2)
            color: root.textPrimary
            font.pixelSize: 11
            font.weight: Font.DemiBold
        }

        // Compact "+" step pill (style-aware GlassSurface)
        GlassSurface {
            visible: sliderRow.showStepButtons
            width: 24
            height: 24
            radius: 12
            scale: plusMouse.pressed ? 0.90 : 1.0
            variant: "button"
            hovered: plusMouse.containsMouse
            pressed: plusMouse.pressed
            Behavior on scale { NumberAnimation { duration: 80 } }

            Text {
                anchors.centerIn: parent
                text: "+"
                color: root.textPrimary
                font.pixelSize: 13
                font.weight: Font.Bold
            }
            MouseArea {
                id: plusMouse
                anchors.fill: parent
                enabled: sliderRow.enabledControl
                hoverEnabled: true
                preventStealing: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    var nv = sliderRow.snapValue(sliderRow.value + sliderRow.step)
                    sliderRow.valueEdited(nv)
                }
            }
        }
    }

    // Smooth cross-fade + subtle upward slide tab container
    component TabPage: Flickable {
        id: pageRoot
        property int tabIndex: 0
        readonly property bool isActive: root.currentTab === tabIndex

        anchors.fill: parent
        anchors.margins: 14
        contentWidth: width
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        enabled: isActive
        visible: opacity > 0.01
        opacity: isActive ? 1.0 : 0.0
        transform: Translate {
            y: pageRoot.isActive ? 0 : 10
            Behavior on y { NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }
        }
        Behavior on opacity { NumberAnimation { duration: 175; easing.type: Easing.OutCubic } }
    }

    // =========================================================================
    // Main Liquid-Glass Surface (Low Opacity to Showcase Blur & Refraction)
    // =========================================================================
    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "09_settings_hub"
        isCompact: false
        glassTint: root.isLightMode ? Qt.rgba(0.96, 0.98, 1.0, 0.08) : Qt.rgba(0.05, 0.06, 0.12, 0.14)
        primaryRect: Qt.rect(0, 0, width, height)

        RowLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 14

            // =================================================================
            // Left Monochrome SVG Navigation Rail
            // =================================================================
            GlassSurface {
                id: navRail
                Layout.preferredWidth: 192
                Layout.fillHeight: true
                radius: 18
                variant: "card"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8

                    // Brand Header (Draggable Window Handle)
                    Item {
                        id: navBrandHeader
                        Layout.fillWidth: true
                        height: 34

                        DragHandler {
                            target: null
                            onActiveChanged: {
                                if (active && typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.beginSystemMove()
                                }
                            }
                        }

                        RowLayout {
                            anchors.fill: parent
                            spacing: 9

                            GlassSurface {
                                width: 34
                                height: 34
                                radius: 11
                                variant: "button"
                                active: true

                                Image {
                                    anchors.centerIn: parent
                                    width: 24
                                    height: 24
                                    source: (typeof AppPaths !== "undefined" && AppPaths)
                                            ? ("file://" + AppPaths.brandingDir + "/shapeless_logo.svg")
                                            : "../../../assets/branding/shapeless_logo.svg"
                                    sourceSize: Qt.size(64, 64)
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    mipmap: true
                                }
                            }

                            ColumnLayout {
                                spacing: 0
                                Text {
                                    text: "Shapeless"
                                    color: root.textPrimary
                                    font.pixelSize: 14
                                    font.weight: Font.Bold
                                }
                                Text {
                                    text: "Settings Hub"
                                    color: root.textMuted
                                    font.pixelSize: 10
                                }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        height: 1
                        color: root.surfaceBorder
                    }

                    // Navigation Items with Sliding Accent Indicator
                    Item {
                        Layout.fillWidth: true
                        implicitHeight: root.navItems.length * 42

                        // Animated sliding pill highlight behind active item
                        GlassSurface {
                            id: activeNavHighlight
                            x: 0
                            y: root.currentTab * 42
                            width: parent.width
                            height: 38
                            radius: 11
                            variant: "pill"
                            active: true

                            Behavior on y { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }

                            Rectangle {
                                width: 3
                                height: 18
                                radius: 2
                                anchors.left: parent.left
                                anchors.leftMargin: 5
                                anchors.verticalCenter: parent.verticalCenter
                                color: root.accentColor
                            }
                        }

                        Column {
                            anchors.fill: parent
                            spacing: 4

                            Repeater {
                                model: root.navItems
                                delegate: GlassSurface {
                                    required property int index
                                    required property var modelData
                                    readonly property bool selected: root.currentTab === index

                                    width: parent.width
                                    height: 38
                                    radius: 11
                                    variant: "pill"
                                    hovered: !selected && navMouse.containsMouse
                                    opacityMultiplier: (!selected && navMouse.containsMouse) ? 0.85 : 0.0
                                    Behavior on opacityMultiplier { NumberAnimation { duration: 130 } }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 13
                                        anchors.rightMargin: 10
                                        spacing: 10

                                        SvgIcon {
                                            name: modelData.icon
                                            size: 16
                                            tint: selected ? root.accentColor : root.textSecondary
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.title
                                            color: selected ? root.textPrimary : root.textSecondary
                                            font.pixelSize: 12
                                            font.weight: selected ? Font.DemiBold : Font.Normal
                                            elide: Text.ElideRight
                                        }
                                        GlassSurface {
                                            visible: modelData.id === "ai_companion" && !root.aiEnabled
                                            radius: 6
                                            implicitWidth: navAiOffTxt.implicitWidth + 10
                                            implicitHeight: 16
                                            variant: "chip"
                                            Text {
                                                id: navAiOffTxt
                                                anchors.centerIn: parent
                                                text: "OFF"
                                                color: root.warnAmber
                                                font.pixelSize: 8
                                                font.weight: Font.Bold
                                            }
                                        }
                                    }

                                    MouseArea {
                                        id: navMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        preventStealing: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.currentTab = index
                                    }

                                    GlassTooltip {
                                        text: modelData.tip || modelData.title
                                        hovered: navMouse.containsMouse && !navMouse.pressed
                                        preferBelow: true
                                    }
                                }
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }

                    // Community & Support Links (Discord + Ko-fi)
                    GlassSurface {
                        Layout.fillWidth: true
                        implicitHeight: 32
                        Layout.preferredHeight: 32
                        height: 32
                        radius: 10
                        variant: "button"
                        hovered: discordMouse.containsMouse
                        pressed: discordMouse.pressed
                        tintColor: discordMouse.containsMouse
                                   ? Qt.rgba(0.345, 0.396, 0.949, 0.28)
                                   : Qt.rgba(0, 0, 0, 0)
                        scale: discordMouse.pressed ? 0.97 : 1.0
                        Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 9

                            SvgIcon {
                                name: "discord"
                                size: 15
                                tint: discordMouse.containsMouse ? "#A5B4FC" : root.textSecondary
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Discord"
                                color: discordMouse.containsMouse ? root.textPrimary : root.textSecondary
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }
                            SvgIcon {
                                name: "external_link"
                                size: 11
                                tint: root.textMuted
                                opacity: discordMouse.containsMouse ? 0.95 : 0.45
                            }
                        }

                        MouseArea {
                            id: discordMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.hasService) {
                                    SettingsService.openExternalUrl("https://discord.gg/RKnhFxPhMB")
                                } else {
                                    Qt.openUrlExternally("https://discord.gg/RKnhFxPhMB")
                                }
                            }
                        }

                        GlassTooltip {
                            text: "Join the Shapeless Discord community"
                            hovered: discordMouse.containsMouse && !discordMouse.pressed
                        }
                    }

                    GlassSurface {
                        Layout.fillWidth: true
                        implicitHeight: 32
                        Layout.preferredHeight: 32
                        height: 32
                        radius: 10
                        variant: "button"
                        hovered: kofiMouse.containsMouse
                        pressed: kofiMouse.pressed
                        tintColor: kofiMouse.containsMouse
                                   ? Qt.rgba(1.0, 0.369, 0.357, 0.28)
                                   : Qt.rgba(0, 0, 0, 0)
                        scale: kofiMouse.pressed ? 0.97 : 1.0
                        Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 9

                            SvgIcon {
                                name: "kofi"
                                size: 15
                                tint: kofiMouse.containsMouse ? "#FDA4AF" : root.textSecondary
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Ko-fi"
                                color: kofiMouse.containsMouse ? root.textPrimary : root.textSecondary
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }
                            SvgIcon {
                                name: "external_link"
                                size: 11
                                tint: root.textMuted
                                opacity: kofiMouse.containsMouse ? 0.95 : 0.45
                            }
                        }

                        MouseArea {
                            id: kofiMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.hasService) {
                                    SettingsService.openExternalUrl("https://ko-fi.com/rebta")
                                } else {
                                    Qt.openUrlExternally("https://ko-fi.com/rebta")
                                }
                            }
                        }

                        GlassTooltip {
                            text: "Support Shapeless on Ko-fi"
                            hovered: kofiMouse.containsMouse && !kofiMouse.pressed
                        }
                    }

                    // Subtle Animated Status Toast Pill
                    GlassSurface {
                        Layout.fillWidth: true
                        height: 26
                        radius: 9
                        variant: "input"
                        recessed: true
                        active: root.statusPulse > 0.2

                        Text {
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            verticalAlignment: Text.AlignVCenter
                            text: root.hasService ? SettingsService.statusMessage : "Ready"
                            color: root.statusPulse > 0.2 ? root.textPrimary : root.textMuted
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                    }

                    ActionPill {
                        Layout.fillWidth: true
                        label: "Save All"
                        iconName: "check"
                        primary: true
                        onClicked: {
                            if (root.hasService) {
                                SettingsService.saveAllConfig()
                            }
                        }
                    }
                }
            }

            // =================================================================
            // Right Content Area (Draggable Top Header + 6 Animated Tabs)
            // =================================================================
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 10

                // Top Header Bar (Title area is the window drag handle)
                RowLayout {
                    Layout.fillWidth: true
                    height: 36
                    spacing: 8

                    Item {
                        id: headerDragStrip
                        Layout.fillWidth: true
                        height: 34

                        DragHandler {
                            target: null
                            onActiveChanged: {
                                if (active && typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.beginSystemMove()
                                }
                            }
                        }

                        RowLayout {
                            anchors.fill: parent
                            spacing: 9

                            SvgIcon {
                                name: root.navItems[root.currentTab].icon
                                size: 18
                                tint: root.accentColor
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.navItems[root.currentTab].title
                                color: root.textPrimary
                                font.pixelSize: 16
                                font.weight: Font.Bold
                            }
                        }
                    }

                    ActionPill {
                        label: "Refresh"
                        iconName: "refresh"
                        tooltip: "Refresh system diagnostics and account status"
                        onClicked: {
                            if (root.hasService) {
                                SettingsService.refreshDiagnostics()
                                SettingsService.refreshAccountStatuses()
                            }
                        }
                    }

                    GlassSurface {
                        id: closeBtn
                        width: 29
                        height: 29
                        radius: 14.5
                        scale: closeMouse.pressed ? 0.92 : 1.0
                        variant: "button"
                        hovered: closeMouse.containsMouse
                        pressed: closeMouse.pressed
                        tintColor: closeMouse.containsMouse
                                   ? Qt.rgba(0.94, 0.27, 0.27, 0.55)
                                   : Qt.rgba(0, 0, 0, 0)
                        Behavior on scale { NumberAnimation { duration: 90 } }

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: 13
                            tint: root.textPrimary
                        }

                        MouseArea {
                            id: closeMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.hasService) {
                                    SettingsService.closeHub()
                                }
                            }
                        }

                        GlassTooltip {
                            text: "Close Settings Hub"
                            hovered: closeMouse.containsMouse && !closeMouse.pressed
                            preferBelow: true
                        }
                    }
                }

                // Style-Aware Tab Content Container (outer GlassSurface unclipped so dual shadows breathe)
                GlassSurface {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    radius: 18
                    variant: "card"

                    Item {
                        anchors.fill: parent
                        clip: true

                    // ---------------------------------------------------------
                    // TAB 0: Appearance (4 Generic Styles + Saved Presets + Neuromorphic Edges)
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 0
                        contentHeight: tab0Col.implicitHeight

                        ColumnLayout {
                            id: tab0Col
                            width: parent.width
                            spacing: 10

                            readonly property string activeStyleId: root.hasService ? SettingsService.uiStyle : "glassy"
                            readonly property bool isGlassy: activeStyleId === "glassy"
                            readonly property bool isMatteFrost: activeStyleId === "matte_frost"
                            readonly property bool isObsidian: activeStyleId === "obsidian_flat"
                            readonly property bool isTactile: activeStyleId === "tactile_soft"

                            // General Visual Style Selector Card (Dropdown -> Dedicated Per-Style Settings)
                            GlassSurface {
                                id: styleSelectorCard
                                property bool dropdownOpen: false
                                readonly property string activeStyleId: tab0Col.activeStyleId
                                readonly property var styleList: (root.hasService && SettingsService.availableUiStyles)
                                                                 ? SettingsService.availableUiStyles
                                                                 : [
                                                                     { id: "glassy", name: "Glassy", description: "Liquid refractive glass with optical blur, Snell edge bevel, and optional soft neuromorphic edges" },
                                                                     { id: "matte_frost", name: "Matte Frost", description: "Fluent / macOS acrylic frosted glass with diffused blur and subtle micro-grain" },
                                                                     { id: "obsidian_flat", name: "Obsidian Flat", description: "Linear / Raycast OLED minimal surface with deep charcoal fill and crisp borders" },
                                                                     { id: "tactile_soft", name: "Tactile Soft", description: "Modern neuromorphic bento-ceramic surfaces with dual bevel lighting" }
                                                                   ]
                                readonly property var activeStyleObj: {
                                    for (var i = 0; i < styleList.length; i++) {
                                        if (String(styleList[i].id) === activeStyleId) return styleList[i]
                                    }
                                    return styleList[0]
                                }

                                Layout.fillWidth: true
                                implicitHeight: styleCardCol.implicitHeight + 22
                                radius: 14
                                variant: "card"
                                active: styleSelectorCard.dropdownOpen

                                ColumnLayout {
                                    id: styleCardCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2
                                            RowLayout {
                                                spacing: 8
                                                Text {
                                                    text: "General Style"
                                                    color: root.textPrimary
                                                    font.pixelSize: 13
                                                    font.weight: Font.Bold
                                                }
                                                GlassSurface {
                                                    radius: 6
                                                    variant: "chip"
                                                    implicitWidth: savedBadgeLbl.implicitWidth + 10
                                                    implicitHeight: 16
                                                    Text {
                                                        id: savedBadgeLbl
                                                        anchors.centerIn: parent
                                                        text: "Auto-saved per style"
                                                        color: root.textMuted
                                                        font.pixelSize: 9
                                                    }
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(styleSelectorCard.activeStyleObj.description || "Choose the active visual engine for Shapeless")
                                                color: root.textMuted
                                                font.pixelSize: 10
                                                wrapMode: Text.WordWrap
                                            }
                                        }

                                        // Style Dropdown Button
                                        GlassSurface {
                                            id: styleDropdownBtn
                                            Layout.preferredWidth: 174
                                            Layout.preferredHeight: 32
                                            radius: 10
                                            variant: "button"
                                            active: styleSelectorCard.dropdownOpen
                                            hovered: styleDropMouse.containsMouse
                                            pressed: styleDropMouse.pressed

                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 10
                                                anchors.rightMargin: 10
                                                spacing: 6

                                                SvgIcon {
                                                    name: "sparkle"
                                                    size: 13
                                                    tint: root.accentColor
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: String(styleSelectorCard.activeStyleObj.name || "Glassy")
                                                    color: root.textPrimary
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                    elide: Text.ElideRight
                                                }
                                                SvgIcon {
                                                    name: styleSelectorCard.dropdownOpen ? "chevron_up" : "chevron_down"
                                                    size: 12
                                                    tint: root.textSecondary
                                                }
                                            }

                                            MouseArea {
                                                id: styleDropMouse
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: styleSelectorCard.dropdownOpen = !styleSelectorCard.dropdownOpen
                                            }
                                            GlassTooltip {
                                                text: "Switch visual style preset (each preset saves its own tuning)"
                                                hovered: styleDropMouse.containsMouse && !styleDropMouse.pressed
                                                preferBelow: true
                                            }
                                        }
                                    }

                                    // Expandable Style Options List
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        visible: styleSelectorCard.dropdownOpen
                                        spacing: 4

                                        Rectangle {
                                            Layout.fillWidth: true
                                            height: 1
                                            color: root.surfaceBorder
                                        }

                                        Repeater {
                                            model: styleSelectorCard.styleList

                                            GlassSurface {
                                                required property var modelData
                                                readonly property bool isCurrent: String(modelData.id) === styleSelectorCard.activeStyleId
                                                Layout.fillWidth: true
                                                height: 38
                                                radius: 9
                                                variant: isCurrent ? "pill" : "chip"
                                                active: isCurrent
                                                hovered: optMouse.containsMouse
                                                pressed: optMouse.pressed

                                                RowLayout {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 10
                                                    anchors.rightMargin: 10
                                                    spacing: 8

                                                    SvgIcon {
                                                        name: isCurrent ? "check" : "sparkle"
                                                        size: 13
                                                        tint: isCurrent ? root.accentColor : root.textMuted
                                                    }
                                                    ColumnLayout {
                                                        Layout.fillWidth: true
                                                        spacing: 0
                                                        Text {
                                                            text: String(modelData.name || "")
                                                            color: root.textPrimary
                                                            font.pixelSize: 11
                                                            font.weight: Font.DemiBold
                                                        }
                                                        Text {
                                                            Layout.fillWidth: true
                                                            text: String(modelData.description || "")
                                                            color: root.textMuted
                                                            font.pixelSize: 9
                                                            elide: Text.ElideRight
                                                        }
                                                    }
                                                }

                                                MouseArea {
                                                    id: optMouse
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: {
                                                        if (root.hasService) {
                                                            SettingsService.setAppearanceParam("ui_style", String(modelData.id))
                                                        }
                                                        styleSelectorCard.dropdownOpen = false
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Dedicated Per-Style Settings Card (adapts cleanly to active preset)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: opticalCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: opticalCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 9

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        SvgIcon {
                                            name: "sparkle"
                                            size: 13
                                            tint: root.accentColor
                                        }
                                        Text {
                                            text: String(styleSelectorCard.activeStyleObj.name || "Glassy") + " Style Settings"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.Bold
                                        }
                                        Item { Layout.fillWidth: true }
                                        Text {
                                            text: (tab0Col.isObsidian || tab0Col.isTactile)
                                                  ? "Zero-Blur GPU Fast Path"
                                                  : ((root.hasService && SettingsService.glassRenderMode === "prerendered")
                                                     ? "Single Pre-render"
                                                     : ((root.hasService && SettingsService.kwinGlassActive)
                                                        ? "KWin Native (0-Frame 144Hz)"
                                                        : "Dynamic Live"))
                                            color: ((tab0Col.isObsidian || tab0Col.isTactile) || (root.hasService && SettingsService.kwinGlassActive && SettingsService.glassRenderMode !== "prerendered"))
                                                   ? root.okGreen
                                                   : root.accentColor
                                            font.pixelSize: 10
                                            font.weight: Font.DemiBold
                                        }
                                    }

                                    // Dynamic Live vs. Pre-rendered Glass Backdrop Toggle (Glassy & Matte Frost)
                                    RowLayout {
                                        visible: tab0Col.isGlassy || tab0Col.isMatteFrost
                                        Layout.fillWidth: true
                                        spacing: 6
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            spacing: 1
                                            Text {
                                                text: "Backdrop Rendering"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Real-time compositor backdrop over moving windows, or single capture on show"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                                elide: Text.ElideRight
                                            }
                                        }
                                        ActionPill {
                                            label: "Pre-rendered"
                                            iconName: "lock_vault"
                                            compact: true
                                            tooltip: "Capture backdrop once when opening a widget (lowest GPU/CPU overhead)"
                                            primary: root.hasService && SettingsService.glassRenderMode === "prerendered"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAppearanceParam("glass_render_mode", "prerendered")
                                            }
                                        }
                                        ActionPill {
                                            label: "Dynamic Live"
                                            iconName: "refresh"
                                            compact: true
                                            tooltip: "Continuously sample windows moving, scrolling, or dragging beneath widgets"
                                            primary: !root.hasService || SettingsService.glassRenderMode !== "prerendered"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAppearanceParam("glass_render_mode", "dynamic")
                                            }
                                        }
                                    }

                                    // Surface Base Color Swatches & Opacity (Matte Frost, Obsidian Flat, Tactile Soft)
                                    ColumnLayout {
                                        visible: !tab0Col.isGlassy
                                        Layout.fillWidth: true
                                        spacing: 7

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                text: "Surface Tone:"
                                                color: root.textSecondary
                                                font.pixelSize: 11
                                                Layout.preferredWidth: 92
                                            }

                                            Repeater {
                                                model: tab0Col.isObsidian
                                                       ? ["#0d1017", "#11131a", "#0b1416", "#16121b", "#141414"]
                                                       : (tab0Col.isTactile
                                                          ? ["#2b2e35", "#2f343f", "#273236", "#322d38", "#35312c"]
                                                          : ["#171e29", "#1e2433", "#152528", "#231c2e", "#1e2024"])
                                                delegate: Rectangle {
                                                    required property string modelData
                                                    readonly property bool chosen: root.hasService && SettingsService.surfaceColorHex.toLowerCase() === modelData.toLowerCase()
                                                    width: 22
                                                    height: 22
                                                    radius: 7
                                                    color: modelData
                                                    border.width: chosen ? 2 : 1
                                                    border.color: chosen ? root.accentColor : Qt.rgba(1, 1, 1, 0.25)

                                                    MouseArea {
                                                        anchors.fill: parent
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: {
                                                            if (root.hasService) SettingsService.setAppearanceParam("surface_color_hex", modelData)
                                                        }
                                                    }
                                                }
                                            }

                                            GlassInput {
                                                id: surfaceHexInput
                                                Layout.preferredWidth: 88
                                                placeholder: "#171e29"
                                                sourceText: root.hasService ? SettingsService.surfaceColorHex : "#171e29"
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) {
                                                    if (root.hasService) SettingsService.setAppearanceParam("surface_color_hex", v)
                                                }
                                            }

                                            ColorPickerButton {
                                                colorHex: root.hasService ? SettingsService.surfaceColorHex : "#171e29"
                                                tooltip: "Pick custom surface color"
                                                pickerActive: colorPickerOverlay.open && colorPickerOverlay.targetKey === "surface_color_hex"
                                                onTriggered: function(anchorItem) {
                                                    colorPickerOverlay.toggleFor(
                                                        "surface_color_hex",
                                                        "Surface Color",
                                                        root.hasService ? SettingsService.surfaceColorHex : "#171e29",
                                                        anchorItem,
                                                        [
                                                            "#0d1017", "#141c28", "#171e29", "#1e2433", "#2b2e35", "#353945",
                                                            "#e6ebf2", "#eef2f8", "#f2efe9", "#e2e8f0", "#dce6e2", "#ece6f0"
                                                        ]
                                                    )
                                                }
                                            }
                                            Item { Layout.fillWidth: true }
                                        }

                                        GlassSlider {
                                            label: "Surface Opacity"
                                            minValue: tab0Col.isMatteFrost ? 0.15 : 0.65
                                            maxValue: tab0Col.isMatteFrost ? 0.85 : 1.0
                                            step: 0.02
                                            value: root.hasService ? SettingsService.surfaceOpacity : 0.46
                                            valueText: Math.round(shownValue * 100) + "%"
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("surface_opacity", v)
                                            }
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        height: 1
                                        color: root.surfaceBorder
                                    }

                                    // Media Widget Tint Controls (applies across styles)
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            spacing: 1
                                            Text {
                                                text: "Media Widget Tint"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Follow KDE accent or tint media surface from album art"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                                elide: Text.ElideRight
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "KDE Accent"
                                            iconName: "sparkle"
                                            compact: true
                                            tooltip: "Use your KDE desktop accent on the Music Player"
                                            primary: !root.hasService || SettingsService.musicColorMode !== "album"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setMusicColorMode("kde")
                                            }
                                        }
                                        ActionPill {
                                            label: "Album Art"
                                            iconName: "headphones"
                                            compact: true
                                            tooltip: "Extract colors from the current song's cover art"
                                            primary: root.hasService && SettingsService.musicColorMode === "album"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setMusicColorMode("album")
                                            }
                                        }
                                    }

                                    GlassSlider {
                                        label: "Media Tint"
                                        minValue: 0.0
                                        maxValue: 1.0
                                        step: 0.02
                                        value: root.hasService ? SettingsService.mediaTintIntensity : 0.42
                                        valueText: Math.round(shownValue * 100) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("media_tint_intensity", v)
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        height: 1
                                        color: root.surfaceBorder
                                    }

                                    // Glassy Optical Parameters + Separate Saved Dark/Light Glass Toggle
                                    RowLayout {
                                        visible: tab0Col.isGlassy
                                        Layout.fillWidth: true
                                        spacing: 8

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            Text {
                                                text: "Glass Profile (Dark / Light)"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            Text {
                                                text: "Saves separate gain, contrast & blur tuning for Dark Glass and Light Glass"
                                                color: root.textMuted
                                                font.pixelSize: 9
                                                elide: Text.ElideRight
                                                Layout.fillWidth: true
                                            }
                                        }

                                        Row {
                                            spacing: 5
                                            readonly property bool isLightGlass: root.hasService && Boolean(SettingsService.glassLightMode)

                                            ActionPill {
                                                label: "Dark Glass"
                                                compact: true
                                                primary: !parent.isLightGlass
                                                tooltip: "Darkened, high-contrast saturated glass (saves independently)"
                                                onClicked: {
                                                    if (root.hasService) SettingsService.setAppearanceParam("glass_light_mode", false)
                                                }
                                            }
                                            ActionPill {
                                                label: "Light Glass"
                                                compact: true
                                                primary: parent.isLightGlass
                                                tooltip: "Lightened, low-contrast luminous glass with dark ink text (saves independently)"
                                                onClicked: {
                                                    if (root.hasService) SettingsService.setAppearanceParam("glass_light_mode", true)
                                                }
                                            }
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isGlassy
                                        label: "Glass Gain"
                                        tooltip: "Below 100% darkens glass; above 100% lightens toward bright frosted crystal"
                                        minValue: 0.1
                                        maxValue: 2.0
                                        step: 0.05
                                        value: root.hasService ? SettingsService.glassGain : 0.65
                                        valueText: Math.round(shownValue * 100) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("glass_gain", v)
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isGlassy || tab0Col.isMatteFrost
                                        label: "Background Blur"
                                        minValue: 0.0
                                        maxValue: 1.0
                                        step: 0.01
                                        value: root.hasService ? SettingsService.bgBlur : 0.12
                                        valueText: Math.round(shownValue * 100) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("bg_blur", v)
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isGlassy
                                        label: "Edge Blur"
                                        tooltip: "Softens optical edge refraction around widget borders"
                                        minValue: 0.0
                                        maxValue: 1.0
                                        step: 0.01
                                        value: root.hasService ? SettingsService.edgeBlur : 0.215
                                        valueText: Math.round(shownValue * 100) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("edge_blur", v)
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isMatteFrost
                                        label: "Frost Micro-Grain"
                                        tooltip: "Subtle acrylic noise texture over the frosted surface"
                                        minValue: 0.0
                                        maxValue: 0.15
                                        step: 0.005
                                        value: root.hasService ? SettingsService.grainStrength : 0.035
                                        valueText: Math.round(shownValue * 1000 / 1.5) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("grain_strength", v)
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isGlassy
                                        label: "Color Saturation"
                                        minValue: 0.5
                                        maxValue: 2.5
                                        step: 0.05
                                        value: root.hasService ? SettingsService.saturation : 1.40
                                        valueText: Number(shownValue).toFixed(2) + "x"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("saturation", v)
                                        }
                                    }

                                    GlassSlider {
                                        visible: tab0Col.isGlassy
                                        label: "Contrast"
                                        minValue: 0.25
                                        maxValue: 2.0
                                        step: 0.05
                                        value: root.hasService ? SettingsService.contrast : 1.15
                                        valueText: Number(shownValue).toFixed(2) + "x"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("contrast", v)
                                        }
                                    }

                                    // Soft / Neuromorphic Edge Toggle & Intensity (Glassy & Matte Frost; Intensity direct for Tactile Soft)
                                    ColumnLayout {
                                        visible: tab0Col.isGlassy || tab0Col.isMatteFrost || tab0Col.isTactile
                                        Layout.fillWidth: true
                                        spacing: 7

                                        RowLayout {
                                            visible: tab0Col.isGlassy || tab0Col.isMatteFrost
                                            Layout.fillWidth: true
                                            spacing: 8

                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 1
                                                Text {
                                                    text: "Soft Neumorphic Edges"
                                                    color: root.textPrimary
                                                    font.pixelSize: 12
                                                    font.weight: Font.DemiBold
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: "Borderless soft UI depth with smooth dual Gaussian shadows across controls"
                                                    color: root.textMuted
                                                    font.pixelSize: 10
                                                    elide: Text.ElideRight
                                                }
                                            }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.neuroEdgeEnabled : false
                                                tooltip: "Remove hard outlines and apply smooth dual Gaussian neumorphic shadows"
                                                onToggled: function(v) {
                                                    if (root.hasService) SettingsService.setAppearanceParam("neuro_edge_enabled", v)
                                                }
                                            }
                                        }

                                        GlassSlider {
                                            visible: tab0Col.isTactile || (root.hasService && SettingsService.neuroEdgeEnabled)
                                            label: "Neumorphic Depth"
                                            tooltip: "Controls soft dual Gaussian shadow depth, outer edge softness, and carved inset relief"
                                            minValue: tab0Col.isTactile ? 0.20 : 0.05
                                            maxValue: 1.0
                                            step: 0.02
                                            value: root.hasService ? SettingsService.neuroEdgeIntensity : 0.55
                                            valueText: Math.round(shownValue * 100) + "%"
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("neuro_edge_intensity", v)
                                            }
                                        }

                                        GlassSlider {
                                            visible: tab0Col.isTactile || (root.hasService && SettingsService.neuroEdgeEnabled)
                                            label: "Panel Tone"
                                            tooltip: "Darken (-50%) or lighten (+50%) the neumorphised panel for readability over any wallpaper"
                                            minValue: -0.50
                                            maxValue: 0.50
                                            step: 0.01
                                            value: root.hasService ? SettingsService.neuroPanelTone : 0.0
                                            valueText: {
                                                var pct = Math.round(shownValue * 100)
                                                return (pct > 0 ? "+" : "") + pct + "%"
                                            }
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("neuro_panel_tone", v)
                                            }
                                        }

                                        GlassSlider {
                                            visible: tab0Col.isTactile || (root.hasService && SettingsService.neuroEdgeEnabled)
                                            label: "Light & Shadow"
                                            tooltip: "Strengthen or soften the neumorphic top-left highlight and bottom-right drop shadow"
                                            minValue: 0.20
                                            maxValue: 2.00
                                            step: 0.05
                                            value: root.hasService ? SettingsService.neuroShadowStrength : 1.0
                                            valueText: Math.round(shownValue * 100) + "%"
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("neuro_shadow_strength", v)
                                            }
                                        }
                                    }

                                    // Universal Geometry & Scale Controls (applicable to every style)
                                    GlassSlider {
                                        label: "Corner Radius"
                                        tooltip: "Outer widget window corner radius (0 px = sharp square corners)"
                                        minValue: 0
                                        maxValue: 40
                                        step: 1
                                        value: root.hasService ? SettingsService.wallpaperRadiusPx : 25
                                        valueText: Math.round(shownValue) + " px"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAppearanceParam("wallpaper_radius_px", Math.round(v))
                                        }
                                    }

                                    // Inner Panel Rounding Factor (Auto tracks outer Corner Radius -> 0 px outer squares all inner panels)
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        GlassSlider {
                                            Layout.fillWidth: true
                                            label: "Inner Rounding"
                                            tooltip: "Rounding factor for inner cards, buttons, pills, and controls. Auto scales with Corner Radius (0 px = sharp square)."
                                            minValue: 0.0
                                            maxValue: 1.5
                                            step: 0.05
                                            valueWidth: 68
                                            value: root.hasService
                                                   ? (SettingsService.innerRadiusScale < 0
                                                      ? SettingsService.effectiveInnerRadiusScale
                                                      : SettingsService.innerRadiusScale)
                                                   : 1.0
                                            valueText: (!_dragging && (!root.hasService || SettingsService.innerRadiusScale < 0))
                                                       ? ("Auto " + Math.round(shownValue * 100) + "%")
                                                       : (Math.round(shownValue * 100) + "%")
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("inner_radius_scale", v)
                                            }
                                        }

                                        ActionPill {
                                            label: "Auto"
                                            compact: true
                                            tooltip: "Automatically link inner panel rounding to the outer Corner Radius"
                                            primary: !root.hasService || SettingsService.innerRadiusScale < 0
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAppearanceParam("inner_radius_scale", -1.0)
                                            }
                                        }
                                    }

                                    // UI Scale with explicit Auto mode (no dead-zone jump!)
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        GlassSlider {
                                            Layout.fillWidth: true
                                            label: "UI Scale"
                                            minValue: 0.75
                                            maxValue: 1.25
                                            step: 0.05
                                            value: (root.hasService && SettingsService.scaleFactorOverride > 0)
                                                   ? SettingsService.scaleFactorOverride
                                                   : 1.0
                                            valueText: (root.hasService && SettingsService.scaleFactorOverride <= 0)
                                                       ? "Auto"
                                                       : (Math.round(shownValue * 100) + "%")
                                            onValueEdited: function(v) {
                                                if (root.hasService) SettingsService.setAppearanceParam("scale_factor_override", v)
                                            }
                                        }

                                        ActionPill {
                                            label: "Auto"
                                            compact: true
                                            primary: !root.hasService || SettingsService.scaleFactorOverride <= 0
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAppearanceParam("scale_factor_override", 0.0)
                                            }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Reset " + String(styleSelectorCard.activeStyleObj.name || "Style")
                                            iconName: "reset"
                                            tooltip: "Reset only the currently selected style preset to defaults"
                                            onClicked: {
                                                if (root.hasService) SettingsService.resetAppearanceDefaults()
                                            }
                                        }
                                    }
                                }
                            }

                            // Accent & Live Glass/Style Chat Preview Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: bubblePreviewCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: bubblePreviewCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 9

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text {
                                            text: "Accent Color & Live Style Preview"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Item { Layout.fillWidth: true }
                                        Rectangle {
                                            width: 12
                                            height: 12
                                            radius: Math.min(6 * root.innerRadiusScale, 6)
                                            color: root.hasService ? SettingsService.previewAccentHex : "#e8c02e"
                                            border.width: 1
                                            border.color: Qt.rgba(1, 1, 1, 0.35)
                                        }
                                        Text {
                                            text: root.hasService ? SettingsService.previewAccentHex : "#e8c02e"
                                            color: root.textMuted
                                            font.pixelSize: 11
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10

                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 46
                                            radius: 13
                                            variant: "bubble_user"
                                            tintColor: root.hasService ? SettingsService.previewAccentHex : "#e8c02e"

                                            ColumnLayout {
                                                anchors.fill: parent
                                                anchors.margins: 8
                                                spacing: 1
                                                Text {
                                                    text: "You"
                                                    color: root.textPrimary
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                }
                                                Text {
                                                    text: "Tinted dynamically from your accent"
                                                    color: root.textSecondary
                                                    font.pixelSize: 10
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }

                                        GlassSurface {
                                            Layout.fillWidth: true
                                            height: 46
                                            radius: 13
                                            variant: "bubble_ai"

                                            ColumnLayout {
                                                anchors.fill: parent
                                                anchors.margins: 8
                                                spacing: 1
                                                Text {
                                                    text: "AI Companion"
                                                    color: root.textPrimary
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                }
                                                Text {
                                                    text: "Matches active style & soft edges"
                                                    color: root.textSecondary
                                                    font.pixelSize: 10
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            text: "Custom Accent:"
                                            color: root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        GlassInput {
                                            id: accentHexInput
                                            Layout.preferredWidth: 112
                                            placeholder: "#e8c02e"
                                            sourceText: root.hasService ? SettingsService.accentOverrideHex : ""
                                            commitOnFocusLoss: true
                                            onAcceptedValue: function(v) {
                                                if (root.hasService) SettingsService.previewBubbleColors(v)
                                            }
                                        }
                                        ColorPickerButton {
                                            colorHex: (root.hasService && SettingsService.accentOverrideHex.length === 7)
                                                      ? SettingsService.accentOverrideHex
                                                      : (root.hasService ? SettingsService.previewAccentHex : "#e8c02e")
                                            tooltip: "Pick custom accent color"
                                            pickerActive: colorPickerOverlay.open && colorPickerOverlay.targetKey === "accent_override_hex"
                                            onTriggered: function(anchorItem) {
                                                var curHex = (root.hasService && SettingsService.accentOverrideHex.length === 7)
                                                             ? SettingsService.accentOverrideHex
                                                             : (root.hasService ? SettingsService.previewAccentHex : "#e8c02e")
                                                colorPickerOverlay.toggleFor(
                                                    "accent_override_hex",
                                                    "Accent Color",
                                                    curHex,
                                                    anchorItem,
                                                    [
                                                        "#e8c02e", "#f59e0b", "#fb923c", "#ef4444", "#fb7185", "#ec4899",
                                                        "#a78bfa", "#818cf8", "#38bdf8", "#2dd4bf", "#34d399", "#e2e8f0"
                                                    ]
                                                )
                                            }
                                        }
                                        ActionPill {
                                            label: "Gold"
                                            iconName: "sparkle"
                                            compact: true
                                            onClicked: {
                                                accentHexInput.text = "#e8c02e"
                                                if (root.hasService) SettingsService.previewBubbleColors("#e8c02e")
                                            }
                                        }
                                        ActionPill {
                                            label: "KDE Auto"
                                            iconName: "refresh"
                                            compact: true
                                            primary: !root.hasService || SettingsService.accentOverrideHex.length === 0
                                            onClicked: {
                                                accentHexInput.text = ""
                                                if (root.hasService) SettingsService.previewBubbleColors("")
                                            }
                                        }
                                    }
                                }
                            }

                            // Custom Themes Studio (Tier A resource themes & Tier B custom shader/chrome packs)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: customThemeCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: customThemeCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Custom Themes & Theme Packs"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Text {
                                            text: (root.hasService ? SettingsService.customThemes.length : 0) + " saved"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        GlassInput {
                                            id: newThemeNameInput
                                            Layout.fillWidth: true
                                            placeholder: "Save current style as custom theme name..."
                                        }
                                        ActionPill {
                                            label: "Save Theme"
                                            iconName: "check"
                                            compact: true
                                            primary: newThemeNameInput.text.length > 0
                                            onClicked: {
                                                if (root.hasService && newThemeNameInput.text.length > 0) {
                                                    SettingsService.saveCurrentAsCustomTheme(newThemeNameInput.text, "")
                                                    newThemeNameInput.text = ""
                                                }
                                            }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        GlassInput {
                                            id: importThemePathInput
                                            Layout.fillWidth: true
                                            placeholder: "Import .shapeless-theme or .shapeless-theme-pack path..."
                                        }
                                        ActionPill {
                                            label: "Import"
                                            iconName: "expand_drawer"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService && importThemePathInput.text.length > 0) {
                                                    SettingsService.importCustomTheme(importThemePathInput.text, true)
                                                    importThemePathInput.text = ""
                                                }
                                            }
                                        }
                                    }

                                    Repeater {
                                        model: root.hasService ? SettingsService.customThemes : []
                                        delegate: RowLayout {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            spacing: 6
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.name) + " (" + String(modelData.kind) + " / " + String(modelData.base_style) + ")"
                                                color: (root.hasService && SettingsService.activeCustomThemeId === String(modelData.id))
                                                       ? root.accentColor : root.textSecondary
                                                font.pixelSize: 11
                                                elide: Text.ElideRight
                                            }
                                            ActionPill {
                                                label: "Apply"
                                                compact: true
                                                primary: root.hasService && SettingsService.activeCustomThemeId === String(modelData.id)
                                                onClicked: { if (root.hasService) SettingsService.applyCustomTheme(String(modelData.id)) }
                                            }
                                            ActionPill {
                                                label: "Export"
                                                compact: true
                                                onClicked: { if (root.hasService) SettingsService.exportCustomTheme(String(modelData.id)) }
                                            }
                                            ActionPill {
                                                label: "Delete"
                                                compact: true
                                                onClicked: { if (root.hasService) SettingsService.deleteCustomTheme(String(modelData.id)) }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 1: Modular Widgets Studio (Searchable Catalog + Multi-Screen Drag & Drop Map)
                    // ---------------------------------------------------------
                    Item {
                        id: widgetsStudioRoot
                        readonly property bool isActive: root.currentTab === 1

                        anchors.fill: parent
                        anchors.margins: 12
                        enabled: isActive
                        visible: opacity > 0.01
                        opacity: isActive ? 1.0 : 0.0
                        transform: Translate {
                            y: widgetsStudioRoot.isActive ? 0 : 10
                            Behavior on y { NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }
                        }
                        Behavior on opacity { NumberAnimation { duration: 175; easing.type: Easing.OutCubic } }

                        property string searchQuery: ""
                        property string statusFilter: "all" // "all" | "active" | "disabled"
                        property string expandedWidgetId: ""
                        property string selectedScreenKey: "" // "" = Main monitor, or exact QScreen name

                        // Live drag-and-drop state across Catalog, Monitor Tabs, and 9-Zone Monitor Map
                        property bool isDragging: false
                        property string draggingWidgetId: ""
                        property string draggingWidgetName: ""
                        property string draggingWidgetIcon: "sparkle"
                        property string draggingSourceZone: ""
                        property string draggingSourceScreen: ""
                        property real dragGhostX: 0
                        property real dragGhostY: 0
                        property string hoveredDropZone: ""

                        readonly property var allWidgets: root.hasService ? SettingsService.widgetsList : []
                        readonly property var zoneGroupsMap: root.hasService ? (SettingsService.zoneGroups || ({})) : ({})
                        readonly property var screenDefs: (root.hasService && SettingsService.availableScreens && SettingsService.availableScreens.length > 0)
                            ? SettingsService.availableScreens
                            : [
                                { key: "", name: "Primary", short_label: "Main", label: "Main (2560x1440)", width: 2560, height: 1440, is_main: true }
                              ]
                        readonly property var activeScreenObj: {
                            var list = screenDefs || []
                            for (var i = 0; i < list.length; i++) {
                                if (String(list[i].key || "") === selectedScreenKey) {
                                    return list[i]
                                }
                            }
                            return list.length > 0 ? list[0] : { key: "", name: "Primary", short_label: "Main", label: "Main (2560x1440)", width: 2560, height: 1440, is_main: true }
                        }
                        readonly property real selectedScreenAspect: {
                            var s = activeScreenObj
                            var sw = Math.max(1, Number(s.width || 2560))
                            var sh = Math.max(1, Number(s.height || 1440))
                            return Math.max(1.28, Math.min(1.95, sw / sh))
                        }

                        readonly property var anchorZoneDefs: (root.hasService && SettingsService.anchorZones)
                            ? SettingsService.anchorZones
                            : [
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

                        readonly property var filteredWidgets: {
                            var src = allWidgets || []
                            var q = searchQuery.trim().toLowerCase()
                            var f = statusFilter
                            var res = []
                            for (var i = 0; i < src.length; i++) {
                                var w = src[i]
                                var isOn = Boolean(w.widget_enabled)
                                if (f === "active" && !isOn) continue
                                if (f === "disabled" && isOn) continue
                                if (q.length > 0) {
                                    var hay = (
                                        String(w.display_name || "") + " " +
                                        String(w.description || "") + " " +
                                        String(w.anchor_label || "") + " " +
                                        String(w.screen_label || "") + " " +
                                        String(w.widget_id || "")
                                    ).toLowerCase()
                                    if (hay.indexOf(q) < 0) continue
                                }
                                res.push(w)
                            }
                            return res
                        }

                        function widgetsOnScreenCount(scrKey) {
                            var src = allWidgets || []
                            var c = 0
                            var k = String(scrKey || "")
                            for (var i = 0; i < src.length; i++) {
                                if (String(src[i].screen || "") === k) c++
                            }
                            return c
                        }

                        function widgetsInZone(zoneId, scrKey) {
                            var src = allWidgets || []
                            var targetScr = (scrKey !== undefined) ? String(scrKey || "") : selectedScreenKey
                            var out = []
                            for (var i = 0; i < src.length; i++) {
                                if (String(src[i].anchor || "top_left") === zoneId && String(src[i].screen || "") === targetScr) {
                                    out.push(src[i])
                                }
                            }
                            return out
                        }

                        function isZoneGrouped(zoneId, scrKey) {
                            var targetScr = (scrKey !== undefined) ? String(scrKey || "") : selectedScreenKey
                            var k = targetScr + ":" + zoneId
                            var m = zoneGroupsMap || ({})
                            if (m[k] !== undefined) {
                                return Boolean(m[k])
                            }
                            return true
                        }

                        function updateDragAtStudioPoint(sx, sy) {
                            dragGhostX = sx
                            dragGhostY = sy
                            // Allow hovering a monitor tab while dragging to switch target screen live
                            if (screenTabRow && screenTabRow.children) {
                                for (var i = 0; i < screenTabRow.children.length; i++) {
                                    var ch = screenTabRow.children[i]
                                    if (!ch || ch.screenKeyValue === undefined || ch.width <= 0) continue
                                    var tpt = widgetsStudioRoot.mapToItem(ch, sx, sy)
                                    if (tpt.x >= 0 && tpt.y >= 0 && tpt.x <= ch.width && tpt.y <= ch.height) {
                                        selectedScreenKey = String(ch.screenKeyValue || "")
                                        break
                                    }
                                }
                            }
                            var mpt = widgetsStudioRoot.mapToItem(monitorZoneGrid, sx, sy)
                            if (mpt.x >= 0 && mpt.y >= 0 && mpt.x <= monitorZoneGrid.width && mpt.y <= monitorZoneGrid.height && monitorZoneGrid.width > 0 && monitorZoneGrid.height > 0) {
                                var col = Math.min(2, Math.max(0, Math.floor(mpt.x / (monitorZoneGrid.width / 3.0))))
                                var row = Math.min(2, Math.max(0, Math.floor(mpt.y / (monitorZoneGrid.height / 3.0))))
                                var idx = row * 3 + col
                                hoveredDropZone = (idx >= 0 && idx < anchorZoneDefs.length) ? String(anchorZoneDefs[idx].id) : ""
                            } else {
                                hoveredDropZone = ""
                            }
                        }

                        function finishDrag() {
                            if (isDragging && draggingWidgetId.length > 0 && hoveredDropZone.length > 0) {
                                var movedSpot = (hoveredDropZone !== draggingSourceZone) || (selectedScreenKey !== draggingSourceScreen)
                                if (movedSpot && root.hasService) {
                                    SettingsService.setWidgetPlacement(
                                        draggingWidgetId,
                                        hoveredDropZone,
                                        selectedScreenKey,
                                        SettingsService.anchorDropMode
                                    )
                                }
                            }
                            isDragging = false
                            draggingWidgetId = ""
                            draggingWidgetName = ""
                            draggingSourceZone = ""
                            draggingSourceScreen = ""
                            hoveredDropZone = ""
                        }

                        RowLayout {
                            anchors.fill: parent
                            spacing: 12

                            // LEFT COLUMN: Searchable Widget Catalog (fixed proportion so Screen Map never collapses)
                            ColumnLayout {
                                Layout.fillWidth: false
                                Layout.preferredWidth: Math.min(290, Math.max(230, Math.round(widgetsStudioRoot.width * 0.37)))
                                Layout.minimumWidth: 230
                                Layout.maximumWidth: 310
                                Layout.fillHeight: true
                                spacing: 8

                                // Search + Filter Bar
                                GlassSurface {
                                    Layout.fillWidth: true
                                    implicitHeight: catalogHeaderCol.implicitHeight + 16
                                    radius: 13
                                    variant: "card"

                                    ColumnLayout {
                                        id: catalogHeaderCol
                                        anchors.fill: parent
                                        anchors.margins: 8
                                        spacing: 7

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 5
                                            Text {
                                                text: "Widgets ("
                                                      + (root.hasService ? SettingsService.enabledWidgetsCount : 8)
                                                      + "/"
                                                      + (root.hasService ? SettingsService.totalWidgetsCount : 8)
                                                      + ")"
                                                color: root.textPrimary
                                                font.pixelSize: 11
                                                font.weight: Font.Bold
                                                elide: Text.ElideRight
                                                Layout.fillWidth: true
                                            }
                                            ActionPill {
                                                label: "All"
                                                compact: true
                                                primary: widgetsStudioRoot.statusFilter === "all"
                                                onClicked: widgetsStudioRoot.statusFilter = "all"
                                            }
                                            ActionPill {
                                                label: "On"
                                                compact: true
                                                primary: widgetsStudioRoot.statusFilter === "active"
                                                onClicked: widgetsStudioRoot.statusFilter = "active"
                                            }
                                            ActionPill {
                                                label: "Off"
                                                compact: true
                                                primary: widgetsStudioRoot.statusFilter === "disabled"
                                                onClicked: widgetsStudioRoot.statusFilter = "disabled"
                                            }
                                        }

                                        GlassInput {
                                            id: widgetSearchInput
                                            Layout.fillWidth: true
                                            placeholder: "Search widget, screen or zone..."
                                            onEdited: function(v) {
                                                widgetsStudioRoot.searchQuery = v
                                            }
                                        }
                                    }
                                }

                                // Scrollable Filtered Widget List
                                Flickable {
                                    id: catalogFlick
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    contentWidth: width
                                    contentHeight: catalogCol.implicitHeight + 10
                                    boundsBehavior: Flickable.StopAtBounds
                                    clip: true
                                    interactive: !widgetsStudioRoot.isDragging

                                    ColumnLayout {
                                        id: catalogCol
                                        x: 4
                                        y: 3
                                        width: Math.max(100, catalogFlick.width - 8)
                                        spacing: 7

                                        Repeater {
                                            model: widgetsStudioRoot.filteredWidgets
                                            delegate: GlassSurface {
                                                id: wCard
                                                required property var modelData
                                                readonly property bool isOn: Boolean(modelData.widget_enabled)
                                                readonly property bool isExpanded: widgetsStudioRoot.expandedWidgetId === String(modelData.widget_id)
                                                readonly property bool beingDragged: widgetsStudioRoot.isDragging && widgetsStudioRoot.draggingWidgetId === String(modelData.widget_id)
                                                readonly property string cardScreen: String(modelData.screen || "")
                                                readonly property string cardBadgeText: Boolean(modelData.ai_locked)
                                                                                        ? "AI Disabled"
                                                                                        : ((cardScreen.length > 0 ? (String(modelData.screen_label || cardScreen) + " - ") : "") + String(modelData.anchor_label || "Top-Left"))

                                                Layout.fillWidth: true
                                                implicitHeight: wCardCol.implicitHeight + 14
                                                radius: 12
                                                variant: "card"
                                                active: beingDragged
                                                opacity: beingDragged ? 0.55 : (isOn ? 1.0 : 0.65)
                                                Behavior on opacity { NumberAnimation { duration: 140 } }

                                                ColumnLayout {
                                                    id: wCardCol
                                                    anchors.fill: parent
                                                    anchors.margins: 7
                                                    spacing: 6

                                                    RowLayout {
                                                        Layout.fillWidth: true
                                                        spacing: 7

                                                        // Draggable Widget Icon Handle (drag straight onto 9-zone map or monitor tab!)
                                                        GlassSurface {
                                                            id: dragHandleIcon
                                                            Layout.preferredWidth: 30
                                                            Layout.preferredHeight: 30
                                                            radius: 9
                                                            variant: "button"
                                                            active: isOn
                                                            hovered: cardDragMouse.containsMouse

                                                            SvgIcon {
                                                                anchors.centerIn: parent
                                                                name: modelData.icon || "sparkle"
                                                                size: 14
                                                                tint: isOn ? root.accentColor : root.textMuted
                                                            }

                                                            MouseArea {
                                                                id: cardDragMouse
                                                                anchors.fill: parent
                                                                hoverEnabled: true
                                                                preventStealing: true
                                                                cursorShape: widgetsStudioRoot.isDragging ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                                                                property real startX: 0
                                                                property real startY: 0

                                                                onPressed: function(mouse) {
                                                                    startX = mouse.x
                                                                    startY = mouse.y
                                                                }
                                                                onPositionChanged: function(mouse) {
                                                                    if (!pressed) return
                                                                    if (!widgetsStudioRoot.isDragging) {
                                                                        if (Math.abs(mouse.x - startX) + Math.abs(mouse.y - startY) < 6) return
                                                                        widgetsStudioRoot.isDragging = true
                                                                        widgetsStudioRoot.draggingWidgetId = String(modelData.widget_id)
                                                                        widgetsStudioRoot.draggingWidgetName = String(modelData.display_name)
                                                                        widgetsStudioRoot.draggingWidgetIcon = String(modelData.icon || "sparkle")
                                                                        widgetsStudioRoot.draggingSourceZone = String(modelData.anchor || "top_left")
                                                                        widgetsStudioRoot.draggingSourceScreen = String(modelData.screen || "")
                                                                    }
                                                                    var pt = dragHandleIcon.mapToItem(widgetsStudioRoot, mouse.x, mouse.y)
                                                                    widgetsStudioRoot.updateDragAtStudioPoint(pt.x, pt.y)
                                                                }
                                                                onReleased: {
                                                                    if (widgetsStudioRoot.isDragging) {
                                                                        widgetsStudioRoot.finishDrag()
                                                                    } else {
                                                                        widgetsStudioRoot.expandedWidgetId = wCard.isExpanded ? "" : String(modelData.widget_id)
                                                                    }
                                                                }
                                                                onCanceled: {
                                                                    widgetsStudioRoot.finishDrag()
                                                                }
                                                            }

                                                            GlassTooltip {
                                                                text: "Drag onto the Screen Map to move, or click for options"
                                                                hovered: cardDragMouse.containsMouse && !cardDragMouse.pressed && !widgetsStudioRoot.isDragging
                                                            }
                                                        }

                                                        ColumnLayout {
                                                            Layout.fillWidth: true
                                                            Layout.minimumWidth: 0
                                                            spacing: 2

                                                            Text {
                                                                text: modelData.display_name
                                                                color: root.textPrimary
                                                                font.pixelSize: 11
                                                                font.weight: Font.DemiBold
                                                                elide: Text.ElideRight
                                                                Layout.fillWidth: true
                                                            }

                                                            RowLayout {
                                                                Layout.fillWidth: true
                                                                spacing: 4

                                                                GlassSurface {
                                                                    radius: 6
                                                                    variant: "chip"
                                                                    implicitWidth: Math.min(130, anchorBadgeTxt.implicitWidth + 10)
                                                                    implicitHeight: 16
                                                                    hovered: anchorBadgeMouse.containsMouse
                                                                    Text {
                                                                        id: anchorBadgeTxt
                                                                        anchors.verticalCenter: parent.verticalCenter
                                                                        anchors.left: parent.left
                                                                        anchors.right: parent.right
                                                                        anchors.leftMargin: 5
                                                                        anchors.rightMargin: 5
                                                                        horizontalAlignment: Text.AlignHCenter
                                                                        text: wCard.cardBadgeText
                                                                        color: root.textSecondary
                                                                        font.pixelSize: 8
                                                                        font.weight: Font.Medium
                                                                        elide: Text.ElideRight
                                                                    }
                                                                    MouseArea {
                                                                        id: anchorBadgeMouse
                                                                        anchors.fill: parent
                                                                        hoverEnabled: true
                                                                        cursorShape: Qt.PointingHandCursor
                                                                        onClicked: {
                                                                            widgetsStudioRoot.selectedScreenKey = wCard.cardScreen
                                                                            widgetsStudioRoot.expandedWidgetId = wCard.isExpanded ? "" : String(modelData.widget_id)
                                                                        }
                                                                    }
                                                                }
                                                                Item { Layout.fillWidth: true }
                                                            }
                                                        }

                                                        GlassToggle {
                                                            enabled: !Boolean(modelData.ai_locked)
                                                            checked: isOn
                                                            tooltip: Boolean(modelData.ai_locked)
                                                                     ? "Integrated AI features are disabled. Re-enable them in AI Companion settings."
                                                                     : (isOn ? "Disable this widget" : "Enable this widget")
                                                            onToggled: function(v) {
                                                                if (root.hasService) {
                                                                    SettingsService.setWidgetEnabled(modelData.widget_id, v)
                                                                }
                                                            }
                                                        }
                                                    }

                                                    // Expandable Screen Selector + Quick Anchor Grid + Auto-Display Schedule
                                                    ColumnLayout {
                                                        visible: wCard.isExpanded
                                                        Layout.fillWidth: true
                                                        spacing: 6

                                                        Rectangle {
                                                            Layout.fillWidth: true
                                                            height: 1
                                                            color: root.surfaceBorder
                                                        }

                                                        // Monitor Selector (any connected screen!)
                                                        RowLayout {
                                                            Layout.fillWidth: true
                                                            spacing: 4
                                                            Text {
                                                                text: "Screen:"
                                                                color: root.textMuted
                                                                font.pixelSize: 9
                                                            }
                                                            Flow {
                                                                Layout.fillWidth: true
                                                                spacing: 4
                                                                Repeater {
                                                                    model: widgetsStudioRoot.screenDefs
                                                                    delegate: GlassSurface {
                                                                        required property var modelData
                                                                        readonly property bool isThisScreen: wCard.cardScreen === String(modelData.key || "")
                                                                        implicitWidth: scrChoiceTxt.implicitWidth + 12
                                                                        height: 19
                                                                        radius: 6
                                                                        variant: isThisScreen ? "pill" : "chip"
                                                                        active: isThisScreen
                                                                        hovered: scrChoiceMouse.containsMouse
                                                                        Text {
                                                                            id: scrChoiceTxt
                                                                            anchors.centerIn: parent
                                                                            text: String(modelData.short_label || "Main")
                                                                            color: isThisScreen ? root.textPrimary : root.textMuted
                                                                            font.pixelSize: 9
                                                                            font.weight: isThisScreen ? Font.DemiBold : Font.Normal
                                                                        }
                                                                        MouseArea {
                                                                            id: scrChoiceMouse
                                                                            anchors.fill: parent
                                                                            hoverEnabled: true
                                                                            cursorShape: Qt.PointingHandCursor
                                                                            onClicked: {
                                                                                var sk = String(modelData.key || "")
                                                                                widgetsStudioRoot.selectedScreenKey = sk
                                                                                if (root.hasService) {
                                                                                    SettingsService.setWidgetPlacement(
                                                                                        String(wCard.modelData.widget_id),
                                                                                        String(wCard.modelData.anchor || "top_left"),
                                                                                        sk,
                                                                                        SettingsService.anchorDropMode
                                                                                    )
                                                                                }
                                                                            }
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }

                                                        GridLayout {
                                                            Layout.fillWidth: true
                                                            columns: 3
                                                            columnSpacing: 4
                                                            rowSpacing: 4
                                                            Repeater {
                                                                model: widgetsStudioRoot.anchorZoneDefs
                                                                delegate: GlassSurface {
                                                                    required property var modelData
                                                                    readonly property bool isHere: String(wCard.modelData.anchor || "top_left") === String(modelData.id)
                                                                    Layout.fillWidth: true
                                                                    height: 19
                                                                    radius: 6
                                                                    variant: isHere ? "pill" : "chip"
                                                                    active: isHere
                                                                    hovered: qzMouse.containsMouse
                                                                    Text {
                                                                        anchors.centerIn: parent
                                                                        text: String(modelData.label)
                                                                        color: isHere ? root.textPrimary : root.textMuted
                                                                        font.pixelSize: 8
                                                                        font.weight: isHere ? Font.DemiBold : Font.Normal
                                                                    }
                                                                    MouseArea {
                                                                        id: qzMouse
                                                                        anchors.fill: parent
                                                                        hoverEnabled: true
                                                                        cursorShape: Qt.PointingHandCursor
                                                                        onClicked: {
                                                                            if (root.hasService) {
                                                                                SettingsService.setWidgetPlacement(
                                                                                    String(wCard.modelData.widget_id),
                                                                                    String(modelData.id),
                                                                                    wCard.cardScreen,
                                                                                    SettingsService.anchorDropMode
                                                                                )
                                                                            }
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }

                                                        // Inline Auto-Display Schedule
                                                        RowLayout {
                                                            Layout.fillWidth: true
                                                            spacing: 5
                                                            visible: isOn

                                                            SvgIcon {
                                                                name: "clock_schedule"
                                                                size: 11
                                                                tint: Boolean(modelData.schedule_enabled) ? root.accentColor : root.textMuted
                                                            }
                                                            GlassToggle {
                                                                checked: Boolean(modelData.schedule_enabled)
                                                                tooltip: "Automatically show this widget during scheduled hours"
                                                                onToggled: function(v) {
                                                                    if (root.hasService) {
                                                                        SettingsService.updateSchedule(modelData.widget_id, v, modelData.start, modelData.end, "")
                                                                    }
                                                                }
                                                            }
                                                            Item { Layout.fillWidth: true }
                                                            GlassInput {
                                                                Layout.preferredWidth: 50
                                                                height: 24
                                                                sourceText: modelData.start
                                                                commitOnFocusLoss: true
                                                                enabled: Boolean(modelData.schedule_enabled)
                                                                opacity: enabled ? 1.0 : 0.45
                                                                onAcceptedValue: function(val) {
                                                                    if (root.hasService) {
                                                                        SettingsService.updateSchedule(modelData.widget_id, Boolean(modelData.schedule_enabled), val, modelData.end, "")
                                                                    }
                                                                }
                                                            }
                                                            Text { text: "-"; color: root.textMuted; font.pixelSize: 10 }
                                                            GlassInput {
                                                                Layout.preferredWidth: 50
                                                                height: 24
                                                                sourceText: modelData.end
                                                                commitOnFocusLoss: true
                                                                enabled: Boolean(modelData.schedule_enabled)
                                                                opacity: enabled ? 1.0 : 0.45
                                                                onAcceptedValue: function(val) {
                                                                    if (root.hasService) {
                                                                        SettingsService.updateSchedule(modelData.widget_id, Boolean(modelData.schedule_enabled), modelData.start, val, "")
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }

                                        Text {
                                            visible: widgetsStudioRoot.filteredWidgets.length === 0
                                            Layout.fillWidth: true
                                            horizontalAlignment: Text.AlignHCenter
                                            text: "No matching widgets"
                                            color: root.textMuted
                                            font.pixelSize: 11
                                            topPadding: 18
                                        }
                                    }
                                }
                            }

                            // RIGHT COLUMN: Interactive Multi-Screen Anchor Map (9 Magnetic Drop Zones + Group/Ungroup)
                            GlassSurface {
                                id: screenMapCard
                                Layout.fillWidth: true
                                Layout.minimumWidth: 340
                                Layout.fillHeight: true
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 8

                                    // Map Toolbar
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            spacing: 1
                                            Text {
                                                text: "Screen Anchor Map"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.Bold
                                                elide: Text.ElideRight
                                                Layout.fillWidth: true
                                            }
                                            Text {
                                                text: "Drag onto any monitor & zone; toggle Grouped or Split on stacked spots"
                                                color: root.textMuted
                                                font.pixelSize: 9
                                                elide: Text.ElideRight
                                                Layout.fillWidth: true
                                            }
                                        }

                                        ActionPill {
                                            label: "Stack"
                                            compact: true
                                            tooltip: "Stacking multiple widgets in one spot lets you group or split them"
                                            primary: !root.hasService || SettingsService.anchorDropMode !== "swap"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAnchorDropMode("stack")
                                            }
                                        }
                                        ActionPill {
                                            label: "Swap"
                                            compact: true
                                            tooltip: "Dropping on an occupied spot exchanges widget positions cleanly"
                                            primary: root.hasService && SettingsService.anchorDropMode === "swap"
                                            onClicked: {
                                                if (root.hasService) SettingsService.setAnchorDropMode("swap")
                                            }
                                        }
                                        ActionPill {
                                            label: "Reset"
                                            iconName: "reset"
                                            compact: true
                                            tooltip: "Restore default screens, anchors, and groups"
                                            onClicked: {
                                                widgetsStudioRoot.selectedScreenKey = ""
                                                if (root.hasService) SettingsService.resetWidgetAnchors()
                                            }
                                        }
                                    }

                                    // Multi-Monitor Selector Bar (hover while dragging to switch target screen!)
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        Row {
                                            id: screenTabRow
                                            Layout.fillWidth: true
                                            spacing: 6

                                            Repeater {
                                                model: widgetsStudioRoot.screenDefs
                                                delegate: GlassSurface {
                                                    id: scrTabPill
                                                    required property var modelData
                                                    readonly property string screenKeyValue: String(modelData.key || "")
                                                    readonly property bool isCurrentScr: widgetsStudioRoot.selectedScreenKey === screenKeyValue
                                                    readonly property int widCount: widgetsStudioRoot.widgetsOnScreenCount(screenKeyValue)

                                                    implicitWidth: Math.min(200, scrTabRowInner.implicitWidth + 16)
                                                    height: 26
                                                    radius: 9
                                                    variant: isCurrentScr ? "pill" : "button"
                                                    active: isCurrentScr
                                                    hovered: scrTabMouse.containsMouse

                                                    Row {
                                                        id: scrTabRowInner
                                                        anchors.centerIn: parent
                                                        spacing: 5

                                                        Text {
                                                            anchors.verticalCenter: parent.verticalCenter
                                                            text: String(modelData.label || "Main")
                                                            color: scrTabPill.isCurrentScr ? root.textPrimary : root.textSecondary
                                                            font.pixelSize: 10
                                                            font.weight: scrTabPill.isCurrentScr ? Font.DemiBold : Font.Normal
                                                        }

                                                        Text {
                                                            anchors.verticalCenter: parent.verticalCenter
                                                            text: "(" + scrTabPill.widCount + ")"
                                                            color: scrTabPill.isCurrentScr ? root.accentColor : root.textMuted
                                                            font.pixelSize: 9
                                                            font.weight: Font.Bold
                                                        }
                                                    }

                                                    MouseArea {
                                                        id: scrTabMouse
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: widgetsStudioRoot.selectedScreenKey = scrTabPill.screenKeyValue
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // Proportional Monitor Viewport Frame (strictly bounded inside available space)
                                    Item {
                                        id: monitorViewport
                                        Layout.fillWidth: true
                                        Layout.fillHeight: true
                                        clip: true

                                        GlassSurface {
                                            id: monitorCanvas
                                            readonly property real availW: Math.max(180, monitorViewport.width - 8)
                                            readonly property real availH: Math.max(160, monitorViewport.height - 8)
                                            readonly property real aspect: widgetsStudioRoot.selectedScreenAspect
                                            width: Math.min(availW, availH * aspect)
                                            height: Math.min(availH, width / aspect)
                                            anchors.centerIn: parent
                                            radius: 14
                                            variant: "input"
                                            recessed: true
                                            borderColorOverride: Qt.rgba(1, 1, 1, 0.22)

                                            // Subtle decorative wallpaper ambience inside mini screen
                                            Rectangle {
                                                anchors.fill: parent
                                                anchors.margins: 4
                                                radius: Math.min(11 * monitorCanvas.hostInnerRadiusScale, 16)
                                                gradient: Gradient {
                                                    GradientStop { position: 0.0; color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.09) }
                                                    GradientStop { position: 0.5; color: Qt.rgba(0.10, 0.14, 0.24, 0.22) }
                                                    GradientStop { position: 1.0; color: Qt.rgba(0.28, 0.18, 0.48, 0.12) }
                                                }
                                            }

                                            // 3x3 Magnetic Anchor Zone Grid
                                            Grid {
                                                id: monitorZoneGrid
                                                anchors.fill: parent
                                                anchors.leftMargin: 8
                                                anchors.rightMargin: 8
                                                anchors.topMargin: 8
                                                anchors.bottomMargin: 22
                                                columns: 3
                                                rows: 3
                                                spacing: 6

                                                Repeater {
                                                    model: widgetsStudioRoot.anchorZoneDefs
                                                    delegate: GlassSurface {
                                                        id: zoneCell
                                                        required property var modelData
                                                        readonly property string zoneId: String(modelData.id)
                                                        readonly property var zoneWidgets: widgetsStudioRoot.widgetsInZone(zoneId, widgetsStudioRoot.selectedScreenKey)
                                                        readonly property bool hasMulti: zoneWidgets.length > 1
                                                        readonly property bool isGrouped: widgetsStudioRoot.isZoneGrouped(zoneId, widgetsStudioRoot.selectedScreenKey)
                                                        readonly property bool isDropTarget: widgetsStudioRoot.isDragging && widgetsStudioRoot.hoveredDropZone === zoneId

                                                        width: Math.max(40, (monitorZoneGrid.width - 12) / 3.0)
                                                        height: Math.max(40, (monitorZoneGrid.height - 12) / 3.0)
                                                        radius: 10
                                                        variant: isDropTarget ? "pill" : "card"
                                                        active: isDropTarget
                                                        borderColorOverride: isDropTarget
                                                                             ? root.accentColor
                                                                             : Qt.rgba(1, 1, 1, zoneWidgets.length > 0 ? 0.18 : 0.08)

                                                        ColumnLayout {
                                                            anchors.fill: parent
                                                            anchors.margins: 5
                                                            spacing: 4

                                                            RowLayout {
                                                                Layout.fillWidth: true
                                                                spacing: 4
                                                                Text {
                                                                    text: String(modelData.label)
                                                                    color: zoneCell.isDropTarget ? root.accentColor : root.textMuted
                                                                    font.pixelSize: 9
                                                                    font.weight: zoneCell.isDropTarget ? Font.Bold : Font.Medium
                                                                    elide: Text.ElideRight
                                                                    Layout.fillWidth: true
                                                                }

                                                                // One-click Group / Ungroup Toggle whenever 2+ widgets share this spot
                                                                GlassSurface {
                                                                    visible: zoneCell.hasMulti
                                                                    implicitWidth: grpLbl.implicitWidth + 10
                                                                    height: 16
                                                                    radius: 6
                                                                    variant: zoneCell.isGrouped ? "pill" : "chip"
                                                                    active: zoneCell.isGrouped
                                                                    hovered: grpToggleMouse.containsMouse
                                                                    pressed: grpToggleMouse.pressed

                                                                    Text {
                                                                        id: grpLbl
                                                                        anchors.centerIn: parent
                                                                        text: zoneCell.isGrouped ? ("Grp x" + zoneCell.zoneWidgets.length) : ("Split x" + zoneCell.zoneWidgets.length)
                                                                        color: zoneCell.isGrouped ? root.accentColor : root.textSecondary
                                                                        font.pixelSize: 8
                                                                        font.weight: Font.Bold
                                                                    }

                                                                    MouseArea {
                                                                        id: grpToggleMouse
                                                                        anchors.fill: parent
                                                                        hoverEnabled: true
                                                                        cursorShape: Qt.PointingHandCursor
                                                                        onClicked: {
                                                                            if (root.hasService) {
                                                                                SettingsService.setZoneGrouped(
                                                                                    widgetsStudioRoot.selectedScreenKey,
                                                                                    zoneCell.zoneId,
                                                                                    !zoneCell.isGrouped
                                                                                )
                                                                            }
                                                                        }
                                                                    }

                                                                    GlassTooltip {
                                                                        text: zoneCell.isGrouped
                                                                              ? "Grouped cluster (pager pill + morph). Click to Ungroup side-by-side."
                                                                              : "Ungrouped (side-by-side simultaneously). Click to Group into cluster."
                                                                        hovered: grpToggleMouse.containsMouse && !grpToggleMouse.pressed
                                                                        preferBelow: true
                                                                    }
                                                                }
                                                            }

                                                            // Scrollable Mini Widget Chips inside this Zone (supports mouse wheel when 3+ widgets!)
                                                            Item {
                                                                id: zoneListWrap
                                                                Layout.fillWidth: true
                                                                Layout.fillHeight: true

                                                                Flickable {
                                                                    id: zoneChipsFlick
                                                                    anchors.fill: parent
                                                                    anchors.rightMargin: (contentHeight > height + 1) ? 5 : 0
                                                                    contentWidth: width
                                                                    contentHeight: zoneChipsCol.implicitHeight + 2
                                                                    boundsBehavior: Flickable.StopAtBounds
                                                                    flickableDirection: Flickable.VerticalFlick
                                                                    clip: true
                                                                    interactive: !widgetsStudioRoot.isDragging

                                                                    Column {
                                                                        id: zoneChipsCol
                                                                        width: zoneChipsFlick.width
                                                                        spacing: 3

                                                                        Repeater {
                                                                            model: zoneCell.zoneWidgets
                                                                            delegate: GlassSurface {
                                                                                id: mapChip
                                                                                required property var modelData
                                                                                readonly property bool chipEnabled: Boolean(modelData.widget_enabled)
                                                                                readonly property bool chipDragging: widgetsStudioRoot.isDragging && widgetsStudioRoot.draggingWidgetId === String(modelData.widget_id)

                                                                                width: zoneChipsCol.width
                                                                                height: 19
                                                                                radius: 7
                                                                                variant: "pill"
                                                                                active: chipEnabled && !chipDragging && zoneCell.isGrouped
                                                                                hovered: chipDragMouse.containsMouse
                                                                                opacity: chipDragging ? 0.35 : (chipEnabled ? 1.0 : 0.45)

                                                                                RowLayout {
                                                                                    id: mapChipRow
                                                                                    anchors.verticalCenter: parent.verticalCenter
                                                                                    anchors.left: parent.left
                                                                                    anchors.leftMargin: 5
                                                                                    anchors.right: parent.right
                                                                                    anchors.rightMargin: 5
                                                                                    spacing: 4

                                                                                    SvgIcon {
                                                                                        name: modelData.icon || "sparkle"
                                                                                        size: 10
                                                                                        tint: mapChip.chipEnabled ? root.accentColor : root.textMuted
                                                                                    }
                                                                                    Text {
                                                                                        Layout.fillWidth: true
                                                                                        text: String(modelData.display_name || "")
                                                                                        color: root.textPrimary
                                                                                        font.pixelSize: 9
                                                                                        font.weight: Font.DemiBold
                                                                                        elide: Text.ElideRight
                                                                                    }
                                                                                }

                                                                                MouseArea {
                                                                                    id: chipDragMouse
                                                                                    anchors.fill: parent
                                                                                    hoverEnabled: true
                                                                                    preventStealing: true
                                                                                    cursorShape: widgetsStudioRoot.isDragging ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                                                                                    property real startX: 0
                                                                                    property real startY: 0

                                                                                    onPressed: function(mouse) {
                                                                                        startX = mouse.x
                                                                                        startY = mouse.y
                                                                                    }
                                                                                    onPositionChanged: function(mouse) {
                                                                                        if (!pressed) return
                                                                                        if (!widgetsStudioRoot.isDragging) {
                                                                                            if (Math.abs(mouse.x - startX) + Math.abs(mouse.y - startY) < 4) return
                                                                                            widgetsStudioRoot.isDragging = true
                                                                                            widgetsStudioRoot.draggingWidgetId = String(modelData.widget_id)
                                                                                            widgetsStudioRoot.draggingWidgetName = String(modelData.display_name)
                                                                                            widgetsStudioRoot.draggingWidgetIcon = String(modelData.icon || "sparkle")
                                                                                            widgetsStudioRoot.draggingSourceZone = zoneCell.zoneId
                                                                                            widgetsStudioRoot.draggingSourceScreen = widgetsStudioRoot.selectedScreenKey
                                                                                        }
                                                                                        var pt = mapChip.mapToItem(widgetsStudioRoot, mouse.x, mouse.y)
                                                                                        widgetsStudioRoot.updateDragAtStudioPoint(pt.x, pt.y)
                                                                                    }
                                                                                    onReleased: {
                                                                                        if (widgetsStudioRoot.isDragging) {
                                                                                            widgetsStudioRoot.finishDrag()
                                                                                        } else {
                                                                                            widgetsStudioRoot.expandedWidgetId = String(modelData.widget_id)
                                                                                        }
                                                                                    }
                                                                                    onCanceled: {
                                                                                        widgetsStudioRoot.finishDrag()
                                                                                    }
                                                                                }
                                                                            }
                                                                        }
                                                                    }
                                                                }

                                                                // Smooth mouse-wheel scrolling even over draggable chips
                                                                WheelHandler {
                                                                    enabled: zoneChipsFlick.contentHeight > zoneChipsFlick.height + 1 && !widgetsStudioRoot.isDragging
                                                                    onWheel: function(event) {
                                                                        var maxY = Math.max(0, zoneChipsFlick.contentHeight - zoneChipsFlick.height)
                                                                        var step = (event.angleDelta.y !== 0) ? (-event.angleDelta.y * 0.25) : 0
                                                                        zoneChipsFlick.contentY = Math.max(0, Math.min(maxY, zoneChipsFlick.contentY + step))
                                                                        event.accepted = true
                                                                    }
                                                                }

                                                                // Subtle right-edge scroll track + thumb cue when zone overflows
                                                                Rectangle {
                                                                    visible: zoneChipsFlick.contentHeight > zoneChipsFlick.height + 1
                                                                    anchors.right: parent.right
                                                                    anchors.top: parent.top
                                                                    anchors.bottom: parent.bottom
                                                                    width: 3
                                                                    radius: 1.5
                                                                    color: Qt.rgba(1.0, 1.0, 1.0, 0.10)

                                                                    Rectangle {
                                                                        readonly property real ratio: Math.min(1.0, zoneChipsFlick.height / Math.max(1.0, zoneChipsFlick.contentHeight))
                                                                        readonly property real maxScroll: Math.max(1.0, zoneChipsFlick.contentHeight - zoneChipsFlick.height)
                                                                        readonly property real posRatio: Math.max(0.0, Math.min(1.0, zoneChipsFlick.contentY / maxScroll))
                                                                        width: parent.width
                                                                        height: Math.max(12, parent.height * ratio)
                                                                        y: (parent.height - height) * posRatio
                                                                        radius: 1.5
                                                                        color: root.accentColor
                                                                        opacity: 0.78
                                                                    }
                                                                }
                                                            }

                                                            // Drop hint when hovering zone during drag
                                                            Text {
                                                                visible: zoneCell.isDropTarget
                                                                Layout.fillWidth: true
                                                                horizontalAlignment: Text.AlignHCenter
                                                                text: (root.hasService && SettingsService.anchorDropMode === "swap" && zoneCell.zoneWidgets.length > 0)
                                                                      ? "Drop to Swap"
                                                                      : (zoneCell.zoneWidgets.length > 0 ? "Drop to Stack" : "Drop Here")
                                                                color: root.accentColor
                                                                font.pixelSize: 9
                                                                font.weight: Font.Bold
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            // Miniature KDE Plasma bottom taskbar cue + monitor resolution badge
                                            Rectangle {
                                                anchors.left: parent.left
                                                anchors.right: parent.right
                                                anchors.bottom: parent.bottom
                                                anchors.leftMargin: 18
                                                anchors.rightMargin: 18
                                                anchors.bottomMargin: 6
                                                height: 8
                                                radius: 4
                                                color: Qt.rgba(1, 1, 1, 0.11)
                                                border.width: 1
                                                border.color: Qt.rgba(1, 1, 1, 0.14)
                                            }
                                        }
                                    }

                                    // Layout Presets & External Widget Packages Bar
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Text {
                                            text: "Presets:"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                        ActionPill {
                                            label: "Dev"
                                            compact: true
                                            tooltip: "Author's intended default layout"
                                            primary: root.hasService && SettingsService.layoutPreset === "dev"
                                            onClicked: { if (root.hasService) SettingsService.applyLayoutPreset("dev") }
                                        }
                                        ActionPill {
                                            label: "Minimal"
                                            compact: true
                                            primary: root.hasService && SettingsService.layoutPreset === "minimal"
                                            onClicked: { if (root.hasService) SettingsService.applyLayoutPreset("minimal") }
                                        }
                                        ActionPill {
                                            label: "Productivity"
                                            compact: true
                                            primary: root.hasService && SettingsService.layoutPreset === "productivity"
                                            onClicked: { if (root.hasService) SettingsService.applyLayoutPreset("productivity") }
                                        }
                                        GlassInput {
                                            id: extWidgetPathInput
                                            Layout.fillWidth: true
                                            placeholder: "Install .shapeless-widget archive path..."
                                        }
                                        ActionPill {
                                            label: "Install Pkg"
                                            compact: true
                                            primary: extWidgetPathInput.text.length > 0
                                            onClicked: {
                                                if (root.hasService && extWidgetPathInput.text.length > 0) {
                                                    SettingsService.installWidgetPackage(extWidgetPathInput.text)
                                                    extWidgetPathInput.text = ""
                                                }
                                            }
                                        }
                                    }

                                    // Footer Hint Strip
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        SvgIcon {
                                            name: "info_pulse"
                                            size: 12
                                            tint: root.accentColor
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: (root.hasService && SettingsService.anchorDropMode === "swap")
                                                  ? "Swap Mode: drops exchange anchors. Drag over a monitor tab to move across screens."
                                                  : "Stack Mode: click Grp/Split on any multi-widget spot to toggle pager cluster vs side-by-side."
                                            color: root.textMuted
                                            font.pixelSize: 9
                                            elide: Text.ElideRight
                                        }
                                    }
                                }
                            }
                        }

                        // Floating Translucent Drag Ghost Pill
                        GlassSurface {
                            id: dragGhost
                            z: 50
                            visible: widgetsStudioRoot.isDragging
                            x: Math.max(0, Math.min(widgetsStudioRoot.width - width, widgetsStudioRoot.dragGhostX - width / 2))
                            y: Math.max(0, Math.min(widgetsStudioRoot.height - height, widgetsStudioRoot.dragGhostY - height / 2))
                            implicitWidth: dragGhostRow.implicitWidth + 18
                            height: 28
                            radius: 10
                            variant: "pill"
                            active: true
                            borderColorOverride: root.accentColor

                            RowLayout {
                                id: dragGhostRow
                                anchors.centerIn: parent
                                spacing: 6
                                SvgIcon {
                                    name: widgetsStudioRoot.draggingWidgetIcon
                                    size: 13
                                    tint: root.accentColor
                                }
                                Text {
                                    text: widgetsStudioRoot.draggingWidgetName
                                    color: root.textPrimary
                                    font.pixelSize: 11
                                    font.weight: Font.Bold
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 2: Behavior (Spatial Rules, Fullscreen & Edge Hotspots)
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 2
                        contentHeight: tab1Col.implicitHeight

                        ColumnLayout {
                            id: tab1Col
                            width: parent.width
                            spacing: 10

                            // Window Behavior & Top-Left Default Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: spatialCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: spatialCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 10

                                    Text {
                                        text: "Top-Left Default Widget"
                                        color: root.textPrimary
                                        font.pixelSize: 12
                                        font.weight: Font.DemiBold
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Repeater {
                                            model: root.hasService ? SettingsService.topLeftSlotChoices : []
                                            delegate: GlassSurface {
                                                required property var modelData
                                                readonly property bool isChosen: root.hasService && SettingsService.topLeftDefaultSlot === modelData.id
                                                Layout.fillWidth: true
                                                height: 30
                                                radius: 10
                                                scale: slotMouse.pressed ? 0.96 : 1.0
                                                variant: "pill"
                                                active: isChosen
                                                hovered: slotMouse.containsMouse
                                                pressed: slotMouse.pressed
                                                Behavior on scale { NumberAnimation { duration: 85 } }

                                                Text {
                                                    anchors.centerIn: parent
                                                    width: parent.width - 12
                                                    horizontalAlignment: Text.AlignHCenter
                                                    text: modelData.label
                                                    color: root.textPrimary
                                                    font.pixelSize: 10
                                                    font.weight: isChosen ? Font.DemiBold : Font.Normal
                                                    elide: Text.ElideRight
                                                }
                                                MouseArea {
                                                    id: slotMouse
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    preventStealing: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: {
                                                        if (root.hasService) SettingsService.setSpatialRule("top_left_default_slot", modelData.id)
                                                    }
                                                }
                                                GlassTooltip {
                                                    text: "Set " + modelData.label + " as the default Top-Left slot"
                                                    hovered: slotMouse.containsMouse && !slotMouse.pressed
                                                }
                                            }
                                        }
                                    }

                                    GridLayout {
                                        Layout.fillWidth: true
                                        columns: 3
                                        columnSpacing: 16
                                        rowSpacing: 8

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: "Auto-Tuck"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.autoTuckEnabled : true
                                                tooltip: "Temporarily tuck neighbor widgets when a drawer expands"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setSpatialRule("auto_tuck_enabled", v) }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: "Hide in Fullscreen"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.fullscreenGamingHide : true
                                                tooltip: "Hide open widgets automatically when entering a fullscreen app or game"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setSpatialRule("fullscreen_gaming_hide", v) }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: "Auto-Compact"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.autoMiniOnOverlap : true
                                                tooltip: "Shrink widgets to compact mode when an app window overlaps them"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setSpatialRule("auto_mini_on_overlap", v) }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Layout.columnSpan: 2
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: "Disable Edge Hotspots in Fullscreen"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.disableHotspotsInFullscreen : true
                                                tooltip: "Prevent accidental edge hover summons during fullscreen games or videos"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setSpatialRule("disable_hotspots_in_fullscreen", v) }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: "Show Above Fullscreen"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.allowWidgetsOverFullscreen : true
                                                tooltip: "Allow summoning widgets on top of fullscreen apps via shortcuts or peeks"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setSpatialRule("allow_widgets_over_fullscreen", v) }
                                            }
                                        }
                                    }
                                }
                            }

                            // Mouse Hotspot Sensitivity & Fade-Out Timing (Direct Sliders, Zero Repeater Destruction!)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: hotspotCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: hotspotCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 9

                                    ColumnLayout {
                                        spacing: 1
                                        Text {
                                            text: "Edge Hotspots & Fade Timing"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Text {
                                            text: "Control how gently you hover an edge to reveal widgets and how long they linger"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                    }

                                    GlassSlider {
                                        label: "Trigger Dwell Time"
                                        tooltip: "How long your cursor must rest on an edge before revealing a widget"
                                        minValue: 20
                                        maxValue: 1000
                                        step: 10
                                        valueWidth: 66
                                        value: root.hasService ? SettingsService.hotspotDwellMs : 140
                                        valueText: Math.round(shownValue) + " ms"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setSpatialRule("hotspot_dwell_ms", Math.round(v))
                                        }
                                    }

                                    GlassSlider {
                                        label: "Max Cursor Speed"
                                        tooltip: "Ignore fast cursor passes faster than this speed so moving between screens will not trigger widgets"
                                        minValue: 50
                                        maxValue: 1500
                                        step: 20
                                        valueWidth: 66
                                        value: root.hasService ? SettingsService.hotspotMaxSpeedPxS : 280
                                        valueText: Math.round(shownValue) + " px/s"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setSpatialRule("hotspot_max_speed_px_s", Math.round(v))
                                        }
                                    }

                                    GlassSlider {
                                        label: "Fade-Out Delay"
                                        tooltip: "How long a summoned widget stays visible after your cursor leaves it"
                                        minValue: 100
                                        maxValue: 5000
                                        step: 50
                                        valueWidth: 66
                                        value: root.hasService ? SettingsService.hotspotFadeOutDelayMs : 650
                                        valueText: (shownValue >= 1000)
                                                   ? ((shownValue / 1000.0).toFixed(2) + " s")
                                                   : (Math.round(shownValue) + " ms")
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setSpatialRule("hotspot_fade_out_delay_ms", Math.round(v))
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 3: Shortcuts
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 3
                        contentHeight: tab2Col.implicitHeight

                        ColumnLayout {
                            id: tab2Col
                            width: parent.width
                            spacing: 8

                            Text {
                                text: "Global Keyboard Shortcuts"
                                color: root.textSecondary
                                font.pixelSize: 11
                                font.weight: Font.DemiBold
                            }

                            Repeater {
                                model: root.hasService ? SettingsService.keybindsList : []
                                delegate: GlassSurface {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    height: 42
                                    radius: 12
                                    variant: "card"

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        spacing: 10

                                        SvgIcon {
                                            name: "keyboard"
                                            size: 14
                                            tint: root.accentColor
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.friendly_name
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                        }
                                        GlassInput {
                                            Layout.preferredWidth: 168
                                            sourceText: modelData.key_sequence
                                            commitOnFocusLoss: true
                                            onAcceptedValue: function(val) {
                                                if (root.hasService) SettingsService.updateKeybind(modelData.action_id, val)
                                            }
                                        }
                                    }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.topMargin: 4
                                Item { Layout.fillWidth: true }
                                ActionPill {
                                    label: "Reset Defaults"
                                    iconName: "reset"
                                    onClicked: {
                                        if (root.hasService) SettingsService.resetKeybindsToDefaults()
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 4: Accounts & Media
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 4
                        contentHeight: tab3Col.implicitHeight

                        ColumnLayout {
                            id: tab3Col
                            width: parent.width
                            spacing: 10

                            // Audio Input & Output Card (PipeWire Sinks & Sources)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: audioIoCol.implicitHeight + 22
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: audioIoCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 9

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        SvgIcon { name: "headphones"; size: 15; tint: root.accentColor }
                                        Text {
                                            text: "Audio Input & Output"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Refresh"
                                            iconName: "refresh"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) SettingsService.refreshAudioDevices()
                                            }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10

                                        // Output Sinks Column
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 1
                                            Layout.alignment: Qt.AlignTop
                                            spacing: 5

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 5
                                                SvgIcon { name: "volume"; size: 12; tint: root.textSecondary }
                                                Text {
                                                    text: "Output Device"
                                                    color: root.textSecondary
                                                    font.pixelSize: 10
                                                    font.weight: Font.DemiBold
                                                }
                                            }

                                            Repeater {
                                                model: root.hasService ? SettingsService.audioOutputs : []
                                                delegate: GlassSurface {
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    height: 30
                                                    radius: 9
                                                    variant: "pill"
                                                    active: Boolean(modelData.selected)
                                                    hovered: outRowMouse.containsMouse
                                                    pressed: outRowMouse.pressed

                                                    RowLayout {
                                                        anchors.fill: parent
                                                        anchors.leftMargin: 9
                                                        anchors.rightMargin: 9
                                                        spacing: 7

                                                        Rectangle {
                                                            width: 7
                                                            height: 7
                                                            radius: 3.5
                                                            color: modelData.selected ? root.okGreen : Qt.rgba(1.0, 1.0, 1.0, 0.22)
                                                        }

                                                        Text {
                                                            Layout.fillWidth: true
                                                            text: modelData.name
                                                            color: modelData.selected ? root.textPrimary : root.textSecondary
                                                            font.pixelSize: 11
                                                            font.weight: modelData.selected ? Font.DemiBold : Font.Normal
                                                            elide: Text.ElideRight
                                                        }
                                                    }

                                                    MouseArea {
                                                        id: outRowMouse
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: {
                                                            if (root.hasService) {
                                                                SettingsService.selectAudioOutput(modelData.id, modelData.name)
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            Text {
                                                visible: !root.hasService || SettingsService.audioOutputs.length === 0
                                                text: "No output devices detected"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                            }
                                        }

                                        // Input Sources (Microphones) Column
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 1
                                            Layout.alignment: Qt.AlignTop
                                            spacing: 5

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 5
                                                SvgIcon { name: "mic"; size: 12; tint: root.textSecondary }
                                                Text {
                                                    text: "Input Device (Mic)"
                                                    color: root.textSecondary
                                                    font.pixelSize: 10
                                                    font.weight: Font.DemiBold
                                                }
                                            }

                                            Repeater {
                                                model: root.hasService ? SettingsService.audioInputs : []
                                                delegate: GlassSurface {
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    height: 30
                                                    radius: 9
                                                    variant: "pill"
                                                    active: Boolean(modelData.selected)
                                                    hovered: inRowMouse.containsMouse
                                                    pressed: inRowMouse.pressed

                                                    RowLayout {
                                                        anchors.fill: parent
                                                        anchors.leftMargin: 9
                                                        anchors.rightMargin: 9
                                                        spacing: 7

                                                        Rectangle {
                                                            width: 7
                                                            height: 7
                                                            radius: 3.5
                                                            color: modelData.selected ? root.okGreen : Qt.rgba(1.0, 1.0, 1.0, 0.22)
                                                        }

                                                        Text {
                                                            Layout.fillWidth: true
                                                            text: modelData.name
                                                            color: modelData.selected ? root.textPrimary : root.textSecondary
                                                            font.pixelSize: 11
                                                            font.weight: modelData.selected ? Font.DemiBold : Font.Normal
                                                            elide: Text.ElideRight
                                                        }
                                                    }

                                                    MouseArea {
                                                        id: inRowMouse
                                                        anchors.fill: parent
                                                        hoverEnabled: true
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: {
                                                            if (root.hasService) {
                                                                SettingsService.selectAudioInput(modelData.id, modelData.name)
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            Text {
                                                visible: !root.hasService || SettingsService.audioInputs.length === 0
                                                text: "No microphone devices detected"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                            }
                                        }
                                    }
                                }
                            }

                            // osu! Audio & Game Accounts Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: osuSteamCol.implicitHeight + 20
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: osuSteamCol
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 8

                                    RowLayout {
                                        Text { text: "osu! & Steam"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Save osu!"
                                            iconName: "lock_vault"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) {
                                                    SettingsService.saveOsuCredentials(osuClientId.text, osuSecret.text, osuUser.text)
                                                    osuSecret.text = ""
                                                }
                                            }
                                        }
                                        ActionPill {
                                            label: "Save Steam"
                                            iconName: "lock_vault"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) {
                                                    SettingsService.saveSteamCredentials(steamApiKey.text, steamId64Input.text)
                                                    steamApiKey.text = ""
                                                }
                                            }
                                        }
                                    }

                                    // Logarithmic osu! Song Preview Volume Slider
                                    GlassSlider {
                                        label: "osu! Preview Volume"
                                        iconName: "volume"
                                        labelWidth: 150
                                        valueWidth: 46
                                        minValue: 0.0
                                        maxValue: 1.0
                                        step: 0.02
                                        value: root.hasService ? SettingsService.osuPreviewVolume : 0.45
                                        valueText: Math.round(shownValue * 100) + "%"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setOsuPreviewVolume(v)
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        GlassInput { id: osuClientId; Layout.fillWidth: true; placeholder: "osu! Client ID" }
                                        GlassInput { id: osuSecret; Layout.fillWidth: true; secret: true; placeholder: "osu! Client Secret" }
                                        GlassInput { id: osuUser; Layout.fillWidth: true; placeholder: "osu! Username" }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        GlassInput { id: steamApiKey; Layout.fillWidth: true; secret: true; placeholder: "Steam API Key" }
                                        GlassInput { id: steamId64Input; Layout.fillWidth: true; placeholder: "SteamID64" }
                                    }
                                }
                            }

                            // Anime & MyAnimeList Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: animeCol.implicitHeight + 20
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: animeCol
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 7
                                    RowLayout {
                                        Text { text: "Anime & MyAnimeList"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Save MAL"
                                            iconName: "lock_vault"
                                            primary: true
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) {
                                                    SettingsService.saveMalCredentialsWithUser(malClientId.text, malUsername.text, malToken.text, malRefresh.text)
                                                    malToken.text = ""
                                                    malRefresh.text = ""
                                                }
                                            }
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Text { text: "Streaming Site URL:"; color: root.textSecondary; font.pixelSize: 11 }
                                        GlassInput {
                                            id: animeSiteInput
                                            Layout.fillWidth: true
                                            sourceText: root.hasService ? SettingsService.animeSiteBaseUrl : ""
                                            placeholder: "https://your-anime-site.example (optional)"
                                            commitOnFocusLoss: true
                                            onAcceptedValue: function(v) {
                                                if (root.hasService) SettingsService.saveAnimeSiteUrl(v)
                                            }
                                        }
                                        ActionPill {
                                            label: "Apply"
                                            iconName: "check"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) SettingsService.saveAnimeSiteUrl(animeSiteInput.text)
                                            }
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        GlassInput { id: malClientId; Layout.fillWidth: true; placeholder: "MAL Client ID" }
                                        GlassInput { id: malUsername; Layout.fillWidth: true; placeholder: "MAL Username" }
                                    }
                                }
                            }

                            // Market Watchlist Card (TradingView)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: marketCfgCol.implicitHeight + 20
                                radius: 14
                                variant: "card"

                                ColumnLayout {
                                    id: marketCfgCol
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 7

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Text {
                                            text: "Market Watchlist"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Save"
                                            iconName: "check"
                                            primary: true
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) SettingsService.saveMarketWatchlist(marketWatchlistInput.text)
                                            }
                                        }
                                    }

                                    GlassInput {
                                        id: marketWatchlistInput
                                        Layout.fillWidth: true
                                        placeholder: "XAUUSD, EURUSD, GBPUSD, BTCUSD, US100, US500, GER40"
                                        sourceText: root.hasService ? SettingsService.marketWatchlistCsv : "XAUUSD, EURUSD, GBPUSD, BTCUSD, US100, US500, GER40"
                                        commitOnFocusLoss: true
                                        onAcceptedValue: function(v) {
                                            if (root.hasService) SettingsService.saveMarketWatchlist(v)
                                        }
                                    }
                                }
                            }

                            // Collapsible Legacy & Advanced Integrations Drawer (Google OAuth, cTrader, IMAP, MAL OAuth)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: legacyHdr.height + (root.legacyAccountsExpanded ? legacyBody.implicitHeight + 16 : 0) + 18
                                radius: 14
                                variant: "card"

                                Behavior on implicitHeight { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }

                                Item {
                                    anchors.fill: parent
                                    clip: true
                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        spacing: 8

                                    Item {
                                        id: legacyHdr
                                        Layout.fillWidth: true
                                        height: 22

                                        RowLayout {
                                            anchors.fill: parent
                                            spacing: 8
                                            SvgIcon {
                                                name: "chevron_right"
                                                size: 13
                                                tint: root.textSecondary
                                                rotation: root.legacyAccountsExpanded ? 90 : 0
                                                Behavior on rotation { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                            }
                                            Text {
                                                text: "Legacy & Advanced Integrations (OAuth, cTrader, IMAP)"
                                                color: root.textSecondary
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                            Item { Layout.fillWidth: true }
                                        }

                                        MouseArea {
                                            anchors.fill: parent
                                            preventStealing: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.legacyAccountsExpanded = !root.legacyAccountsExpanded
                                        }
                                    }

                                    ColumnLayout {
                                        id: legacyBody
                                        Layout.fillWidth: true
                                        spacing: 8
                                        opacity: root.legacyAccountsExpanded ? 1.0 : 0.0
                                        visible: opacity > 0.01
                                        Behavior on opacity { NumberAnimation { duration: 160 } }

                                        // Google OAuth fallback (browser extension handles Gmail/YouTube automatically)
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            Text {
                                                text: "Google OAuth"
                                                color: root.textPrimary
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                            Item { Layout.fillWidth: true }
                                            ActionPill {
                                                visible: root.hasService && SettingsService.googleSignedIn
                                                label: "Sign Out"
                                                iconName: "close"
                                                compact: true
                                                onClicked: { if (root.hasService) SettingsService.signOutGoogle() }
                                            }
                                            ActionPill {
                                                label: (root.hasService && SettingsService.googleSignedIn) ? "Reconnect" : "Sign in with Google"
                                                iconName: "external_link"
                                                compact: true
                                                onClicked: {
                                                    if (root.hasService) {
                                                        SettingsService.signInWithGoogleWithKeys(googleClientId.text, googleClientSecret.text)
                                                        googleClientSecret.text = ""
                                                    }
                                                }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            GlassInput { id: googleClientId; Layout.fillWidth: true; placeholder: "Optional Desktop Client ID or OAuth JSON" }
                                            GlassInput { id: googleClientSecret; Layout.preferredWidth: 165; secret: true; placeholder: "Client Secret (optional)" }
                                        }

                                        // Optional MAL OAuth tokens
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            GlassInput { id: malToken; Layout.fillWidth: true; secret: true; placeholder: "MAL OAuth Token (optional)" }
                                            GlassInput { id: malRefresh; Layout.fillWidth: true; secret: true; placeholder: "MAL Refresh Token (optional)" }
                                        }

                                        // Market Source + cTrader & IMAP
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            Text { text: "Market Source:"; color: root.textSecondary; font.pixelSize: 11 }
                                            ActionPill {
                                                label: "TradingView"
                                                iconName: "chart_tv"
                                                compact: true
                                                primary: !root.hasService || SettingsService.marketDataSource === "tradingview"
                                                onClicked: { if (root.hasService) SettingsService.setMarketDataSource("tradingview") }
                                            }
                                            ActionPill {
                                                label: "cTrader"
                                                iconName: "lock_vault"
                                                compact: true
                                                primary: root.hasService && SettingsService.marketDataSource === "ctrader"
                                                onClicked: { if (root.hasService) SettingsService.setMarketDataSource("ctrader") }
                                            }
                                            Item { Layout.fillWidth: true }
                                            ActionPill {
                                                label: "Save cTrader"
                                                iconName: "lock_vault"
                                                compact: true
                                                onClicked: {
                                                    if (root.hasService) {
                                                        SettingsService.saveCtraderCredentials(ctClientId.text, ctSecret.text, ctToken.text, ctAcct.text)
                                                        ctSecret.text = ""
                                                        ctToken.text = ""
                                                    }
                                                }
                                            }
                                            ActionPill {
                                                label: "Save Email"
                                                iconName: "lock_vault"
                                                compact: true
                                                onClicked: {
                                                    if (root.hasService) {
                                                        SettingsService.saveMailboxCredentials(imapEmail.text, imapHost.text, imapPort.text, imapPassword.text)
                                                        imapPassword.text = ""
                                                    }
                                                }
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            GlassInput { id: ctClientId; Layout.fillWidth: true; placeholder: "cTrader Client ID" }
                                            GlassInput { id: ctSecret; Layout.fillWidth: true; secret: true; placeholder: "Client Secret" }
                                            GlassInput { id: ctToken; Layout.fillWidth: true; secret: true; placeholder: "Access Token" }
                                            GlassInput { id: ctAcct; Layout.preferredWidth: 92; placeholder: "Account ID" }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6
                                            GlassInput { id: imapEmail; Layout.fillWidth: true; placeholder: "IMAP Email Address" }
                                            GlassInput { id: imapHost; Layout.fillWidth: true; placeholder: "imap.example.com" }
                                            GlassInput { id: imapPort; Layout.preferredWidth: 58; placeholder: "993" }
                                            GlassInput { id: imapPassword; Layout.fillWidth: true; secret: true; placeholder: "App Password" }
                                        }
                                    }
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 5: AI Companion
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 5
                        contentHeight: tab4Col.implicitHeight

                        ColumnLayout {
                            id: tab4Col
                            width: parent.width
                            spacing: 10

                            // Master Integrated AI Features Toggle Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: aiMasterCol.implicitHeight + 22
                                radius: 14
                                variant: "card"
                                active: root.aiEnabled

                                ColumnLayout {
                                    id: aiMasterCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10

                                        SvgIcon {
                                            name: "cpu_telemetry"
                                            size: 18
                                            tint: root.aiEnabled ? root.accentColor : root.textMuted
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2

                                            RowLayout {
                                                spacing: 6
                                                Text {
                                                    text: "Integrated AI Features"
                                                    color: root.textPrimary
                                                    font.pixelSize: 13
                                                    font.weight: Font.DemiBold
                                                }
                                                GlassSurface {
                                                    radius: 6
                                                    implicitWidth: aiStateChipTxt.implicitWidth + 10
                                                    implicitHeight: 16
                                                    variant: "chip"
                                                    active: root.aiEnabled
                                                    Text {
                                                        id: aiStateChipTxt
                                                        anchors.centerIn: parent
                                                        text: root.aiEnabled ? "ACTIVE" : "DISABLED"
                                                        color: root.aiEnabled ? root.okGreen : root.warnAmber
                                                        font.pixelSize: 8
                                                        font.weight: Font.Bold
                                                    }
                                                }
                                            }

                                            Text {
                                                Layout.fillWidth: true
                                                text: root.aiEnabled
                                                      ? "Local LLM, bilingual voice/TTS, Memory Brain, cloud offload, and the AI Companion widget are active."
                                                      : "All integrated AI features are turned off. Local models, voice pipelines, cloud offload, and the AI widget are stopped (0 MB RAM/VRAM footprint)."
                                                color: root.textSecondary
                                                font.pixelSize: 10
                                                wrapMode: Text.WordWrap
                                            }
                                        }

                                        GlassToggle {
                                            checked: root.aiEnabled
                                            tooltip: root.aiEnabled
                                                     ? "Disable all integrated AI features and free RAM/VRAM immediately"
                                                     : "Enable integrated AI features and start the AI Companion"
                                            onToggled: function(v) {
                                                if (root.hasService) SettingsService.setAiFeaturesEnabled(v)
                                            }
                                        }
                                    }

                                    Rectangle {
                                        visible: root.aiEnabled
                                        Layout.fillWidth: true
                                        height: 1
                                        color: root.surfaceBorder
                                    }

                                    RowLayout {
                                        visible: root.aiEnabled
                                        Layout.fillWidth: true
                                        spacing: 8

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            Text {
                                                text: "Cloud Offloading (agy CLI)"
                                                color: root.textPrimary
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                            Text {
                                                text: "Allow the AI Companion to delegate heavy tasks and dream cycles to the agy CLI."
                                                color: root.textMuted
                                                font.pixelSize: 10
                                            }
                                        }

                                        GlassToggle {
                                            checked: root.hasService ? SettingsService.cloudOffloadEnabled : true
                                            tooltip: "Toggle agy CLI cloud offloading (OFF = 100% local AI mode)"
                                            onToggled: function(v) {
                                                if (root.hasService) SettingsService.setAiParam("cloud_offload_enabled", v)
                                            }
                                        }
                                    }
                                }
                            }

                            // Clean Core Model & Memory Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: aiMainCol.implicitHeight + 22
                                radius: 14
                                variant: "card"
                                enabled: root.aiEnabled
                                opacity: root.aiEnabled ? 1.0 : 0.40
                                Behavior on opacity { NumberAnimation { duration: 180 } }

                                ColumnLayout {
                                    id: aiMainCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 10

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        ColumnLayout {
                                            spacing: 1
                                            Text {
                                                text: "AI Brain & Model Preset"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            Text {
                                                text: root.hasService ? SettingsService.memoryBrainStatsText : "Memory Brain Ready"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Open Memory Folder"
                                            iconName: "external_link"
                                            compact: true
                                            onClicked: { if (root.hasService) SettingsService.openMemoryBrainFolder() }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.preferredWidth: 110
                                            text: "Model Preset"
                                            color: root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        ActionPill {
                                            label: "Qwen 3.5"
                                            iconName: "sparkle"
                                            primary: !root.hasService || SettingsService.aiModelFamily === "qwen3.5"
                                            onClicked: { if (root.hasService) SettingsService.setAiModelFamily("qwen3.5") }
                                        }
                                        ActionPill {
                                            label: "Gemma 4"
                                            iconName: "cpu_telemetry"
                                            primary: root.hasService && SettingsService.aiModelFamily === "gemma4"
                                            onClicked: { if (root.hasService) SettingsService.setAiModelFamily("gemma4") }
                                        }
                                        ActionPill {
                                            label: "Qwen 2.5"
                                            iconName: "cpu_telemetry"
                                            primary: root.hasService && SettingsService.aiModelFamily === "qwen2.5"
                                            onClicked: { if (root.hasService) SettingsService.setAiModelFamily("qwen2.5") }
                                        }
                                    }
                                }
                            }

                            // Voice & Audio Card
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: aiVoiceCol.implicitHeight + 22
                                radius: 14
                                variant: "card"
                                enabled: root.aiEnabled
                                opacity: root.aiEnabled ? 1.0 : 0.40
                                Behavior on opacity { NumberAnimation { duration: 180 } }

                                ColumnLayout {
                                    id: aiVoiceCol
                                    anchors.fill: parent
                                    anchors.margins: 11
                                    spacing: 10

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text {
                                            text: "Voice & Microphone"
                                            color: root.textPrimary
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }
                                        Item { Layout.fillWidth: true }
                                        ActionPill {
                                            label: "Test Voice"
                                            iconName: "play"
                                            primary: true
                                            compact: true
                                            onClicked: { if (root.hasService) SettingsService.testAiVoice() }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.preferredWidth: 110
                                            text: "Voice Engine"
                                            color: root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        ActionPill {
                                            label: "Qwen3-TTS (Custom)"
                                            iconName: "sparkle"
                                            compact: true
                                            primary: !root.hasService || SettingsService.aiTtsBackend === "qwen3_tts"
                                            onClicked: { if (root.hasService) SettingsService.setAiParam("tts_backend", "qwen3_tts") }
                                        }
                                        ActionPill {
                                            label: "Kokoro (CPU)"
                                            iconName: "headphones"
                                            compact: true
                                            primary: root.hasService && SettingsService.aiTtsBackend === "kokoro"
                                            onClicked: { if (root.hasService) SettingsService.setAiParam("tts_backend", "kokoro") }
                                        }
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 14

                                        RowLayout {
                                            spacing: 8
                                            Text { text: "Voice Input:"; color: root.textSecondary; font.pixelSize: 11 }
                                            ActionPill {
                                                label: root.hasService ? SettingsService.voiceInputMode : "VAD"
                                                iconName: "mic"
                                                compact: true
                                                tooltip: "Switch between automatic Voice Activity Detection (VAD) and Push-to-Talk (PTT)"
                                                onClicked: {
                                                    if (root.hasService) {
                                                        var nextMode = SettingsService.voiceInputMode === "VAD" ? "PTT" : "VAD"
                                                        SettingsService.setAiParam("voice_input_mode", nextMode)
                                                    }
                                                }
                                            }
                                        }

                                        RowLayout {
                                            spacing: 8
                                            Text { text: "Discord Mic"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.discordVirtualMic : false
                                                tooltip: "Mix your mic + AI voice into SmartWidget_Discord_AI_Mic for Discord calls"
                                                onToggled: function(v) { if (root.hasService) SettingsService.setAiParam("discord_virtual_mic", v) }
                                            }
                                        }

                                        RowLayout {
                                            spacing: 8
                                            Text { text: "Voice Preset:"; color: root.textSecondary; font.pixelSize: 11 }
                                            ActionPill {
                                                label: root.hasService ? SettingsService.aiVoiceEn : "af_heart"
                                                iconName: "headphones"
                                                compact: true
                                                tooltip: "Cycle Kokoro fallback voice preset"
                                                onClicked: {
                                                    if (root.hasService) {
                                                        var choices = SettingsService.aiVoiceEnChoices
                                                        var cur = SettingsService.aiVoiceEn
                                                        var idx = choices.indexOf(cur)
                                                        var next = choices[(idx + 1) % choices.length]
                                                        SettingsService.setAiParam("voice_en", next)
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // Conditional Dev Feature: Discord VC Listener (only visible when Discord Mic is ON)
                                    GlassSurface {
                                        id: discordVcListenCard
                                        Layout.fillWidth: true
                                        visible: root.hasService && SettingsService.discordVirtualMic
                                        implicitHeight: visible ? discordVcRow.implicitHeight + 16 : 0
                                        radius: 12
                                        variant: "card"
                                        active: Boolean(root.hasService && SettingsService.discordVcListen)

                                        RowLayout {
                                            id: discordVcRow
                                            anchors.left: parent.left
                                            anchors.right: parent.right
                                            anchors.verticalCenter: parent.verticalCenter
                                            anchors.margins: 10
                                            spacing: 10

                                            SvgIcon {
                                                name: "headphones"
                                                size: 16
                                                tint: (root.hasService && SettingsService.discordVcListen)
                                                      ? root.accentColor
                                                      : root.textSecondary
                                            }

                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 2

                                                RowLayout {
                                                    spacing: 6
                                                    Text {
                                                        text: "Hear Discord VC & Reply"
                                                        color: root.textPrimary
                                                        font.pixelSize: 12
                                                        font.weight: Font.DemiBold
                                                    }
                                                    GlassSurface {
                                                        radius: 6
                                                        implicitWidth: devBadgeTxt.implicitWidth + 10
                                                        implicitHeight: 16
                                                        variant: "chip"
                                                        active: true
                                                        Text {
                                                            id: devBadgeTxt
                                                            anchors.centerIn: parent
                                                            text: "DEV"
                                                            color: root.accentColor
                                                            font.pixelSize: 9
                                                            font.weight: Font.Bold
                                                        }
                                                    }
                                                }

                                                Text {
                                                    Layout.fillWidth: true
                                                    text: "Listens to Discord call audio via PipeWire; stays quiet on group chatter and chimes in only when addressed or clutch."
                                                    color: root.textSecondary
                                                    font.pixelSize: 10
                                                    wrapMode: Text.WordWrap
                                                }
                                            }

                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.discordVcListen : false
                                                tooltip: "Let the AI hear Discord call audio and chime in naturally on openings"
                                                onToggled: function(v) {
                                                    if (root.hasService) SettingsService.setAiParam("discord_vc_listen", v)
                                                }
                                            }
                                        }
                                    }

                                    // Draggable Voice Speed Slider
                                    GlassSlider {
                                        label: "Speech Speed"
                                        minValue: 0.75
                                        maxValue: 1.35
                                        step: 0.05
                                        valueWidth: 52
                                        value: root.hasService ? SettingsService.aiVoiceSpeed : 1.0
                                        valueText: Number(shownValue).toFixed(2) + "x"
                                        onValueEdited: function(v) {
                                            if (root.hasService) SettingsService.setAiParam("voice_speed", v)
                                        }
                                    }

                                    // Quick Audio Input & Output Device Switcher
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            text: "Output:"
                                            color: root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        ActionPill {
                                            Layout.fillWidth: true
                                            label: root.hasService ? SettingsService.activeAudioOutputName : "System Default"
                                            iconName: "headphones"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) {
                                                    var outs = SettingsService.audioOutputs
                                                    if (outs && outs.length > 0) {
                                                        var curIdx = -1
                                                        for (var i = 0; i < outs.length; i++) {
                                                            if (outs[i].selected) { curIdx = i; break }
                                                        }
                                                        var nextOut = outs[(curIdx + 1) % outs.length]
                                                        SettingsService.selectAudioOutput(nextOut.id, nextOut.name)
                                                    } else {
                                                        SettingsService.refreshAudioDevices()
                                                    }
                                                }
                                            }
                                        }

                                        Text {
                                            text: "Mic:"
                                            color: root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        ActionPill {
                                            Layout.fillWidth: true
                                            label: root.hasService ? SettingsService.activeAudioInputName : "System Default"
                                            iconName: "mic"
                                            compact: true
                                            onClicked: {
                                                if (root.hasService) {
                                                    var ins = SettingsService.audioInputs
                                                    if (ins && ins.length > 0) {
                                                        var curIn = -1
                                                        for (var j = 0; j < ins.length; j++) {
                                                            if (ins[j].selected) { curIn = j; break }
                                                        }
                                                        var nextIn = ins[(curIn + 1) % ins.length]
                                                        SettingsService.selectAudioInput(nextIn.id, nextIn.name)
                                                    } else {
                                                        SettingsService.refreshAudioDevices()
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Collapsible Advanced Paths & CLI Drawer (Keeps Technical Clutter Hidden by Default)
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: aiAdvHeader.height + (root.aiAdvancedExpanded ? aiAdvContent.implicitHeight + 16 : 0) + 16
                                radius: 14
                                variant: "card"
                                enabled: root.aiEnabled
                                opacity: root.aiEnabled ? 1.0 : 0.40
                                Behavior on opacity { NumberAnimation { duration: 180 } }

                                Behavior on implicitHeight { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }

                                Item {
                                    anchors.fill: parent
                                    clip: true
                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        spacing: 8

                                    Item {
                                        id: aiAdvHeader
                                        Layout.fillWidth: true
                                        height: 24

                                        RowLayout {
                                            anchors.fill: parent
                                            spacing: 8

                                            SvgIcon {
                                                name: "chevron_right"
                                                size: 14
                                                tint: root.textSecondary
                                                rotation: root.aiAdvancedExpanded ? 90 : 0
                                                Behavior on rotation { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                            }
                                            Text {
                                                text: "Advanced Paths & CLI"
                                                color: root.textPrimary
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            Item { Layout.fillWidth: true }
                                            Text {
                                                text: root.aiAdvancedExpanded ? "Hide" : "Show"
                                                color: root.textMuted
                                                font.pixelSize: 10
                                            }
                                        }

                                        MouseArea {
                                            anchors.fill: parent
                                            preventStealing: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.aiAdvancedExpanded = !root.aiAdvancedExpanded
                                        }
                                    }

                                    ColumnLayout {
                                        id: aiAdvContent
                                        Layout.fillWidth: true
                                        spacing: 8
                                        opacity: root.aiAdvancedExpanded ? 1.0 : 0.0
                                        visible: opacity > 0.01
                                        Behavior on opacity { NumberAnimation { duration: 180 } }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Rectangle { width: 8; height: 8; radius: 4; color: (root.hasService && SettingsService.memoryBrainExists) ? root.okGreen : root.warnAmber }
                                            Text { Layout.preferredWidth: 124; text: "Memory Brain Path"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassInput {
                                                Layout.fillWidth: true
                                                sourceText: root.hasService ? SettingsService.memoryBrainPath : ""
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) { if (root.hasService) SettingsService.setAiParam("memory_brain_path", v) }
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Rectangle { width: 8; height: 8; radius: 4; color: (root.hasService && SettingsService.model15bExists) ? root.okGreen : root.warnAmber }
                                            Text { Layout.preferredWidth: 124; text: "Gaming Model Path"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassInput {
                                                Layout.fillWidth: true
                                                sourceText: root.hasService ? SettingsService.model15bPath : ""
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) { if (root.hasService) SettingsService.setAiParam("model_1_5b_path", v) }
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Rectangle { width: 8; height: 8; radius: 4; color: (root.hasService && SettingsService.model3bExists) ? root.okGreen : root.warnAmber }
                                            Text { Layout.preferredWidth: 124; text: "Desktop Model Path"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassInput {
                                                Layout.fillWidth: true
                                                sourceText: root.hasService ? SettingsService.model3bPath : ""
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) { if (root.hasService) SettingsService.setAiParam("model_3b_path", v) }
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Rectangle { width: 8; height: 8; radius: 4; color: (root.hasService && SettingsService.model14bExists) ? root.okGreen : root.warnAmber }
                                            Text { Layout.preferredWidth: 124; text: "Dream Model Path"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassInput {
                                                Layout.fillWidth: true
                                                sourceText: root.hasService ? SettingsService.model14bPath : ""
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) { if (root.hasService) SettingsService.setAiParam("model_14b_path", v) }
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.preferredWidth: 132; text: "Cloud CLI Command"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassInput {
                                                Layout.fillWidth: true
                                                sourceText: root.hasService ? SettingsService.agyCliTemplate : ""
                                                commitOnFocusLoss: true
                                                onAcceptedValue: function(v) { if (root.hasService) SettingsService.setAiParam("agy_cli_template", v) }
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 10
                                            Text { text: "RAM Model Hot-Swap"; color: root.textSecondary; font.pixelSize: 11 }
                                            GlassToggle {
                                                checked: root.hasService ? SettingsService.shmHotswapEnabled : true
                                                onToggled: function(v) { if (root.hasService) SettingsService.setAiParam("shm_hotswap_enabled", v) }
                                            }
                                            Item { Layout.fillWidth: true }
                                            ActionPill {
                                                label: "Verify Files"
                                                iconName: "refresh"
                                                compact: true
                                                onClicked: { if (root.hasService) SettingsService.verifyAiPaths() }
                                            }
                                        }
                                    }
                                    }
                                }
                            }
                        }
                    }

                    // ---------------------------------------------------------
                    // TAB 6: System
                    // ---------------------------------------------------------
                    TabPage {
                        tabIndex: 6
                        contentHeight: tab5Col.implicitHeight

                        ColumnLayout {
                            id: tab5Col
                            width: parent.width
                            spacing: 10

                            GridLayout {
                                Layout.fillWidth: true
                                columns: 2
                                columnSpacing: 10
                                rowSpacing: 10

                                // Card 1: Window Tracker
                                GlassSurface {
                                    Layout.fillWidth: true
                                    height: 98
                                    radius: 14
                                    variant: "card"

                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 11
                                        spacing: 5
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: (root.hasService && SettingsService.kwinScriptInstalled) ? root.okGreen : root.warnAmber
                                            }
                                            Text { text: "Window Tracker"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        }
                                        Text {
                                            text: (root.hasService && SettingsService.kwinScriptInstalled)
                                                  ? ("Active - " + SettingsService.kwinWindowCount + " tracked window(s)")
                                                  : "Not installed"
                                            color: (root.hasService && SettingsService.kwinScriptInstalled) ? root.okGreen : root.warnAmber
                                            font.pixelSize: 11
                                        }
                                        Text {
                                            text: (root.hasService && SettingsService.kwinFullscreenActive)
                                                  ? ("Fullscreen app: " + SettingsService.kwinActiveAppClass)
                                                  : "No fullscreen app detected"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                // Card 2: Glass Renderer
                                GlassSurface {
                                    Layout.fillWidth: true
                                    height: 98
                                    radius: 14
                                    variant: "card"

                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 11
                                        spacing: 5
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: (root.hasService && SettingsService.shaderCompiledExists) ? root.okGreen : root.warnAmber
                                            }
                                            Text { text: "Glass Renderer"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        }
                                        Text {
                                            text: (root.hasService && SettingsService.shaderCompiledExists) ? "Ready" : "Fallback Mode"
                                            color: (root.hasService && SettingsService.shaderCompiledExists) ? root.okGreen : root.warnAmber
                                            font.pixelSize: 11
                                        }
                                        Text {
                                            text: root.hasService ? SettingsService.shaderModeLabel : "Wallpaper Refraction Shader"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                // Card 3: Audio System
                                GlassSurface {
                                    Layout.fillWidth: true
                                    height: 98
                                    radius: 14
                                    variant: "card"

                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 11
                                        spacing: 5
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: (root.hasService && SettingsService.pipewireAvailable) ? root.okGreen : root.warnAmber
                                            }
                                            Text { text: "Audio System"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        }
                                        Text {
                                            text: root.hasService ? SettingsService.pipewireSummary : "Checking..."
                                            color: (root.hasService && SettingsService.pipewireAvailable) ? root.okGreen : root.warnAmber
                                            font.pixelSize: 11
                                        }
                                        Text {
                                            text: (root.hasService && SettingsService.pipewireSinks.length > 0)
                                                  ? SettingsService.pipewireSinks[0]
                                                  : "Default system audio output"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                // Card 4: Widget Engine
                                GlassSurface {
                                    Layout.fillWidth: true
                                    height: 98
                                    radius: 14
                                    variant: "card"

                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 11
                                        spacing: 5
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: (root.hasService && SettingsService.ipcBusRunning) ? root.okGreen : root.textSecondary
                                            }
                                            Text { text: "Widget Engine"; color: root.textPrimary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        }
                                        Text {
                                            text: (root.hasService && SettingsService.ipcBusRunning) ? "Running" : "Standby"
                                            color: (root.hasService && SettingsService.ipcBusRunning) ? root.okGreen : root.textSecondary
                                            font.pixelSize: 11
                                        }
                                        Text {
                                            text: (root.hasService ? SettingsService.loadedPluginCount : 0) + " widgets loaded | AI: " + (root.aiEnabled ? "Active" : "Disabled")
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                    }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: (root.hasService && SettingsService.lastExportPath.length > 0)
                                          ? ("Saved report: " + SettingsService.lastExportPath)
                                          : "Export a privacy-safe diagnostic report"
                                    color: root.textMuted
                                    font.pixelSize: 10
                                    elide: Text.ElideMiddle
                                }
                                ActionPill {
                                    label: "Setup Wizard"
                                    iconName: "sparkle"
                                    tooltip: "Re-run the 6-step Shapeless setup assistant"
                                    onClicked: { if (root.hasService) SettingsService.openSetupWizard() }
                                }
                                ActionPill {
                                    label: "Reload Tracker"
                                    iconName: "refresh"
                                    onClicked: { if (root.hasService) SettingsService.reloadKwinTracker() }
                                }
                                ActionPill {
                                    label: "Export Report"
                                    iconName: "info_pulse"
                                    primary: true
                                    onClicked: { if (root.hasService) SettingsService.exportDiagnosticsLog() }
                                }
                            }

                            // Collapsible Technical Details Drawer
                            GlassSurface {
                                Layout.fillWidth: true
                                implicitHeight: sysTechHeader.height + (root.systemTechExpanded ? sysTechContent.implicitHeight + 14 : 0) + 16
                                radius: 14
                                variant: "card"
                                Behavior on implicitHeight { NumberAnimation { duration: 210; easing.type: Easing.OutCubic } }

                                Item {
                                    anchors.fill: parent
                                    clip: true
                                    ColumnLayout {
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        spacing: 6

                                    Item {
                                        id: sysTechHeader
                                        Layout.fillWidth: true
                                        height: 22

                                        RowLayout {
                                            anchors.fill: parent
                                            spacing: 8
                                            SvgIcon {
                                                name: "chevron_right"
                                                size: 13
                                                tint: root.textSecondary
                                                rotation: root.systemTechExpanded ? 90 : 0
                                                Behavior on rotation { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                            }
                                            Text {
                                                text: "Technical Details"
                                                color: root.textSecondary
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                            Item { Layout.fillWidth: true }
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            preventStealing: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.systemTechExpanded = !root.systemTechExpanded
                                        }
                                    }

                                    ColumnLayout {
                                        id: sysTechContent
                                        Layout.fillWidth: true
                                        spacing: 4
                                        opacity: root.systemTechExpanded ? 1.0 : 0.0
                                        visible: opacity > 0.01
                                        Behavior on opacity { NumberAnimation { duration: 160 } }

                                        Text {
                                            text: "Shader binary: " + (root.hasService ? SettingsService.shaderCompiledBytes : 0) + " bytes"
                                            color: root.textMuted
                                            font.pixelSize: 10
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "IPC socket: " + (root.hasService ? SettingsService.ipcSocketPath : "")
                                            color: root.textMuted
                                            font.pixelSize: 10
                                            elide: Text.ElideMiddle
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

        // =====================================================================
        // Floating Visual Color Picker Popover (SV Square + Hue Bar + Swatches)
        // =====================================================================
        Item {
            id: colorPickerOverlay
            anchors.fill: parent
            z: 950

            property bool open: false
            property string targetKey: ""
            property string pickerTitle: "Color Picker"
            property real hue: 0.13
            property real sat: 0.80
            property real val: 0.91
            property var swatches: []
            property real cardX: 320
            property real cardY: 160
            property double lastEmitMs: 0

            readonly property string currentHex: hsvToHex(hue, sat, val)
            readonly property color pureHueColor: Qt.hsva(hue, 1.0, 1.0, 1.0)

            visible: opacity > 0.01
            opacity: open ? 1.0 : 0.0
            Behavior on opacity { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

            Connections {
                target: root
                function onCurrentTabChanged() {
                    colorPickerOverlay.open = false
                }
            }

            function clamp01(x) {
                return Math.max(0.0, Math.min(1.0, x))
            }

            function toHex2(n) {
                var v = Math.max(0, Math.min(255, Math.round(n)))
                var s = v.toString(16)
                return s.length < 2 ? ("0" + s) : s
            }

            function hsvToHex(h, s, v) {
                var hh = ((h % 1.0) + 1.0) % 1.0
                var ss = clamp01(s)
                var vv = clamp01(v)
                var i = Math.floor(hh * 6.0)
                var f = hh * 6.0 - i
                var p = vv * (1.0 - ss)
                var q = vv * (1.0 - f * ss)
                var t = vv * (1.0 - (1.0 - f) * ss)
                var r = 0, g = 0, b = 0
                switch (i % 6) {
                    case 0: r = vv; g = t; b = p; break
                    case 1: r = q; g = vv; b = p; break
                    case 2: r = p; g = vv; b = t; break
                    case 3: r = p; g = q; b = vv; break
                    case 4: r = t; g = p; b = vv; break
                    case 5: r = vv; g = p; b = q; break
                }
                return "#" + toHex2(r * 255.0) + toHex2(g * 255.0) + toHex2(b * 255.0)
            }

            function loadFromHex(hexStr) {
                var clean = String(hexStr || "").trim()
                if (clean.length !== 7 || clean.charAt(0) !== "#") {
                    clean = "#e8c02e"
                }
                var r = parseInt(clean.slice(1, 3), 16) / 255.0
                var g = parseInt(clean.slice(3, 5), 16) / 255.0
                var b = parseInt(clean.slice(5, 7), 16) / 255.0
                if (isNaN(r) || isNaN(g) || isNaN(b)) {
                    r = 0.91; g = 0.75; b = 0.18
                }
                var maxC = Math.max(r, g, b)
                var minC = Math.min(r, g, b)
                var delta = maxC - minC
                var h = hue
                if (delta > 0.0001) {
                    if (maxC === r) {
                        h = ((g - b) / delta) % 6.0
                    } else if (maxC === g) {
                        h = (b - r) / delta + 2.0
                    } else {
                        h = (r - g) / delta + 4.0
                    }
                    h = h / 6.0
                    if (h < 0.0) h += 1.0
                }
                hue = clamp01(h)
                sat = maxC > 0.0001 ? clamp01(delta / maxC) : 0.0
                val = clamp01(maxC)
            }

            function applyCurrentColor(forceEmit) {
                var now = Date.now()
                if (!forceEmit && (now - lastEmitMs) < 36) {
                    return
                }
                lastEmitMs = now
                var hex = currentHex
                if (!root.hasService) {
                    return
                }
                if (targetKey === "surface_color_hex") {
                    SettingsService.setAppearanceParam("surface_color_hex", hex)
                } else if (targetKey === "accent_override_hex") {
                    SettingsService.previewBubbleColors(hex)
                }
            }

            function toggleFor(key, title, initialHex, anchorItem, swatchList) {
                if (open && targetKey === key) {
                    open = false
                    return
                }
                targetKey = key
                pickerTitle = title
                swatches = swatchList || []
                loadFromHex(initialHex)

                var cardW = 242
                var cardH = 274
                if (anchorItem) {
                    var pt = anchorItem.mapToItem(colorPickerOverlay, anchorItem.width + 10, -24)
                    var px = pt.x
                    var py = pt.y
                    if (px + cardW > colorPickerOverlay.width - 14) {
                        var leftPt = anchorItem.mapToItem(colorPickerOverlay, -cardW - 10, -24)
                        px = leftPt.x
                    }
                    cardX = Math.max(14, Math.min(colorPickerOverlay.width - cardW - 14, px))
                    cardY = Math.max(14, Math.min(colorPickerOverlay.height - cardH - 14, py))
                }
                open = true
            }

            // Click outside popover closes cleanly
            MouseArea {
                anchors.fill: parent
                enabled: colorPickerOverlay.open
                onClicked: colorPickerOverlay.open = false
            }

            GlassSurface {
                id: pickerCard
                x: colorPickerOverlay.cardX
                y: colorPickerOverlay.cardY
                width: 242
                height: 274
                radius: 16
                variant: "card"
                opacityMultiplier: 1.45

                // Backing shade so picker stays crisp & legible over translucent glass
                Rectangle {
                    anchors.fill: parent
                    radius: pickerCard.effectiveRadius
                    color: root.isLightMode
                           ? Qt.rgba(0.95, 0.96, 0.98, (pickerCard.uiStyle === "tactile_soft" || pickerCard.uiStyle === "obsidian_flat") ? 0.0 : 0.88)
                           : Qt.rgba(0.05, 0.07, 0.11, (pickerCard.uiStyle === "tactile_soft" || pickerCard.uiStyle === "obsidian_flat") ? 0.0 : 0.72)
                }

                // Absorb clicks inside popover card
                MouseArea {
                    anchors.fill: parent
                    onPressed: function(mouse) { mouse.accepted = true }
                }

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 10

                    // Header: Title + live preview swatch + Close button
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Rectangle {
                            width: 14
                            height: 14
                            radius: Math.min(7 * pickerCard.hostInnerRadiusScale, 7)
                            color: colorPickerOverlay.currentHex
                            border.width: 1
                            border.color: Qt.rgba(1.0, 1.0, 1.0, 0.45)
                        }

                        Text {
                            Layout.fillWidth: true
                            text: colorPickerOverlay.pickerTitle
                            color: root.textPrimary
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }

                        GlassSurface {
                            width: 22
                            height: 22
                            radius: 11
                            variant: "button"
                            hovered: pickerCloseMouse.containsMouse
                            pressed: pickerCloseMouse.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "close"
                                size: 11
                                tint: root.textSecondary
                            }

                            MouseArea {
                                id: pickerCloseMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: colorPickerOverlay.open = false
                            }
                        }
                    }

                    // 2D Saturation (X) x Value (Y) Color Field
                    Item {
                        id: svField
                        Layout.fillWidth: true
                        Layout.preferredHeight: 142

                        // Pure hue base
                        Rectangle {
                            anchors.fill: parent
                            radius: Math.min(10 * pickerCard.hostInnerRadiusScale, 16)
                            color: colorPickerOverlay.pureHueColor
                        }
                        // Horizontal white -> transparent (saturation)
                        Rectangle {
                            anchors.fill: parent
                            radius: Math.min(10 * pickerCard.hostInnerRadiusScale, 16)
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: "#FFFFFF" }
                                GradientStop { position: 1.0; color: Qt.rgba(1.0, 1.0, 1.0, 0.0) }
                            }
                        }
                        // Vertical transparent -> black (value)
                        Rectangle {
                            anchors.fill: parent
                            radius: Math.min(10 * pickerCard.hostInnerRadiusScale, 16)
                            border.width: 1
                            border.color: Qt.rgba(1.0, 1.0, 1.0, 0.16)
                            gradient: Gradient {
                                GradientStop { position: 0.0; color: Qt.rgba(0.0, 0.0, 0.0, 0.0) }
                                GradientStop { position: 1.0; color: "#000000" }
                            }
                        }

                        // Draggable circular crosshair handle
                        Rectangle {
                            width: 14
                            height: 14
                            radius: 7
                            x: Math.max(0, Math.min(svField.width - width, colorPickerOverlay.sat * svField.width - width * 0.5))
                            y: Math.max(0, Math.min(svField.height - height, (1.0 - colorPickerOverlay.val) * svField.height - height * 0.5))
                            color: colorPickerOverlay.currentHex
                            border.width: 2
                            border.color: "#FFFFFF"

                            Rectangle {
                                anchors.fill: parent
                                anchors.margins: -1
                                radius: width * 0.5
                                color: "transparent"
                                border.width: 1
                                border.color: Qt.rgba(0.0, 0.0, 0.0, 0.55)
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            preventStealing: true
                            cursorShape: Qt.CrossCursor
                            function pickAt(mx, my, commit) {
                                if (width <= 0 || height <= 0) return
                                colorPickerOverlay.sat = colorPickerOverlay.clamp01(mx / width)
                                colorPickerOverlay.val = colorPickerOverlay.clamp01(1.0 - (my / height))
                                colorPickerOverlay.applyCurrentColor(commit)
                            }
                            onPressed: function(mouse) { pickAt(mouse.x, mouse.y, true) }
                            onPositionChanged: function(mouse) { if (pressed) pickAt(mouse.x, mouse.y, false) }
                            onReleased: function(mouse) { pickAt(mouse.x, mouse.y, true) }
                        }
                    }

                    // Rainbow Hue Slider (no alpha slider, no duplicate text input)
                    Item {
                        id: hueBarArea
                        Layout.fillWidth: true
                        Layout.preferredHeight: 18

                        GlassSurface {
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width
                            height: 12
                            radius: 6
                            variant: "input"
                            recessed: true

                            Rectangle {
                                anchors.fill: parent
                                anchors.margins: 1.5
                                radius: Math.min((height * 0.5) * pickerCard.hostInnerRadiusScale, height * 0.5)
                                gradient: Gradient {
                                    orientation: Gradient.Horizontal
                                    GradientStop { position: 0.000; color: "#FF0000" }
                                    GradientStop { position: 0.167; color: "#FFFF00" }
                                    GradientStop { position: 0.333; color: "#00FF00" }
                                    GradientStop { position: 0.500; color: "#00FFFF" }
                                    GradientStop { position: 0.667; color: "#0000FF" }
                                    GradientStop { position: 0.833; color: "#FF00FF" }
                                    GradientStop { position: 1.000; color: "#FF0000" }
                                }
                            }
                        }

                        GlassSurface {
                            width: 16
                            height: 16
                            radius: 8
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.max(0, Math.min(hueBarArea.width - width, colorPickerOverlay.hue * (hueBarArea.width - width)))
                            variant: "button"
                            hovered: hueMouse.containsMouse
                            pressed: hueMouse.pressed

                            Rectangle {
                                anchors.centerIn: parent
                                width: 8
                                height: 8
                                radius: Math.min(4 * pickerCard.hostInnerRadiusScale, 4)
                                color: colorPickerOverlay.pureHueColor
                                border.width: 1
                                border.color: "#FFFFFF"
                            }
                        }

                        MouseArea {
                            id: hueMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            preventStealing: true
                            cursorShape: Qt.PointingHandCursor
                            function pickHue(mx, commit) {
                                if (width <= 0) return
                                colorPickerOverlay.hue = colorPickerOverlay.clamp01(mx / width)
                                colorPickerOverlay.applyCurrentColor(commit)
                            }
                            onPressed: function(mouse) { pickHue(mouse.x, true) }
                            onPositionChanged: function(mouse) { if (pressed) pickHue(mouse.x, false) }
                            onReleased: function(mouse) { pickHue(mouse.x, true) }
                        }
                    }

                    // Curated Swatches Grid (2 x 6)
                    Grid {
                        Layout.fillWidth: true
                        columns: 6
                        rowSpacing: 6
                        columnSpacing: 6

                        Repeater {
                            model: colorPickerOverlay.swatches
                            delegate: Rectangle {
                                required property string modelData
                                readonly property bool chosen: colorPickerOverlay.currentHex.toLowerCase() === modelData.toLowerCase()
                                width: 31
                                height: 20
                                radius: 6
                                color: modelData
                                border.width: chosen ? 2 : 1
                                border.color: chosen ? "#FFFFFF" : Qt.rgba(1.0, 1.0, 1.0, 0.22)

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        colorPickerOverlay.loadFromHex(modelData)
                                        colorPickerOverlay.applyCurrentColor(true)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // Native Wayland edge & bottom-right corner resize handles (frameless window)
        MouseArea {
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.topMargin: 18
            anchors.bottomMargin: 18
            width: 8
            cursorShape: Qt.SizeHorCursor
            onPressed: {
                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                    WidgetHost.beginSystemResize(Qt.RightEdge)
                }
            }
        }

        MouseArea {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.leftMargin: 18
            anchors.rightMargin: 18
            height: 8
            cursorShape: Qt.SizeVerCursor
            onPressed: {
                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                    WidgetHost.beginSystemResize(Qt.BottomEdge)
                }
            }
        }

        MouseArea {
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            width: 18
            height: 18
            cursorShape: Qt.SizeFDiagCursor
            onPressed: {
                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                    WidgetHost.beginSystemResize(Qt.RightEdge | Qt.BottomEdge)
                }
            }
        }
    }
}
