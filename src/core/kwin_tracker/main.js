// KDE Plasma 6 KWin Wayland Script — Smart Widgets Window Tracker
// Emits visible normal-window geometries & fullscreen state to org.smartwidgets.WindowTracker.

var DESKTOP_CSD_TOKENS = [
    "antigravity",
    "code",
    "vscodium",
    "chromium",
    "chrome",
    "helium",
    "firefox",
    "brave",
    "vivaldi",
    "discord",
    "vesktop",
    "obsidian",
    "kitty",
    "alacritty",
    "konsole",
    "dolphin",
    "kate",
    "telegram",
    "slack",
    "spotify",
    "thunderbird",
    "obs",
];

var BORDERLESS_GAME_TOKENS = [
    "osu",
    "wine",
    "proton",
    "steam_app_",
    "gamescope",
    "lutris",
    "heroic",
    "minecraft",
    "retroarch",
    "yuzu",
    "ryujinx",
    "pcsx2",
    "rpcs3",
    ".exe",
];

function containsAnyToken(text, tokens) {
    for (var i = 0; i < tokens.length; i++) {
        if (text.indexOf(tokens[i]) !== -1) {
            return true;
        }
    }
    return false;
}

function windowCoversOutput(win) {
    if (!win || !win.output || !win.output.geometry || !win.frameGeometry) {
        return false;
    }
    var og = win.output.geometry;
    var fg = win.frameGeometry;
    return (
        og.width > 0 &&
        og.height > 0 &&
        Math.abs(fg.width - og.width) <= 2 &&
        Math.abs(fg.height - og.height) <= 2 &&
        Math.abs(fg.x - og.x) <= 2 &&
        Math.abs(fg.y - og.y) <= 2
    );
}

function isFullscreenCaptureOverlay(win) {
    if (!win || win.minimized || win.desktopWindow || win.dock) {
        return false;
    }
    var cls = String(win.resourceClass || "").toLowerCase();
    var cap = String(win.caption || "").toLowerCase();
    var combined = cls + " " + cap;
    if (
        combined.indexOf("spectacle") !== -1 ||
        combined.indexOf("flameshot") !== -1 ||
        combined.indexOf("slurp") !== -1
    ) {
        return win.fullScreen || windowCoversOutput(win);
    }
    return false;
}

var liveMoveRects = {};
var lastBroadcastKey = "";

function isSelfWindow(win) {
    if (!win) {
        return false;
    }
    var cls = String(win.resourceClass || "").trim().toLowerCase();
    var cap = String(win.caption || "").trim().toLowerCase();
    // Match strictly by Shapeless's own resourceClass or window title prefix (Qt appends
    // " — Shapeless" when applicationDisplayName is set) so external apps whose title
    // contains "smart-widget-project" (like IDEs) are NEVER mistakenly excluded!
    if (
        cls === "smart-widgets" ||
        cls === "smart_widgets" ||
        cls === "shapeless" ||
        cls === "main.py"
    ) {
        return true;
    }
    if (
        cap.indexOf("shapeless settings") === 0 ||
        cap.indexOf("shapeless fullscreen") === 0 ||
        cap.indexOf("shapeless-widget:") === 0 ||
        cap.indexOf("smart widget settings") === 0 ||
        cap.indexOf("smart widget fullscreen") === 0
    ) {
        return true;
    }
    return false;
}

function isOnCurrentDesktop(win) {
    if (!win || win.onAllDesktops || win.desktopWindow) {
        return true;
    }
    var cur = workspace.currentDesktop;
    if (!cur || !win.desktops || win.desktops.length === 0) {
        return true;
    }
    for (var i = 0; i < win.desktops.length; i++) {
        if (win.desktops[i] === cur) {
            return true;
        }
    }
    return false;
}

function isWindowFullscreen(win) {
    if (!win || win.minimized || win.desktopWindow || win.dock) {
        return false;
    }
    if (isSelfWindow(win)) {
        return false;
    }
    // Fullscreen screenshot/clipping overlays (Spectacle, Flameshot) often set skipTaskbar=true
    if (isFullscreenCaptureOverlay(win)) {
        return true;
    }
    if (win.skipTaskbar) {
        return false;
    }
    if (win.fullScreen) {
        return true;
    }
    // Detect borderless-fullscreen games (e.g. osu!, Wine/Proton) where fullScreen flag is false,
    // while never falsely flagging maximized desktop/CSD apps (IDEs, browsers, chat).
    var cls = String(win.resourceClass || "").toLowerCase();
    var cap = String(win.caption || "").toLowerCase();
    var combined = cls + " " + cap;
    if (win.noBorder && windowCoversOutput(win)) {
        if (!containsAnyToken(cls, DESKTOP_CSD_TOKENS) && containsAnyToken(combined, BORDERLESS_GAME_TOKENS)) {
            return true;
        }
    }
    return false;
}

