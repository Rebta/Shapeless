// Pure Vector SVG Icon Component (Zero Special Unicode Glyphs Rule)
// Loads monochromatic 24x24 SVGs from assets/icons/<name>.svg and tints via MultiEffect.
import QtQuick
import QtQuick.Effects

Item {
    id: root

    property string name: "play"
    property color tint: "#FFFFFF"
    property int size: 16
    property bool adaptToLightMode: true

    readonly property bool hostIsLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color effectiveTint: {
        if (!adaptToLightMode || !hostIsLightMode) {
            return tint
        }
        var r = tint.r
        var g = tint.g
        var b = tint.b
        var maxC = Math.max(r, Math.max(g, b))
        var minC = Math.min(r, Math.min(g, b))
        var sat = (maxC > 0.001) ? ((maxC - minC) / maxC) : 0.0
        var luma = 0.299 * r + 0.587 * g + 0.114 * b
        // Invert neutral light icons (whites / light slates) to crisp dark ink on light surfaces
        if (sat <= 0.22 && luma >= 0.52) {
            if (luma >= 0.86) return Qt.rgba(0.035, 0.055, 0.102, tint.a) // #090E1A
            if (luma >= 0.72) return Qt.rgba(0.078, 0.110, 0.169, tint.a) // #141C2B
            return Qt.rgba(0.149, 0.196, 0.271, tint.a) // #263245
        }
        // Deepen high-luminance saturated tints (e.g. bright yellow/cyan accents) for readability on light panels
        if (luma >= 0.62) {
            return Qt.darker(tint, 1.42)
        }
        return tint
    }

    implicitWidth: size
    implicitHeight: size
    width: size
    height: size

    Image {
        id: svgImage
        anchors.fill: parent
        source: (typeof AppPaths !== "undefined" && AppPaths)
                ? ("file://" + AppPaths.iconsDir + "/" + root.name + ".svg")
                : ("../../../assets/icons/" + root.name + ".svg")
        sourceSize: Qt.size(Math.max(16, root.size * 2), Math.max(16, root.size * 2))
        fillMode: Image.PreserveAspectFit
        smooth: true
        mipmap: true
        visible: false
    }

    MultiEffect {
        anchors.fill: svgImage
        source: svgImage
        colorization: 1.0
        colorizationColor: root.effectiveTint
    }
}

