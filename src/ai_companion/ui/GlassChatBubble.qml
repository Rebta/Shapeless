// Floating translucent glass chat bubble for Widget 07 (zero chat-box background).
// Uses unified GlassSurface for consistent tinted-glass & soft neuromorphic styling.
// Pure Vector SVG icons only - strictly pure ASCII.
import QtQuick
import "../../core/ui"

Item {
    id: root

    property string role: "assistant"  // "user" | "assistant"
    property string messageText: ""
    property string emote: "neutral"
    property bool hasArtifact: false
    property string artifactTitle: ""
    property string artifactMarkdown: ""

    readonly property bool isUser: root.role === "user"
    readonly property int maxBubbleWidth: Math.max(160, Math.round(width * 0.84))

    readonly property color accentTint: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.adaptiveAccent !== undefined)
        ? WidgetHost.adaptiveAccent
        : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
            ? ThemeTokens.accentColor
            : "#E8C02E")
    readonly property bool isLightMode: (typeof WidgetHost !== "undefined" && WidgetHost && WidgetHost.isLightMode === true)
    readonly property color textPrimary: isLightMode ? "#090E1A" : "#F8FAFC"
    readonly property color textSecondary: isLightMode ? "#141C2B" : "#E2E8F0"

    readonly property color outlineColor: isUser
        ? ((typeof ThemeTokens !== "undefined" && ThemeTokens)
           ? ThemeTokens.userBubbleOutline
           : Qt.rgba(227 / 255.0, 191 / 255.0, 73 / 255.0, 1.0))
        : ((typeof ThemeTokens !== "undefined" && ThemeTokens)
           ? ThemeTokens.aiBubbleOutline
           : Qt.rgba(160 / 255.0, 156 / 255.0, 240 / 255.0, 1.0))

    signal copyRequested(string text)
    signal expandArtifactRequested(string markdown, string title)

    width: 373
    implicitWidth: 373
    implicitHeight: bubbleRect.height + 8
    height: bubbleRect.height + 8

    TextMetrics {
        id: textMeasure
        font: bodyText.font
        text: root.messageText
    }

    GlassSurface {
        id: bubbleRect

        readonly property real contentCap: Math.max(80, root.maxBubbleWidth - 24)
        readonly property real computedW: Math.min(
            root.maxBubbleWidth,
            Math.max(hasArtifact ? 168 : 64, Math.ceil(textMeasure.advanceWidth) + 28)
        )

        width: computedW
        height: contentCol.implicitHeight + 18
        radius: 16
        variant: root.isUser ? "bubble_user" : "bubble_ai"
        tintColor: root.isUser ? root.accentTint : Qt.rgba(0.56, 0.52, 0.96, 1.0)
        borderColorOverride: Qt.rgba(root.outlineColor.r, root.outlineColor.g, root.outlineColor.b, 0.62)
        hovered: bubbleHover.hovered
        anchors.top: parent.top
        anchors.topMargin: 4
        anchors.right: root.isUser ? parent.right : undefined
        anchors.left: root.isUser ? undefined : parent.left

        HoverHandler {
            id: bubbleHover
        }

        Column {
            id: contentCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 10
            spacing: 6

            Text {
                id: bodyText
                width: parent.width
                text: root.messageText
                color: root.textPrimary
                font.pixelSize: 13
                font.weight: Font.Normal
                lineHeight: 1.25
                wrapMode: Text.Wrap
            }

            Row {
                id: actionRow
                anchors.right: parent.right
                spacing: 8
                visible: root.hasArtifact || bubbleHover.hovered
                opacity: root.hasArtifact ? 0.94 : (bubbleHover.hovered ? 0.88 : 0.0)

                Behavior on opacity {
                    NumberAnimation { duration: 140 }
                }

                GlassSurface {
                    visible: root.hasArtifact
                    height: 22
                    width: artifactLabel.implicitWidth + 32
                    radius: 8
                    variant: "pill"
                    tintColor: Qt.rgba(160 / 255.0, 156 / 255.0, 240 / 255.0, 1.0)
                    hovered: artifactBtnMouse.containsMouse
                    pressed: artifactBtnMouse.pressed

                    Row {
                        anchors.centerIn: parent
                        spacing: 4
                        SvgIcon {
                            name: "expand_drawer"
                            size: 12
                            tint: "#E2E8F0"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            id: artifactLabel
                            text: "Artifact"
                            color: root.textSecondary
                            font.pixelSize: 10
                            font.weight: Font.Medium
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: artifactBtnMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.expandArtifactRequested(root.artifactMarkdown, root.artifactTitle)
                    }
                    GlassTooltip {
                        text: "Open full code & markdown artifact drawer"
                        hovered: artifactBtnMouse.containsMouse && !artifactBtnMouse.pressed
                    }
                }

                GlassSurface {
                    width: 22
                    height: 22
                    radius: 8
                    variant: "button"
                    hovered: copyHover.containsMouse
                    pressed: copyHover.pressed

                    SvgIcon {
                        anchors.centerIn: parent
                        name: "copy"
                        size: 12
                        tint: "#E2E8F0"
                    }

                    MouseArea {
                        id: copyHover
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.copyRequested(root.messageText)
                    }
                    GlassTooltip {
                        text: "Copy message to clipboard"
                        hovered: copyHover.containsMouse && !copyHover.pressed
                    }
                }
            }
        }
    }
}
