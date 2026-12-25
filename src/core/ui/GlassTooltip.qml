// Lightweight Wayland-safe frosted glass hover tooltip.
// Pure ASCII, reparented into the top-most Window.contentItem overlay (z: 999999)
// so it ALWAYS floats above every UI element and is never clipped by parent containers.
import QtQuick
import QtQuick.Window

Item {
    id: tipHost
    property string text: ""
    property bool hovered: false
    property int delayMs: 380
    property bool preferBelow: false
    property real maxWidth: 240

    property bool _armed: false

    anchors.fill: parent

    // Resolve top-most visual root inside the widget QQuickView as headless fallback
    function rootBoundsItem() {
        var cur = tipHost
        while (cur && cur.parent) {
            cur = cur.parent
        }
        return cur
    }

    readonly property var _rootItem: rootBoundsItem()
    readonly property var _overlayRoot: (tipHost.Window.contentItem)
                                        ? tipHost.Window.contentItem
                                        : tipHost._rootItem

    function reposition() {
        var target = tipHost._overlayRoot
        if (!target) {
            return
        }
        var pt = tipHost.mapToItem(target, 0, 0)
        var rootW = (target.width > 0) ? target.width : 980
        var rootH = (target.height > 0) ? target.height : 680
        var pillW = tipPill.width
        var pillH = tipPill.height
        var showBelow = tipHost.preferBelow || (pt.y < pillH + 14)

        var desiredX = Math.round(pt.x + (tipHost.width - pillW) * 0.5)
        var minX = 6
        var maxX = Math.max(minX, rootW - pillW - 6)
        tipPill.x = Math.max(minX, Math.min(maxX, desiredX))

        var belowY = Math.round(pt.y + tipHost.height + 7)
        var aboveY = Math.round(pt.y - pillH - 7)
        var desiredY = showBelow ? belowY : aboveY
        var minY = 6
        var maxY = Math.max(minY, rootH - pillH - 6)
        tipPill.y = Math.max(minY, Math.min(maxY, desiredY))
    }

    onHoveredChanged: {
        if (hovered && text.length > 0 && visible) {
            reposition()
            showTimer.restart()
        } else {
            showTimer.stop()
            _armed = false
        }
    }

    onVisibleChanged: {
        if (!visible) {
            showTimer.stop()
            _armed = false
        }
    }

    onTextChanged: {
        if (text.length === 0) {
            showTimer.stop()
            _armed = false
        } else if (_armed) {
            reposition()
        }
    }

    Timer {
        id: showTimer
        interval: Math.max(0, tipHost.delayMs)
        repeat: false
        onTriggered: {
            if (tipHost.hovered && tipHost.visible && tipHost.text.length > 0) {
                tipHost.reposition()
                tipHost._armed = true
            }
        }
    }

    readonly property color accentColor: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
                                         ? WidgetHost.adaptiveAccent
                                         : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
                                            ? ThemeTokens.accentColor
                                            : "#E8C02E")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)

    GlassSurface {
        id: tipPill
        parent: tipHost._overlayRoot
        z: 999999
        visible: opacity > 0.01
        opacity: (tipHost._armed && tipHost.hovered && tipHost.visible && tipHost.text.length > 0) ? 1.0 : 0.0
        Behavior on opacity {
            NumberAnimation { duration: 130; easing.type: Easing.OutCubic }
        }

        width: Math.min(tipHost.maxWidth, Math.ceil(tipLabel.implicitWidth) + 18)
        height: Math.ceil(tipLabel.implicitHeight) + 12
        radius: 10
        variant: "card"
        tintColor: (uiStyle === "tactile_soft")
                   ? Qt.rgba(0, 0, 0, 0)
                   : (tipHost.isLightMode ? Qt.rgba(0.96, 0.97, 0.99, 0.94) : Qt.rgba(0.055, 0.070, 0.120, 0.90))
        borderColorOverride: Qt.rgba(tipHost.accentColor.r, tipHost.accentColor.g, tipHost.accentColor.b, 0.45)

        onWidthChanged: if (tipHost._armed) tipHost.reposition()
        onHeightChanged: if (tipHost._armed) tipHost.reposition()

        Text {
            id: tipLabel
            anchors.centerIn: parent
            width: Math.min(tipHost.maxWidth - 18, implicitWidth)
            text: tipHost.text
            color: tipHost.isLightMode ? "#090E1A" : "#F8FAFC"
            font.pixelSize: 10
            font.weight: Font.Medium
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignHCenter
        }
    }
}

