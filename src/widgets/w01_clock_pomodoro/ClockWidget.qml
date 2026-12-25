// Widget 01: Clock + Pomodoro (W1 520x260, W1c 392x112, Downward Mitosis W2 520x300)
// Pure Vector SVG icons only via SvgIcon (zero special Unicode icon characters).
import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import "../../core/ui"

Item {
    id: root

    width: 520
    height: 576

    readonly property bool hasService: (typeof ClockService !== "undefined" && ClockService !== null)
    readonly property bool isCompact: hasService ? ClockService.isCompact : false
    readonly property bool isRunning: hasService ? ClockService.isRunning : false
    readonly property string phase: hasService ? ClockService.phase : "IDLE"
    readonly property string phaseLabel: hasService ? ClockService.phaseLabel : "READY"
    readonly property string countdownText: hasService ? ClockService.countdownText : "25:00"
    readonly property real gaugeProgress: hasService ? ClockService.progress : 0.0
    readonly property int streakCount: hasService ? ClockService.streakCount : 0
    readonly property int currentCycle: hasService ? ClockService.currentCycle : 1
    readonly property int dailyCompletedCount: hasService ? ClockService.dailyCompletedCount : 0
    readonly property int dailyTasksCompletedCount: hasService ? ClockService.dailyTasksCompletedCount : 0
    readonly property string activeTaskTitle: hasService ? ClockService.activeTaskTitle : "No active task"
    readonly property string hoursMinutes: hasService ? ClockService.hoursMinutes : "00:00"
    readonly property string secondsText: hasService ? ClockService.secondsText : ":00"
    readonly property string fullTimeText: hasService ? ClockService.fullTimeText : "00:00:00"
    readonly property string dateSubtitle: hasService ? ClockService.dateSubtitle : ""
    readonly property var taskList: hasService ? ClockService.tasks : []

    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#e8c02e")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textMuted: isLightMode ? "#263245" : "#94A3B8"
    readonly property color surfaceSubtle: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.07) : Qt.rgba(1.0, 1.0, 1.0, 0.08)
    readonly property color surfaceBorder: isLightMode ? Qt.rgba(0.06, 0.09, 0.16, 0.16) : Qt.rgba(1.0, 1.0, 1.0, 0.16)

    property bool mitosisOpen: false
    property bool _windowWasActive: false

    function closeMitosis() {
        mitosisOpen = false
        if (newTaskInput.activeFocus) {
            newTaskInput.focus = false
        }
        if (typeof WidgetHost !== "undefined" && WidgetHost) {
            WidgetHost.setKeyboardInteractive(false)
        }
    }

    function submitNewTask() {
        var text = newTaskInput.text.trim()
        if (text.length > 0 && hasService) {
            ClockService.addTask(text, 1)
            newTaskInput.text = ""
        }
    }

    onIsCompactChanged: {
        if (isCompact && mitosisOpen) {
            closeMitosis()
        }
    }

    onGaugeProgressChanged: {
        w1GaugeCanvas.requestPaint()
        w1cGaugeCanvas.requestPaint()
    }
    onPhaseChanged: {
        w1GaugeCanvas.requestPaint()
        w1cGaugeCanvas.requestPaint()
    }
    onAccentColorChanged: {
        w1GaugeCanvas.requestPaint()
        w1cGaugeCanvas.requestPaint()
    }

    Connections {
        target: root.Window.window
        ignoreUnknownSignals: true
        function onActiveChanged() {
            var win = root.Window.window
            if (!win) {
                return
            }
            if (win.active) {
                root._windowWasActive = true
            } else if (root._windowWasActive && root.mitosisOpen) {
                root._windowWasActive = false
                root.closeMitosis()
            }
        }
    }

    readonly property string anchorZone: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.anchorZone)
                                         ? String(WidgetHost.anchorZone)
                                         : "top_center"
    readonly property bool alignRight: anchorZone === "top_right" || anchorZone === "right_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterX: anchorZone === "top_center" || anchorZone === "center" || anchorZone === "bottom_center"
    readonly property bool alignBottom: anchorZone === "bottom_left" || anchorZone === "bottom_center" || anchorZone === "bottom_right"
    readonly property bool alignCenterY: anchorZone === "left_center" || anchorZone === "center" || anchorZone === "right_center"

    readonly property int w1Y: alignBottom ? 316 : 0
    readonly property int w2Y: alignBottom ? 0 : 276
    readonly property int w1cX: alignRight ? 128 : (alignCenterX ? 64 : 0)
    readonly property int w1cY: alignBottom ? 464 : (alignCenterY ? 232 : 0)

    RefractivePanel {
        id: glassPanel
        anchors.fill: parent
        widgetId: "01_clock_pomodoro"
        isCompact: root.isCompact
        mitosisProgress: (!root.isCompact && root.mitosisOpen) ? 1.0 : 0.0

        // Anchor-aware primary & compact positioning (flips W2 UPWARD on bottom zones!)
        primaryRect: root.isCompact
                     ? Qt.rect(root.w1cX, root.w1cY, 392, 112)
                     : Qt.rect(0, root.w1Y, 520, 260)

        childRect2: (!root.isCompact && root.mitosisOpen)
                    ? Qt.rect(0, root.w2Y, 520, 300)
                    : Qt.rect(0, 0, 0, 0)

        // Outside-click area inside surface (gap / margins) collapses W2
        MouseArea {
            anchors.fill: parent
            enabled: root.mitosisOpen
            onClicked: root.closeMitosis()
        }

        // =================================================================
        // W1: Expanded Wallpaper Mode (520 x 260, R=25px)
        // =================================================================
        Item {
            id: w1Container
            x: 0
            y: root.w1Y
            width: 520
            height: 260
            visible: !root.isCompact

            // Body click anywhere outside transport buttons toggles downward W2
            MouseArea {
                id: w1BodyClickArea
                anchors.fill: parent
                onClicked: {
                    root.mitosisOpen = !root.mitosisOpen
                }
            }

            // Dynamic cluster pager pill (auto-visible only when grouped with 1+ other widgets)
            TopLeftSlotPager {
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.topMargin: 12
                anchors.rightMargin: 18
                z: 12
                slots: []
                accentColor: root.accentColor
            }

            // Z1: Tallest Panel on the LEFT (200 x 220 px) - Sculpted Neumorphic Pomodoro Dial
            Item {
                id: z1RadialPanel
                x: 20
                y: 20
                width: 200
                height: 220

                // Layer 1: Outer raised circular bezel
                GlassSurface {
                    id: w1DialOuter
                    width: 200
                    height: 200
                    radius: 100
                    anchors.centerIn: parent
                    variant: "card"
                    onNeuroAmountChanged: w1GaugeCanvas.requestPaint()
                    onUiStyleChanged: w1GaugeCanvas.requestPaint()
                    onHostIsLightModeChanged: w1GaugeCanvas.requestPaint()
                }

                // Layer 2: Carved recessed circular track groove
                GlassSurface {
                    id: w1DialGroove
                    width: 178
                    height: 178
                    radius: 89
                    anchors.centerIn: parent
                    variant: "input"
                    recessed: true
                }

                // Layer 3: Glowing progress arc nestled inside the carved groove
                Canvas {
                    id: w1GaugeCanvas
                    width: 200
                    height: 200
                    anchors.centerIn: parent
                    onPaint: {
                        var ctx = getContext("2d")
                        ctx.reset()
                        var cx = width / 2
                        var cy = height / 2
                        var radius = 79.5
                        var strokeW = 10
                        var startAngle = -Math.PI / 2
                        var progress = Math.max(0.0, Math.min(1.0, root.gaugeProgress))
                        var isBreak = (root.phase === "SHORT_BREAK" || root.phase === "LONG_BREAK")
                        var arcCol = isBreak ? Qt.color(root.isLightMode ? "#0369A1" : "#38BDF8") : Qt.color(root.accentColor)
                        var neuro = w1DialOuter.neuroAmount

                        // Subtle base groove highlight (adapts cleanly to dark & light modes)
                        ctx.beginPath()
                        ctx.arc(cx, cy, radius, 0, Math.PI * 2, false)
                        ctx.lineWidth = strokeW
                        ctx.strokeStyle = root.isLightMode
                                          ? ((neuro > 0.05) ? "rgba(15, 23, 42, 0.06)" : "rgba(15, 23, 42, 0.14)")
                                          : ((neuro > 0.05) ? "rgba(255, 255, 255, 0.05)" : "rgba(255, 255, 255, 0.14)")
                        ctx.stroke()

                        if (progress > 0.001) {
                            var endAngle = startAngle + (Math.PI * 2 * progress)

                            // Soft outer halo glow inside the carved channel
                            ctx.beginPath()
                            ctx.arc(cx, cy, radius, startAngle, endAngle, false)
                            ctx.lineWidth = strokeW + 4.5
                            ctx.lineCap = "round"
                            ctx.strokeStyle = Qt.rgba(arcCol.r, arcCol.g, arcCol.b, 0.24).toString()
                            ctx.stroke()

                            // Primary rounded progress arc
                            ctx.beginPath()
                            ctx.arc(cx, cy, radius, startAngle, endAngle, false)
                            ctx.lineWidth = strokeW
                            ctx.lineCap = "round"
                            ctx.strokeStyle = arcCol.toString()
                            ctx.stroke()

                            // Delicate specular core highlight on the arc leading tip
                            var tipX = cx + Math.cos(endAngle) * radius
                            var tipY = cy + Math.sin(endAngle) * radius
                            ctx.beginPath()
                            ctx.arc(tipX, tipY, 2.4, 0, Math.PI * 2, false)
                            ctx.fillStyle = "rgba(255, 255, 255, 0.80)"
                            ctx.fill()
                        } else {
                            // Subtle 12-o'clock index pip inside the carved groove when idle
                            ctx.beginPath()
                            ctx.arc(cx, cy - radius, 3.0, 0, Math.PI * 2, false)
                            ctx.fillStyle = Qt.rgba(arcCol.r, arcCol.g, arcCol.b, 0.65).toString()
                            ctx.fill()
                        }
                    }
                    Component.onCompleted: requestPaint()
                }

                // Layer 4: Raised center circular dial cap (matches classic Soft UI knob/dial)
                GlassSurface {
                    id: w1DialInner
                    width: 140
                    height: 140
                    radius: 70
                    anchors.centerIn: parent
                    variant: "button"
                    hovered: w1DialHover.hovered

                    HoverHandler {
                        id: w1DialHover
                    }

                    Column {
                        anchors.centerIn: parent
                        spacing: 2
                        width: 118

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: root.countdownText
                            color: root.textPrimary
                            font.family: "monospace"
                            font.pixelSize: 30
                            font.bold: true
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: root.phaseLabel
                            color: root.accentColor
                            font.pixelSize: 10
                            font.bold: true
                            font.letterSpacing: 1.1
                        }

                        Text {
                            width: 108
                            anchors.horizontalCenter: parent.horizontalCenter
                            horizontalAlignment: Text.AlignHCenter
                            text: root.activeTaskTitle
                            color: root.textMuted
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                    }
                }
            }

            // Z2: Right Top (260 x 110 px) - 68pt Clock + :SS + Date Subtitle
            Item {
                id: z2ClockPanel
                x: 240
                y: 20
                width: 260
                height: 110

                Column {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4

                    Row {
                        spacing: 6
                        anchors.left: parent.left

                        Text {
                            text: root.hoursMinutes
                            color: root.textPrimary
                            font.pixelSize: 64
                            font.bold: true
                            lineHeight: 0.9
                        }

                        Text {
                            anchors.baseline: parent.children[0].baseline
                            text: root.secondsText
                            color: root.textMuted
                            font.family: "monospace"
                            font.pixelSize: 30
                            font.bold: true
                        }
                    }

                    Text {
                        width: parent.width
                        text: root.dateSubtitle
                        color: root.textMuted
                        font.pixelSize: 11
                        font.letterSpacing: 0.6
                        elide: Text.ElideRight
                    }
                }
            }

            // Z3: Right Bottom (260 x 94 px) - 4-Cycle Streak Pills + SVG Transport Controls
            Item {
                id: z3ControlsPanel
                x: 240
                y: 146
                width: 260
                height: 94

                Column {
                    anchors.fill: parent
                    spacing: 10

                    // 4-Cycle Pomodoro Streak Pills
                    Row {
                        width: parent.width
                        spacing: 6

                        Repeater {
                            model: 4
                            delegate: GlassSurface {
                                required property int index
                                readonly property int cycleNum: index + 1
                                readonly property bool isCompleted: cycleNum <= root.streakCount
                                readonly property bool isCurrent: (cycleNum === root.currentCycle) && root.phase === "FOCUS"

                                width: 60
                                height: 24
                                radius: 8
                                variant: "pill"
                                active: isCompleted || isCurrent
                                tintColor: isCompleted ? root.accentColor : Qt.rgba(0, 0, 0, 0)

                                Text {
                                    anchors.centerIn: parent
                                    text: "POM #" + cycleNum
                                    color: root.textPrimary
                                    font.pixelSize: 10
                                    font.bold: true
                                }
                            }
                        }
                    }

                    // 3 SVG Transport Buttons (Play/Pause, Reset, Skip)
                    Row {
                        width: parent.width
                        spacing: 8

                        // Play / Pause
                        GlassSurface {
                            width: 108
                            height: 44
                            radius: 12
                            variant: "button"
                            active: true
                            tintColor: root.accentColor
                            hovered: playMouse.containsMouse
                            pressed: playMouse.pressed

                            Row {
                                anchors.centerIn: parent
                                spacing: 6

                                SvgIcon {
                                    name: root.isRunning ? "pause" : "play"
                                    size: 16
                                    tint: "#F8FAFC"
                                    anchors.verticalCenter: parent.verticalCenter
                                }

                                Text {
                                    text: root.isRunning ? "PAUSE" : "START"
                                    color: root.textPrimary
                                    font.pixelSize: 12
                                    font.bold: true
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }

                            MouseArea {
                                id: playMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: function(mouse) {
                                    mouse.accepted = true
                                    if (root.hasService) {
                                        ClockService.togglePlayPause()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: root.isRunning ? "Pause Pomodoro timer" : "Start Pomodoro timer"
                                hovered: playMouse.containsMouse && !playMouse.pressed
                            }
                        }

                        // Reset
                        GlassSurface {
                            width: 68
                            height: 44
                            radius: 12
                            variant: "button"
                            hovered: resetMouse.containsMouse
                            pressed: resetMouse.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "reset"
                                size: 18
                                tint: root.textPrimary
                            }

                            MouseArea {
                                id: resetMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: function(mouse) {
                                    mouse.accepted = true
                                    if (root.hasService) {
                                        ClockService.resetTimer()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: "Reset current Pomodoro phase"
                                hovered: resetMouse.containsMouse && !resetMouse.pressed
                            }
                        }

                        // Skip
                        GlassSurface {
                            width: 68
                            height: 44
                            radius: 12
                            variant: "button"
                            hovered: skipMouse.containsMouse
                            pressed: skipMouse.pressed

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "skip_next"
                                size: 18
                                tint: root.textPrimary
                            }

                            MouseArea {
                                id: skipMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: function(mouse) {
                                    mouse.accepted = true
                                    if (root.hasService) {
                                        ClockService.skipPhase()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: "Skip to next focus or break phase"
                                hovered: skipMouse.containsMouse && !skipMouse.pressed
                            }
                        }
                    }
                }
            }
        }

        // =================================================================
        // W1c: Compact Over-Window Mini Mode (392 x 112, R=15px, Pad=16px)
        // =================================================================
        Item {
            id: w1cContainer
            x: root.w1cX
            y: root.w1cY
            width: 392
            height: 112
            visible: root.isCompact

            Item {
                anchors.fill: parent
                anchors.margins: 16

                // Left 80x80 Sculpted Neumorphic Radial Ring
                Item {
                    id: w1cGaugeBox
                    width: 80
                    height: 80
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter

                    GlassSurface {
                        id: w1cDialOuter
                        anchors.fill: parent
                        radius: 40
                        variant: "card"
                        onNeuroAmountChanged: w1cGaugeCanvas.requestPaint()
                        onUiStyleChanged: w1cGaugeCanvas.requestPaint()
                    }

                    GlassSurface {
                        width: 70
                        height: 70
                        radius: 35
                        anchors.centerIn: parent
                        variant: "input"
                        recessed: true
                    }

                    Canvas {
                        id: w1cGaugeCanvas
                        anchors.fill: parent
                        onPaint: {
                            var ctx = getContext("2d")
                            ctx.reset()
                            var cx = width / 2
                            var cy = height / 2
                            var radius = 30.5
                            var strokeW = 5.5
                            var startAngle = -Math.PI / 2
                            var progress = Math.max(0.0, Math.min(1.0, root.gaugeProgress))
                            var isBreak = (root.phase === "SHORT_BREAK" || root.phase === "LONG_BREAK")
                            var arcCol = isBreak ? Qt.color(root.isLightMode ? "#0369A1" : "#38BDF8") : Qt.color(root.accentColor)

                            ctx.beginPath()
                            ctx.arc(cx, cy, radius, 0, Math.PI * 2, false)
                            ctx.lineWidth = strokeW
                            ctx.strokeStyle = (w1cDialOuter.neuroAmount > 0.05)
                                              ? "rgba(255, 255, 255, 0.05)"
                                              : "rgba(255, 255, 255, 0.14)"
                            ctx.stroke()

                            if (progress > 0.001) {
                                var endAngle = startAngle + (Math.PI * 2 * progress)
                                ctx.beginPath()
                                ctx.arc(cx, cy, radius, startAngle, endAngle, false)
                                ctx.lineWidth = strokeW + 2.5
                                ctx.lineCap = "round"
                                ctx.strokeStyle = Qt.rgba(arcCol.r, arcCol.g, arcCol.b, 0.24).toString()
                                ctx.stroke()

                                ctx.beginPath()
                                ctx.arc(cx, cy, radius, startAngle, endAngle, false)
                                ctx.lineWidth = strokeW
                                ctx.lineCap = "round"
                                ctx.strokeStyle = arcCol.toString()
                                ctx.stroke()
                            } else {
                                ctx.beginPath()
                                ctx.arc(cx, cy - radius, 2.0, 0, Math.PI * 2, false)
                                ctx.fillStyle = Qt.rgba(arcCol.r, arcCol.g, arcCol.b, 0.65).toString()
                                ctx.fill()
                            }
                        }
                        Component.onCompleted: requestPaint()
                    }

                    GlassSurface {
                        width: 52
                        height: 52
                        radius: 26
                        anchors.centerIn: parent
                        variant: "button"

                        Text {
                            anchors.centerIn: parent
                            text: root.countdownText
                            color: root.textPrimary
                            font.family: "monospace"
                            font.pixelSize: 13
                            font.bold: true
                        }
                    }
                }

                // Right Clock + Streak Status + Mini Controls
                Column {
                    anchors.left: w1cGaugeBox.right
                    anchors.leftMargin: 14
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4

                    Text {
                        text: root.phase + " #" + root.currentCycle
                        color: root.accentColor
                        font.pixelSize: 11
                        font.bold: true
                        font.letterSpacing: 0.8
                    }

                    Row {
                        width: parent.width
                        spacing: 10

                        Text {
                            text: root.fullTimeText
                            color: root.textPrimary
                            font.family: "monospace"
                            font.pixelSize: 26
                            font.bold: true
                            anchors.verticalCenter: parent.verticalCenter
                        }

                        // Compact Play/Pause
                        GlassSurface {
                            width: 30
                            height: 30
                            radius: 8
                            variant: "button"
                            active: true
                            tintColor: root.accentColor
                            hovered: w1cPlayMouse.containsMouse
                            pressed: w1cPlayMouse.pressed
                            anchors.verticalCenter: parent.verticalCenter

                            SvgIcon {
                                anchors.centerIn: parent
                                name: root.isRunning ? "pause" : "play"
                                size: 14
                                tint: "#F8FAFC"
                            }

                            MouseArea {
                                id: w1cPlayMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.hasService) {
                                        ClockService.togglePlayPause()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: root.isRunning ? "Pause Pomodoro timer" : "Start Pomodoro timer"
                                hovered: w1cPlayMouse.containsMouse && !w1cPlayMouse.pressed
                            }
                        }

                        // Compact Skip
                        GlassSurface {
                            width: 30
                            height: 30
                            radius: 8
                            variant: "button"
                            hovered: w1cSkipMouse.containsMouse
                            pressed: w1cSkipMouse.pressed
                            anchors.verticalCenter: parent.verticalCenter

                            SvgIcon {
                                anchors.centerIn: parent
                                name: "skip_next"
                                size: 14
                                tint: root.textPrimary
                            }

                            MouseArea {
                                id: w1cSkipMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.hasService) {
                                        ClockService.skipPhase()
                                    }
                                }
                            }
                            GlassTooltip {
                                text: "Skip to next phase"
                                hovered: w1cSkipMouse.containsMouse && !w1cSkipMouse.pressed
                            }
                        }
                    }
                }
            }
        }

        // =================================================================
        // W2: Dynamic Upward/Downward Click-Mitosis Task Queue (520 x 300)
        // =================================================================
        Item {
            id: w2TaskDrawerClip
            x: glassPanel.effectiveRect2.x
            y: glassPanel.effectiveRect2.y
            width: glassPanel.effectiveRect2.width
            height: glassPanel.effectiveRect2.height
            clip: glassPanel.effectiveChild2Progress < 0.995
            opacity: glassPanel.child2ContentOpacity
            visible: !root.isCompact && glassPanel.effectiveChild2Progress > 0.01

            Item {
                id: w2TaskDrawer
                x: 0
                y: root.alignBottom ? 0 : (parent.height - 300)
                width: 520
                height: 300

                // Absorb clicks inside W2 so outside-click handler does not trigger
                MouseArea {
                    anchors.fill: parent
                    onClicked: function(mouse) {
                        mouse.accepted = true
                    }
                }

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 8

                // Header
                RowLayout {
                    Layout.fillWidth: true

                    Text {
                        text: "POMODORO TASK QUEUE"
                        color: root.textPrimary
                        font.pixelSize: 12
                        font.bold: true
                        font.letterSpacing: 0.9
                        Layout.fillWidth: true
                    }

                    Text {
                        text: root.dailyCompletedCount > 0
                              ? ("TODAY: " + root.dailyTasksCompletedCount + " DONE (" + root.dailyCompletedCount + " POM)")
                              : ("TODAY: " + root.dailyTasksCompletedCount + " DONE")
                        color: root.accentColor
                        font.pixelSize: 11
                        font.bold: true
                    }
                }

                // Task List
                ListView {
                    id: taskListView
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 5
                    topMargin: 3
                    bottomMargin: 4
                    model: root.taskList

                    delegate: GlassSurface {
                        required property var modelData
                        x: 4
                        width: taskListView.width - 8
                        height: 28
                        radius: 8
                        variant: "card"

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            spacing: 8

                            // Checkbox button
                            GlassSurface {
                                width: 18
                                height: 18
                                radius: 5
                                variant: "button"
                                recessed: !Boolean(modelData.completed)
                                active: Boolean(modelData.completed)
                                tintColor: modelData.completed ? root.accentColor : Qt.rgba(0, 0, 0, 0)
                                hovered: taskCheckMouse.containsMouse
                                pressed: taskCheckMouse.pressed

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "check"
                                    size: 12
                                    tint: "#FFFFFF"
                                    visible: Boolean(modelData.completed)
                                }

                                MouseArea {
                                    id: taskCheckMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.hasService) {
                                            ClockService.toggleTask(modelData.id)
                                        }
                                    }
                                }
                                GlassTooltip {
                                    text: modelData.completed ? "Mark task incomplete" : "Mark task complete"
                                    hovered: taskCheckMouse.containsMouse && !taskCheckMouse.pressed
                                }
                            }

                            // Title
                            Text {
                                Layout.fillWidth: true
                                text: modelData.title
                                color: modelData.completed ? root.textMuted : root.textPrimary
                                font.pixelSize: 12
                                font.strikeout: Boolean(modelData.completed)
                                elide: Text.ElideRight
                            }

                            // Cycle Counter
                            Text {
                                text: modelData.done_cycles + "/" + modelData.est_cycles
                                color: root.textMuted
                                font.family: "monospace"
                                font.pixelSize: 11
                            }

                            // Delete button
                            Item {
                                width: 20
                                height: 20

                                SvgIcon {
                                    anchors.centerIn: parent
                                    name: "trash"
                                    size: 13
                                    tint: root.textMuted
                                }

                                MouseArea {
                                    id: taskDeleteMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.hasService) {
                                            ClockService.deleteTask(modelData.id)
                                        }
                                    }
                                }
                                GlassTooltip {
                                    text: "Delete task"
                                    hovered: taskDeleteMouse.containsMouse && !taskDeleteMouse.pressed
                                }
                            }
                        }
                    }
                }

                // Quick-add input row
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    GlassSurface {
                        Layout.fillWidth: true
                        height: 30
                        radius: 8
                        variant: "input"
                        recessed: true
                        active: newTaskInput.activeFocus

                        TextInput {
                            id: newTaskInput
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            verticalAlignment: TextInput.AlignVCenter
                            color: root.textPrimary
                            font.pixelSize: 12
                            clip: true

                            Text {
                                anchors.fill: parent
                                verticalAlignment: Text.AlignVCenter
                                text: "Add Pomodoro task..."
                                color: root.textMuted
                                font.pixelSize: 12
                                visible: newTaskInput.text.length === 0 && !newTaskInput.activeFocus
                            }

                            onActiveFocusChanged: {
                                if (typeof WidgetHost !== "undefined" && WidgetHost) {
                                    WidgetHost.setKeyboardInteractive(activeFocus)
                                }
                            }

                            onAccepted: root.submitNewTask()
                        }
                    }

                    GlassSurface {
                        width: 34
                        height: 30
                        radius: 8
                        variant: "button"
                        active: true
                        tintColor: root.accentColor
                        hovered: addTaskMouse.containsMouse
                        pressed: addTaskMouse.pressed

                        SvgIcon {
                            anchors.centerIn: parent
                            name: "plus"
                            size: 15
                            tint: "#FFFFFF"
                        }

                        MouseArea {
                            id: addTaskMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.submitNewTask()
                        }
                        GlassTooltip {
                            text: "Add task to Pomodoro queue"
                            hovered: addTaskMouse.containsMouse && !addTaskMouse.pressed
                        }
                    }
                }
            }
            }
        }
    }
}
