// Pure zero-alpha transparent Wayland surface for velocity-gated pointer hover sensing.
// Zero painted tint or border so KWin never renders dark boxes or outlines on desktop.
import QtQuick

Item {
    anchors.fill: parent

    HoverHandler {
        id: sensorHover
        onHoveredChanged: {
            if (typeof HotspotBridge !== "undefined" && HotspotBridge) {
                HotspotBridge.setHovered(hovered, point.position.x, point.position.y)
            }
        }
        onPointChanged: {
            if (hovered && typeof HotspotBridge !== "undefined" && HotspotBridge) {
                HotspotBridge.notifyMoved(point.position.x, point.position.y)
            }
        }
    }
}

