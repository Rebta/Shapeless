// Pure Vector SVG Icon Component (Zero Special Unicode Glyphs Rule)
// Loads monochromatic 24x24 SVGs from assets/icons/<name>.svg and tints via MultiEffect.
import QtQuick
import QtQuick.Effects

Item {
    id: root

    property string name: "play"
    property color tint: "#FFFFFF"
    property int size: 16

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
        colorizationColor: root.tint
    }
}

