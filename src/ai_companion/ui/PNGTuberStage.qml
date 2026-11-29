// Track 2 24fps 5-Layer PNGTuber Stage (405x720, 600x1067 aspect preserved).
// Pure Vector SVG / PNG assets only - zero special Unicode icon glyphs.
import QtQuick
import "../../core/ui"

Item {
    id: root

    width: 405
    height: 720
    implicitWidth: 405
    implicitHeight: 720
    clip: true

    property var bridge: (typeof AiCompanionBridge !== "undefined" && AiCompanionBridge) ? AiCompanionBridge : null
    property string emote: bridge ? bridge.currentEmote : "neutral"
    property string mouthState: bridge ? bridge.mouthState : "closed"
    property bool isSpeaking: bridge ? bridge.isSpeaking : false
    property real rmsLevel: bridge ? bridge.rmsLevel : 0.0
    property bool clauseBoundary: bridge ? bridge.clauseBoundary : false
    property string manifestJson: bridge ? bridge.manifestJson : ""
    property string avatarBaseDir: bridge ? bridge.avatarBaseDir : ""
    property string fallbackCutoutPath: bridge ? bridge.fallbackCutoutPath : "../../../assets/avatar/reference/ai_avatar_cutout.png"
    property bool showDebugBadge: true
    property bool debugBadgeExpanded: false

    // Default Hub-and-Spoke 5-Pose -> 16-Emotion map (overridden by manifestJson when loaded)
    readonly property var defaultEmotions: ({
        "joy":           { "pose": "pose1_energetic", "face": "p1_joy",           "mouth_set": "upright",       "fx": "sparkles",      "prop": null },
        "confident":     { "pose": "pose1_energetic", "face": "p1_confident",     "mouth_set": "upright",       "fx": "sparkles",      "prop": null },
        "laughing":      { "pose": "pose1_energetic", "face": "p1_laughing",      "mouth_set": "upright",       "fx": "sparkles",      "prop": null },
        "hyped":         { "pose": "pose1_energetic", "face": "p1_hyped",         "mouth_set": "upright",       "fx": "sparkles",      "prop": null },
        "thinking":      { "pose": "pose2_headtilt",  "face": "p2_thinking",      "mouth_set": "tilt",          "fx": null,            "prop": null },
        "curious":       { "pose": "pose2_headtilt",  "face": "p2_curious",       "mouth_set": "tilt",          "fx": "question_mark", "prop": null },
        "confused":      { "pose": "pose2_headtilt",  "face": "p2_confused",      "mouth_set": "tilt",          "fx": "question_mark", "prop": null },
        "unsure":        { "pose": "pose2_headtilt",  "face": "p2_unsure",        "mouth_set": "sad",           "fx": "sweatdrop",     "prop": null },
        "neutral":       { "pose": "pose3_neutral",   "face": "p3_neutral",       "mouth_set": "upright",       "fx": null,            "prop": null },
        "assured":       { "pose": "pose3_neutral",   "face": "p3_assured",       "mouth_set": "upright",       "fx": null,            "prop": null },
        "sadness":       { "pose": "pose3_neutral",   "face": "p3_sadness",       "mouth_set": "sad",           "fx": null,            "prop": null },
        "ironic":        { "pose": "pose4_teacup",    "face": "p4_ironic",        "mouth_set": "teasip",        "fx": null,            "prop": "teacup_starry" },
        "smug":          { "pose": "pose4_teacup",    "face": "p4_smug",          "mouth_set": "smug",          "fx": null,            "prop": "teacup_starry" },
        "surprised":     { "pose": "pose5_reactive",  "face": "p5_surprised",     "mouth_set": "reactive",      "fx": "shock_lines",   "prop": null },
        "flabbergasted": { "pose": "pose5_reactive",  "face": "p5_flabbergasted", "mouth_set": "flabbergasted", "fx": "shock_lines",   "prop": null },
        "anger":         { "pose": "pose5_reactive",  "face": "p5_anger",         "mouth_set": "anger",         "fx": "anger_vein",    "prop": null }
    })

    readonly property var parsedManifest: {
        if (!root.manifestJson) {
            return null
        }
        try {
            return JSON.parse(root.manifestJson)
        } catch (e) {
            return null
        }
    }

    readonly property var emotionMap: (parsedManifest && parsedManifest.emotions)
                                      ? parsedManifest.emotions
                                      : defaultEmotions

    readonly property bool hasPoseAssets: bridge ? bridge.fileExists("poses/pose3_neutral.png") : false
    readonly property string hairLoopFolder: {
        if (bridge && bridge.fileExists("hair_loop_24f/back_hair_01.png")) {
            return "hair_loop_24f"
        }
        if (bridge && bridge.fileExists("hair_loop/back_hair_01.png")) {
            return "hair_loop"
        }
        return ""
    }
    readonly property bool hasHairLoop: hairLoopFolder !== ""
    readonly property bool hasTransitionAssets: bridge
        ? bridge.fileExists("transitions/neutral_to_pose1/01.png")
        : false

    // Pose & Transition State Machine
    property string activeEmote: "neutral"
    property string activePose: "pose3_neutral"
    property string targetEmote: "neutral"
    property string targetPose: "pose3_neutral"
    property string transitionPhase: "idle" // "idle" | "to_neutral" | "from_neutral"
    property string transitionFromPose: "pose3_neutral"
    property string transitionToPose: "pose3_neutral"
    property int transitionFrame: 1

    readonly property bool isTransitioning: transitionPhase !== "idle"
    readonly property string effectiveMouthState: isTransitioning ? "closed" : mouthState
    readonly property var activeEmotionCfg: emotionConfig(activeEmote)

    // Hair loop & Auto-blink state
    property int hairFrame: 1
    property string blinkState: "none" // "none" | "half" | "closed"
    property int blinkStage: 0

    // Idle breathing / subtle sway fallback when 24f hair PNGs are absent
    property real idleBobY: 0.0
    property real idleSwayDeg: 0.0

    SequentialAnimation on idleBobY {
        loops: Animation.Infinite
        running: !root.hasHairLoop
        NumberAnimation { from: -2.0; to: 2.5; duration: 1600; easing.type: Easing.InOutSine }
        NumberAnimation { from: 2.5; to: -2.0; duration: 1600; easing.type: Easing.InOutSine }
    }

    SequentialAnimation on idleSwayDeg {
        loops: Animation.Infinite
        running: !root.hasHairLoop
        NumberAnimation { from: -0.35; to: 0.35; duration: 1900; easing.type: Easing.InOutSine }
        NumberAnimation { from: 0.35; to: -0.35; duration: 1900; easing.type: Easing.InOutSine }
    }

    function emotionConfig(emoteId) {
        if (emotionMap && emotionMap[emoteId]) {
            return emotionMap[emoteId]
        }
        return defaultEmotions[emoteId] || defaultEmotions["neutral"]
    }

    function pad2(n) {
        return (n < 10 ? "0" : "") + n
    }

    function assetUrl(relPath) {
        if (!relPath || !avatarBaseDir) {
            return ""
        }
        if (avatarBaseDir.indexOf("file://") === 0) {
            return avatarBaseDir + "/" + relPath
        }
        return "file://" + avatarBaseDir + "/" + relPath
    }

    function cutoutUrl() {
        if (!fallbackCutoutPath) {
            return ""
        }
        if (fallbackCutoutPath.indexOf("file://") === 0 || fallbackCutoutPath.indexOf("..") === 0) {
            return fallbackCutoutPath
        }
        return "file://" + fallbackCutoutPath
    }

    function transitionFolderForPose(poseName) {
        if (poseName === "pose1_energetic") return "transitions/neutral_to_pose1"
        if (poseName === "pose2_headtilt") return "transitions/neutral_to_pose2"
        if (poseName === "pose4_teacup") return "transitions/neutral_to_pose4"
        if (poseName === "pose5_reactive") return "transitions/neutral_to_pose5"
        return ""
    }

    function resolveBaseLayerSource() {
        if (!hasPoseAssets) {
            return ""
        }
        if (transitionPhase === "to_neutral") {
            var folderOut = transitionFolderForPose(transitionFromPose)
            if (folderOut && hasTransitionAssets) {
                return assetUrl(folderOut + "/" + pad2(transitionFrame) + ".png")
            }
        } else if (transitionPhase === "from_neutral") {
            var folderIn = transitionFolderForPose(transitionToPose)
            if (folderIn && hasTransitionAssets) {
                return assetUrl(folderIn + "/" + pad2(transitionFrame) + ".png")
            }
        }
        return assetUrl("poses/" + activePose + ".png")
    }

    function resolveHairLayerSource() {
        if (!hasHairLoop) {
            return ""
        }
        return assetUrl(hairLoopFolder + "/back_hair_" + pad2(hairFrame) + ".png")
    }

    function resolveFaceLayerSource() {
        if (!hasPoseAssets || isTransitioning) {
            return ""
        }
        if (blinkState === "half") {
            return assetUrl("faces/blink_half.png")
        }
        if (blinkState === "closed") {
            return assetUrl("faces/blink_closed.png")
        }
        var faceId = (activeEmotionCfg && activeEmotionCfg.face) ? activeEmotionCfg.face : "p3_neutral"
        return assetUrl("faces/" + faceId + ".png")
    }

    function resolveMouthLayerSource() {
        if (!hasPoseAssets || isTransitioning) {
            return ""
        }
        var mouthSet = (activeEmotionCfg && activeEmotionCfg.mouth_set) ? activeEmotionCfg.mouth_set : "upright"
        var m = effectiveMouthState
        if (mouthSet === "upright" || mouthSet === "tilt" || mouthSet === "reactive") {
            return assetUrl("mouths/" + mouthSet + "_" + m + ".png")
        }
        if (mouthSet === "teasip") {
            if (!isSpeaking && m === "closed") {
                return assetUrl("mouths/special_ironic_sip.png")
            }
            return assetUrl("mouths/teasip_" + m + ".png")
        }
        if (mouthSet === "smug") {
            if (m === "closed") {
                return assetUrl("mouths/special_smug_closed.png")
            }
            return assetUrl("mouths/teasip_" + m + ".png")
        }
        if (mouthSet === "anger") {
            return assetUrl(m === "closed" ? "mouths/special_anger_closed.png" : "mouths/special_anger_open.png")
        }
        if (mouthSet === "sad") {
            if (m === "closed") {
                return assetUrl("mouths/special_sad_closed.png")
            }
            var prefix = (activePose === "pose2_headtilt") ? "tilt_" : "upright_"
            return assetUrl("mouths/" + prefix + m + ".png")
        }
        if (mouthSet === "flabbergasted") {
            if (m === "open") {
                return assetUrl("mouths/special_flabbergasted_open.png")
            }
            return assetUrl("mouths/reactive_" + m + ".png")
        }
        return assetUrl("mouths/upright_" + m + ".png")
    }

    function resolvePropSource() {
        if (!hasPoseAssets || isTransitioning) {
            return ""
        }
        var propName = activeEmotionCfg ? activeEmotionCfg.prop : null
        if (!propName) {
            return ""
        }
        return assetUrl("props/" + propName + ".png")
    }

    function resolveFxSource() {
        if (!hasPoseAssets || isTransitioning) {
            return ""
        }
        var fxName = activeEmotionCfg ? activeEmotionCfg.fx : null
        if (!fxName) {
            return ""
        }
        return assetUrl("fx/" + fxName + ".png")
    }

    function beginPoseTransition() {
        if (targetPose === activePose) {
            activeEmote = targetEmote
            transitionPhase = "idle"
            return
        }
        if (!hasPoseAssets || !hasTransitionAssets) {
            activePose = targetPose
            activeEmote = targetEmote
            transitionPhase = "idle"
            return
        }
        if (activePose !== "pose3_neutral") {
            transitionFromPose = activePose
            transitionToPose = targetPose
            transitionFrame = 8
            transitionPhase = "to_neutral"
        } else {
            transitionFromPose = "pose3_neutral"
            transitionToPose = targetPose
            transitionFrame = 1
            transitionPhase = "from_neutral"
        }
        poseTransitionTimer.start()
    }

    function handleEmoteChange(newEmote) {
        var cfg = emotionConfig(newEmote)
        var nextPose = (cfg && cfg.pose) ? cfg.pose : "pose3_neutral"
        targetEmote = newEmote
        targetPose = nextPose

        if (nextPose === activePose && transitionPhase === "idle") {
            // Instant 0ms Layer 3 face swap within same pose family
            activeEmote = newEmote
            return
        }
        if (!isSpeaking || clauseBoundary) {
            beginPoseTransition()
        }
    }

    onEmoteChanged: handleEmoteChange(emote)
    onClauseBoundaryChanged: {
        if (clauseBoundary && targetPose !== activePose && transitionPhase === "idle") {
            beginPoseTransition()
        }
    }
    onIsSpeakingChanged: {
        if (!isSpeaking && targetPose !== activePose && transitionPhase === "idle") {
            beginPoseTransition()
        }
    }

    // 24fps (41.67ms) Hub-and-Spoke Pose Transition Stepper
    Timer {
        id: poseTransitionTimer
        interval: 42
        repeat: true
        running: false
        onTriggered: {
            if (root.transitionPhase === "to_neutral") {
                if (root.transitionFrame > 1) {
                    root.transitionFrame -= 1
                } else {
                    root.activePose = "pose3_neutral"
                    if (root.transitionToPose === "pose3_neutral") {
                        root.activeEmote = root.targetEmote
                        root.transitionPhase = "idle"
                        poseTransitionTimer.stop()
                    } else {
                        root.transitionFrame = 1
                        root.transitionPhase = "from_neutral"
                    }
                }
            } else if (root.transitionPhase === "from_neutral") {
                if (root.transitionFrame < 8) {
                    root.transitionFrame += 1
                } else {
                    root.activePose = root.transitionToPose
                    root.activeEmote = root.targetEmote
                    root.transitionPhase = "idle"
                    poseTransitionTimer.stop()
                }
            } else {
                poseTransitionTimer.stop()
            }
        }
    }

    // 24fps Seamless Hair Loop Timer (active only when 24f hair PNGs exist)
    Timer {
        id: hairLoopTimer
        interval: 42
        repeat: true
        running: root.hasHairLoop
        onTriggered: {
            root.hairFrame = (root.hairFrame % 24) + 1
        }
    }

    // Randomized Automatic Eye Blinks (2.5-6.0s interval, runs in cutout mode too for debug tag)
    Timer {
        id: blinkScheduler
        interval: 3200
        repeat: false
        running: true
        onTriggered: {
            var closedEyeEmotes = ["joy", "confident", "laughing"]
            if (!root.isTransitioning && closedEyeEmotes.indexOf(root.activeEmote) === -1) {
                root.blinkStage = 1
                root.blinkState = "half"
                blinkStepTimer.interval = 42
                blinkStepTimer.start()
            } else {
                blinkScheduler.interval = 2500 + Math.floor(Math.random() * 3500)
                blinkScheduler.start()
            }
        }
    }

    Timer {
        id: blinkStepTimer
        repeat: false
        onTriggered: {
            if (root.blinkStage === 1) {
                root.blinkStage = 2
                root.blinkState = "closed"
                blinkStepTimer.interval = 84
                blinkStepTimer.start()
            } else if (root.blinkStage === 2) {
                root.blinkStage = 3
                root.blinkState = "half"
                blinkStepTimer.interval = 42
                blinkStepTimer.start()
            } else {
                root.blinkStage = 0
                root.blinkState = "none"
                blinkScheduler.interval = 2500 + Math.floor(Math.random() * 3500)
                blinkScheduler.start()
            }
        }
    }

    // Subtle speaking aura behind character bust (no inner box, frameless)
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        y: 26
        width: 220
        height: 220
        radius: 110
        color: Qt.rgba(160 / 255.0, 156 / 255.0, 240 / 255.0, root.isSpeaking ? (0.10 + Math.min(0.14, root.rmsLevel * 0.45)) : 0.04)
        Behavior on color {
            ColorAnimation { duration: 120 }
        }
    }

    // Pixel-locked 5-Layer Track 2 Compositor (plus Cutout Fallback)
    Item {
        id: characterStage
        anchors.fill: parent
        transformOrigin: Item.Bottom
        y: root.hasHairLoop ? 0 : root.idleBobY
        rotation: root.hasHairLoop ? 0 : root.idleSwayDeg

        // Graceful Reference Cutout Fallback when sprite PNGs are not generated yet
        Image {
            id: cutoutFallbackImage
            anchors.fill: parent
            visible: !root.hasPoseAssets
            source: root.hasPoseAssets ? "" : root.cutoutUrl()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
            scale: root.isSpeaking ? (1.0 + Math.min(0.018, root.rmsLevel * 0.05)) : 1.0
            Behavior on scale {
                NumberAnimation { duration: 80 }
            }
        }

        // Layer 2 (Behind Body): 24-Frame Hair & Tail Idle Loop
        Image {
            id: layer2Hair
            anchors.fill: parent
            visible: root.hasPoseAssets && root.hasHairLoop
            source: root.resolveHairLayerSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
        }

        // Layer 1: Base Pose or 8-Frame Hub-and-Spoke Transition Frame
        Image {
            id: layer1BasePose
            anchors.fill: parent
            visible: root.hasPoseAssets
            source: root.resolveBaseLayerSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
        }

        // Layer 3: Facial Expression Overlay (16 Emotions + Blink Frames)
        Image {
            id: layer3Face
            anchors.fill: parent
            visible: root.hasPoseAssets && !root.isTransitioning
            source: root.resolveFaceLayerSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
        }

        // Layer 4: 60 Hz RMS Lip-Sync Mouth Sprite
        Image {
            id: layer4Mouth
            anchors.fill: parent
            visible: root.hasPoseAssets && !root.isTransitioning
            source: root.resolveMouthLayerSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
        }

        // Layer 5A: Teacup Prop (Pose 4)
        Image {
            id: layer5Prop
            anchors.fill: parent
            visible: root.hasPoseAssets && !root.isTransitioning && source !== ""
            source: root.resolvePropSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
        }

        // Layer 5B: Anime Trope FX Overlay with gentle bobbing
        Image {
            id: layer5Fx
            anchors.fill: parent
            visible: root.hasPoseAssets && !root.isTransitioning && source !== ""
            source: root.resolveFxSource()
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true

            SequentialAnimation on y {
                loops: Animation.Infinite
                running: layer5Fx.visible
                NumberAnimation { from: -2.0; to: 2.0; duration: 750; easing.type: Easing.InOutSine }
                NumberAnimation { from: 2.0; to: -2.0; duration: 750; easing.type: Easing.InOutSine }
            }
        }
    }

    // =========================================================================
    // Top-Left PNGTuber Status Debug Tag (click to expand full sprite pipeline)
    // =========================================================================
    GlassSurface {
        id: pngTuberDebugPill
        visible: root.showDebugBadge
        x: 12
        y: 12
        z: 20
        radius: 10
        width: Math.min(parent.width - 24, debugCol.implicitWidth + 16)
        height: debugCol.implicitHeight + 10
        variant: "pill"
        active: root.isSpeaking || root.isTransitioning
        tintColor: root.isSpeaking ? "#22C55E" : (root.isTransitioning ? "#F59E0B" : Qt.rgba(0, 0, 0, 0))
        hovered: debugPillMouse.containsMouse
        pressed: debugPillMouse.pressed

        Behavior on width { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
        Behavior on height { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }

        Column {
            id: debugCol
            x: 8
            y: 5
            spacing: 3

            // Compact top line: [dot] TALK/IDLE | EMOTE | MOUTH + mini RMS bar
            Row {
                spacing: 6

                Rectangle {
                    width: 7
                    height: 7
                    radius: 3.5
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.isSpeaking
                           ? "#22C55E"
                           : (root.isTransitioning ? "#F59E0B" : "#A5B4FC")
                    Behavior on color { ColorAnimation { duration: 120 } }
                }

                Text {
                    text: (root.isSpeaking ? "TALK" : (root.isTransitioning ? "TRANS" : "IDLE"))
                          + " | " + root.activeEmote.toUpperCase()
                          + " | " + root.effectiveMouthState.toUpperCase()
                    color: "#F8FAFC"
                    font.family: "monospace"
                    font.pixelSize: 10
                    font.weight: Font.DemiBold
                    anchors.verticalCenter: parent.verticalCenter
                }

                // Live RMS meter bar
                Rectangle {
                    width: 26
                    height: 5
                    radius: 2.5
                    anchors.verticalCenter: parent.verticalCenter
                    color: Qt.rgba(1, 1, 1, 0.14)

                    Rectangle {
                        width: Math.max(2, parent.width * Math.min(1.0, root.rmsLevel * 4.5))
                        height: parent.height
                        radius: 2.5
                        color: root.isSpeaking ? "#22C55E" : "#64748B"
                    }
                }
            }

            // Expanded sprite-pipeline details (click pill to toggle)
            Column {
                visible: root.debugBadgeExpanded
                spacing: 2

                Text {
                    text: "MODE: " + (root.hasPoseAssets ? "SPRITES" : "CUTOUT")
                          + " | POSE: " + root.activePose
                          + (root.isTransitioning ? (" -> " + root.targetPose + " f" + root.transitionFrame) : "")
                    color: "#CBD5E1"
                    font.family: "monospace"
                    font.pixelSize: 9
                }

                Text {
                    readonly property string faceId: (root.activeEmotionCfg && root.activeEmotionCfg.face) ? root.activeEmotionCfg.face : "p3_neutral"
                    readonly property string mouthSet: (root.activeEmotionCfg && root.activeEmotionCfg.mouth_set) ? root.activeEmotionCfg.mouth_set : "upright"
                    text: "FACE: " + faceId
                          + " | MOUTH: " + mouthSet + "_" + root.effectiveMouthState
                          + " | BLINK: " + root.blinkState
                    color: "#94A3B8"
                    font.family: "monospace"
                    font.pixelSize: 9
                }

                Text {
                    readonly property string fxVal: (root.activeEmotionCfg && root.activeEmotionCfg.fx) ? root.activeEmotionCfg.fx : "none"
                    readonly property string propVal: (root.activeEmotionCfg && root.activeEmotionCfg.prop) ? root.activeEmotionCfg.prop : "none"
                    text: "FX: " + fxVal
                          + " | PROP: " + propVal
                          + " | RMS: " + Number(root.rmsLevel).toFixed(3)
                    color: "#94A3B8"
                    font.family: "monospace"
                    font.pixelSize: 9
                }
            }
        }

        MouseArea {
            id: debugPillMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: root.debugBadgeExpanded = !root.debugBadgeExpanded
        }
    }
}
