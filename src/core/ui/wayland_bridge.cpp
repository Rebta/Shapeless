// Native KDE Plasma 6 Wayland LayerShellQt + KWindowEffects + wl_surface ID C++ bridge for PySide6.
// Compiled into src/core/ui/libsmart_wayland_bridge.so and invoked via ctypes.

#include <QByteArray>
#include <QGuiApplication>
#include <QMargins>
#include <QRegion>
#include <QScreen>
#include <QString>
#include <QWindow>
#include <qpa/qplatformnativeinterface.h>
#include <wayland-client-core.h>
#include <wayland-client-protocol.h>
#include <LayerShellQt/Window>
#include <KWindowEffects>
#include <cstdint>

extern "C" {

// anchor_bits: 1=Top, 2=Bottom, 4=Left, 8=Right (matches LayerShellQt::Window::Anchor)
// layer: 0=Background, 1=Bottom, 2=Top, 3=Overlay
// kb_mode: 0=None, 1=Exclusive, 2=OnDemand
int sw_configure_layer_shell(
    void *qwindow_ptr,
    void *qscreen_ptr,
    int anchor_bits,
    int margin_left,
    int margin_top,
    int margin_right,
    int margin_bottom,
    int layer,
    int kb_mode,
    int exclusive_zone,
    const char *scope
) {
    if (!qwindow_ptr) {
        return -1;
    }
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    if (qscreen_ptr) {
        auto *scr = reinterpret_cast<QScreen *>(qscreen_ptr);
        win->setScreen(scr);
    }
    auto *lsw = LayerShellQt::Window::get(win);
    if (!lsw) {
        return -2;
    }
    if (qscreen_ptr) {
        auto *scr = reinterpret_cast<QScreen *>(qscreen_ptr);
        lsw->setWantsToBeOnActiveScreen(false);
        lsw->setScreen(scr);
    }
    lsw->setAnchors(static_cast<LayerShellQt::Window::Anchors>(anchor_bits));
    lsw->setMargins(QMargins(margin_left, margin_top, margin_right, margin_bottom));
    lsw->setLayer(static_cast<LayerShellQt::Window::Layer>(layer));
    lsw->setKeyboardInteractivity(static_cast<LayerShellQt::Window::KeyboardInteractivity>(kb_mode));
    lsw->setExclusiveZone(exclusive_zone);
    if (scope && scope[0] != '\0') {
        lsw->setScope(QString::fromUtf8(scope));
    }
    return 0;
}

int sw_set_layer(void *qwindow_ptr, int layer) {
    if (!qwindow_ptr) return -1;
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *lsw = LayerShellQt::Window::get(win);
    if (!lsw) return -2;
    lsw->setLayer(static_cast<LayerShellQt::Window::Layer>(layer));
    return 0;
}

int sw_set_keyboard_interactivity(void *qwindow_ptr, int kb_mode) {
    if (!qwindow_ptr) return -1;
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *lsw = LayerShellQt::Window::get(win);
    if (!lsw) return -2;
    lsw->setKeyboardInteractivity(static_cast<LayerShellQt::Window::KeyboardInteractivity>(kb_mode));
    return 0;
}

int sw_set_kwin_effects(
    void *qwindow_ptr,
    int enable,
    double contrast,
    double intensity,
    double saturation,
    const int *rects_xywh,
    int rect_count
) {
    if (!qwindow_ptr) return -1;
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    QRegion region;
    if (rects_xywh && rect_count > 0) {
        for (int i = 0; i < rect_count; ++i) {
            int x = rects_xywh[i * 4 + 0];
            int y = rects_xywh[i * 4 + 1];
            int w = rects_xywh[i * 4 + 2];
            int h = rects_xywh[i * 4 + 3];
            if (w > 0 && h > 0) {
                region |= QRegion(x, y, w, h);
            }
        }
    }
    bool on = (enable != 0);
    KWindowEffects::enableBlurBehind(win, on, region);
    KWindowEffects::enableBackgroundContrast(win, on, contrast, intensity, saturation, region);
    return 0;
}

uint32_t sw_get_wl_surface_id(void *qwindow_ptr) {
    if (!qwindow_ptr) {
        return 0;
    }
    if (!QGuiApplication::platformName().startsWith(QLatin1String("wayland"), Qt::CaseInsensitive)) {
        return 0;
    }
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *pni = QGuiApplication::platformNativeInterface();
    if (!pni) {
        return 0;
    }
    void *surf = pni->nativeResourceForWindow(QByteArrayLiteral("surface"), win);
    if (!surf) {
        return 0;
    }
    return wl_proxy_get_id(reinterpret_cast<struct wl_proxy *>(surf));
}

int sw_set_opaque_region(void *qwindow_ptr, int opaque, int width, int height) {
    if (!qwindow_ptr) {
        return -1;
    }
    if (!QGuiApplication::platformName().startsWith(QLatin1String("wayland"), Qt::CaseInsensitive)) {
        return 0;
    }
    auto *win = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *pni = QGuiApplication::platformNativeInterface();
    if (!pni) {
        return -2;
    }
    auto *surf = reinterpret_cast<struct wl_surface *>(
        pni->nativeResourceForWindow(QByteArrayLiteral("surface"), win)
    );
    if (!surf) {
        return -3;
    }
    if (opaque && width > 0 && height > 0) {
        auto *comp = reinterpret_cast<struct wl_compositor *>(
            pni->nativeResourceForIntegration(QByteArrayLiteral("compositor"))
        );
        if (!comp) {
            return -4;
        }
        struct wl_region *reg = wl_compositor_create_region(comp);
        if (!reg) {
            return -5;
        }
        wl_region_add(reg, 0, 0, width, height);
        wl_surface_set_opaque_region(surf, reg);
        wl_region_destroy(reg);
    } else {
        wl_surface_set_opaque_region(surf, nullptr);
    }
    return 0;
}

} // extern "C"
