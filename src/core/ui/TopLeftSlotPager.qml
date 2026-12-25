// Dynamic Cluster Mutex Pager Pill (auto-adapts to ANY grouped spot on ANY screen)
// Shows N dots whenever 2+ widgets are grouped on the same spot; hides cleanly when solo or ungrouped.
// Click any dot or Alt+Scroll to morph-switch widgets; pulses accent/red on hidden unread/urgent badges.
import QtQuick

Item {
    id: root

    property var slots: [
        { widget_id: "02_anime_planning", active: true, has_pulse: false, urgent: false },
        { widget_id: "03_osu_profile", active: false, has_pulse: false, urgent: false },
        { widget_id: "04_steam_releases", active: false, has_pulse: false, urgent: false },
        { widget_id: "08_mailbox_notifications", active: false, has_pulse: false, urgent: false }
    ]
    property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                ? WidgetHost.adaptiveAccent
                                : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                   ? ThemeTokens.accentColor
                                   : "#e8c02e")

    readonly property bool hostClusterManaged: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.clusterManaged === true)
    readonly property var effectiveSlots: hostClusterManaged
                                          ? (WidgetHost.clusterSlots || [])
                                          : (slots || [])

    signal slotSelected(string widgetId)
    signal cycleRequested(int delta)

    visible: effectiveSlots.length > 1
    implicitWidth: visible ? pill.width : 0
    implicitHeight: visible ? pill.height : 0
    width: implicitWidth
    height: implicitHeight

    function slotTitle(item) {
        if (item && item.display_name && String(item.display_name).length > 0) {
            return String(item.display_name)
        }
        var wid = item ? String(item.widget_id || "") : ""
        if (wid === "01_clock_pomodoro") return "Clock & Pomodoro"
        if (wid === "02_anime_planning") return "Anime Planning"
        if (wid === "03_osu_profile") return "osu! Profile"
        if (wid === "04_steam_releases") return "Steam Library"
        if (wid === "05_market_portfolio") return "Market Portfolio"
        if (wid === "06_music_player") return "Music Player"
        if (wid === "07_ai_assistant") return "AI Companion"
        if (wid === "08_mailbox_notifications") return "Mailbox & Alerts"
        return wid
    }

    GlassSurface {
        id: pill
        visible: root.visible
        height: 18
        width: dotRow.implicitWidth + 16
        radius: 9
        variant: "pill"
        recessed: true

        Row {
            id: dotRow
            anchors.centerIn: parent
            spacing: 7

            Repeater {
                model: root.effectiveSlots

                Item {
                    width: modelData.active ? 16 : 7
                    height: 7

                    Behavior on width {
                        NumberAnimation { duration: 200; easing.type: Easing.OutCubic }
                    }

                    Rectangle {
                        id: dot
                        anchors.fill: parent
                        radius: Math.min(3.5 * pill.hostInnerRadiusScale, height * 0.5)
                        color: modelData.active
                               ? root.accentColor
                               : (modelData.urgent
                                  ? "#EF4444"
                                  : (modelData.has_pulse
                                     ? Qt.lighter(root.accentColor, 1.15)
                                     : (pill.hostIsLightMode
                                        ? Qt.rgba(0.06, 0.09, 0.16, 0.28)
                                        : Qt.rgba(1.0, 1.0, 1.0, 0.34))))

                        SequentialAnimation on opacity {
                            running: Boolean(modelData.has_pulse) && !Boolean(modelData.active)
                            loops: Animation.Infinite
                            NumberAnimation { from: 0.45; to: 1.0; duration: 700; easing.type: Easing.InOutSine }
                            NumberAnimation { from: 1.0; to: 0.45; duration: 700; easing.type: Easing.InOutSine }
                        }
                    }

                    MouseArea {
                        id: dotMouse
                        anchors.fill: parent
                        anchors.margins: -4
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: function(mouse) {
                            mouse.accepted = true
                            var wid = String(modelData.widget_id || "")
                            if (root.hostClusterManaged && typeof WidgetHost.selectClusterSlot === "function") {
                                WidgetHost.selectClusterSlot(wid)
                            } else {
                                root.slotSelected(wid)
                            }
                        }
                    }

                    GlassTooltip {
                        text: root.slotTitle(modelData) + (modelData.active ? " (Active)" : "")
                        hovered: dotMouse.containsMouse && !dotMouse.pressed
                        preferBelow: true
                    }
                }
            }
        }

        WheelHandler {
            acceptedModifiers: Qt.AltModifier
            onWheel: function(event) {
                var delta = event.angleDelta.y < 0 ? 1 : -1
                if (root.hostClusterManaged && typeof WidgetHost.cycleClusterSlot === "function") {
                    WidgetHost.cycleClusterSlot(delta)
                } else {
                    root.cycleRequested(delta)
                }
            }
        }
    }
}