function collectAndBroadcast() {
    var clients = (workspace.stackingOrder && workspace.stackingOrder.length > 0)
        ? workspace.stackingOrder
        : workspace.windowList();
    var rects = [];
    var active = workspace.activeWindow;
    var anyFullscreen = false;
    var activeClass = "";
    var fsAppClass = "";

    if (active) {
        if (isWindowFullscreen(active)) {
            anyFullscreen = true;
            fsAppClass = String(active.resourceClass || active.caption || "");
        }
        activeClass = String(active.resourceClass || active.caption || "");
    }

    for (var i = 0; i < clients.length; i++) {
        var win = clients[i];
        if (!win || win.minimized || win.hidden) {
            continue;
        }
        var winId = String(win.internalId || "");
        var g = liveMoveRects[winId] || win.frameGeometry;
        if (!g || g.width <= 0 || g.height <= 0) {
            continue;
        }
        if (win.desktopWindow) {
            // Report Plasma desktop surfaces per monitor for pixel-exact multi-monitor wallpaper capture
            rects.push({
                id: winId,
                x: Math.round(g.x),
                y: Math.round(g.y),
                w: Math.round(g.width),
                h: Math.round(g.height),
                fullscreen: false,
                is_desktop: true,
                app: "plasmashell"
            });
            continue;
        }
        if (win.dock) {
            continue;
        }
        if (!isOnCurrentDesktop(win)) {
            continue;
        }
        var capLower = String(win.caption || "").toLowerCase();
        if (isSelfWindow(win)) {
            // Report Shapeless Settings live global geometry on Wayland so dynamic glass
            // tracks the window cleanly while dragged, without counting as an external app.
            if (capLower.indexOf("settings") !== -1) {
                rects.push({
                    id: winId,
                    x: Math.round(g.x),
                    y: Math.round(g.y),
                    w: Math.round(g.width),
                    h: Math.round(g.height),
                    fullscreen: false,
                    self_window: true,
                    is_settings: true,
                    app: String(win.caption || "Shapeless Settings")
                });
            }
            continue;
        }
        var winFs = isWindowFullscreen(win);
        if (winFs) {
            anyFullscreen = true;
            if (!fsAppClass) {
                fsAppClass = String(win.resourceClass || win.caption || "");
            }
        }
        if (win.skipTaskbar && !winFs) {
            continue;
        }
        var winOpacity = (typeof win.opacity === "number" && !isNaN(win.opacity))
            ? Math.round(win.opacity * 1000) / 1000
            : 1.0;
        rects.push({
            id: winId,
            x: Math.round(g.x),
            y: Math.round(g.y),
            w: Math.round(g.width),
            h: Math.round(g.height),
            fullscreen: winFs,
            opacity: winOpacity,
            resource_class: String(win.resourceClass || ""),
            resource_name: String(win.resourceName || ""),
            desktop_file: String(win.desktopFileName || ""),
            pid: Number(win.pid || 0),
            app: String(win.resourceClass || win.caption || "")
        });
    }

    var reportedClass = anyFullscreen ? (fsAppClass || activeClass) : activeClass;
    var payloadJson = JSON.stringify(rects);
    var broadcastKey = payloadJson + "|" + (anyFullscreen ? "1" : "0") + "|" + reportedClass;
    if (broadcastKey === lastBroadcastKey) {
        return;
    }
    lastBroadcastKey = broadcastKey;

    try {
        callDBus(
            "org.smartwidgets.WindowTracker",
            "/WindowTracker",
            "org.smartwidgets.WindowTracker",
            "UpdateGeometry",
            payloadJson,
            anyFullscreen,
            reportedClass
        );
    } catch (e) {
        // Daemon not running yet; safe to ignore.
    }
}

function attachWindow(win) {
    if (!win) {
        return;
    }
    win.frameGeometryChanged.connect(collectAndBroadcast);
    if (win.interactiveMoveResizeStepped) {
        // KWin 6 Window::interactiveMoveResizeStepped emits a single QRectF argument (rect)
        win.interactiveMoveResizeStepped.connect(function (rect) {
            var id = String(win.internalId || "");
            if (id && rect && rect.width > 0 && rect.height > 0) {
                liveMoveRects[id] = rect;
            }
            collectAndBroadcast();
        });
    }
    if (win.interactiveMoveResizeFinished) {
        win.interactiveMoveResizeFinished.connect(function () {
            var id = String(win.internalId || "");
            if (id) {
                delete liveMoveRects[id];
            }
            collectAndBroadcast();
        });
    }
    win.fullScreenChanged.connect(collectAndBroadcast);
    win.minimizedChanged.connect(collectAndBroadcast);
    if (win.hiddenChanged) {
        win.hiddenChanged.connect(collectAndBroadcast);
    }
    if (win.noBorderChanged) {
        win.noBorderChanged.connect(collectAndBroadcast);
    }
    if (win.captionChanged) {
        win.captionChanged.connect(collectAndBroadcast);
    }
    if (win.opacityChanged) {
        win.opacityChanged.connect(collectAndBroadcast);
    }
    if (win.windowClassChanged) {
        win.windowClassChanged.connect(collectAndBroadcast);
    }
}

workspace.windowAdded.connect(function (win) {
    attachWindow(win);
    collectAndBroadcast();
});
workspace.windowRemoved.connect(function (win) {
    if (win && win.internalId) {
        delete liveMoveRects[String(win.internalId)];
    }
    collectAndBroadcast();
});
workspace.windowActivated.connect(collectAndBroadcast);
if (workspace.currentDesktopChanged) {
    workspace.currentDesktopChanged.connect(collectAndBroadcast);
}
if (workspace.stackingOrderChanged) {
    workspace.stackingOrderChanged.connect(collectAndBroadcast);
}

var existing = workspace.windowList();
for (var j = 0; j < existing.length; j++) {
    attachWindow(existing[j]);
}
collectAndBroadcast();
