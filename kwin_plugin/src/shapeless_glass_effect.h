/*
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#pragma once

#include "effect/effect.h"
#include "effect/effecthandler.h"
#include "effect/effectwindow.h"
#include "opengl/glframebuffer.h"
#include "opengl/glshader.h"
#include "opengl/gltexture.h"
#include "scene/backgroundeffectitem.h"

#include <QDBusContext>
#include <QDBusServiceWatcher>
#include <QHash>
#include <QObject>
#include <QString>
#include <QVector4D>
#include <memory>
#include <unordered_map>

namespace KWin
{

class ShapelessGlassEffect;

struct WindowGlassConfig
{
    QString widgetId;
    QString dbusOwner;
    QString matchHint;
    qint64 pid = 0;
    quint32 surfaceId = 0;
    bool enabled = false;

    float opacity = 1.0f;
    float cornerRadius = 25.0f;
    float mitosisK = 0.0f;
    float shadowPad = 0.0f;
    float bgBlur = 0.120f;
    float edgeBlur = 0.215f;
    float saturation = 1.40f;
    float contrast = 1.15f;
    float gain = 0.65f;
    float lightPower = 3.0f;
    int styleMode = 0;           // 0=Glassy, 1=Matte Frost, 2=Obsidian Flat, 3=Tactile Soft
    float neuroIntensity = 0.0f; // 0..1 soft feathered neumorphic edge intensity
    float neuroPanelTone = 0.0f; // -0.50..+0.50 darken/lighten neumorphised panel
    float neuroShadowStrength = 1.0f; // 0.20..2.00 light & shadow strength multiplier
    float grainStrength = 0.0f;  // 0..0.15 acrylic / satin micro-grain

    QVector4D rect1 = QVector4D(0.0f, 0.0f, 0.0f, 0.0f);
    QVector4D rect2 = QVector4D(0.0f, 0.0f, 0.0f, 0.0f);
    QVector4D rect3 = QVector4D(0.0f, 0.0f, 0.0f, 0.0f);
    QVector4D tintColor = QVector4D(0.08f, 0.09f, 0.14f, 0.22f);
    QVector4D surfaceColor = QVector4D(0.08f, 0.11f, 0.16f, 0.22f);
};

class ShapelessGlassDBusEndpoint : public QObject, protected QDBusContext
{
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.kde.kwin.ShapelessGlass")

public:
    explicit ShapelessGlassDBusEndpoint(ShapelessGlassEffect *effect);

public Q_SLOTS:
    Q_SCRIPTABLE QString version() const;
    Q_SCRIPTABLE QString statusJson() const;
    Q_SCRIPTABLE QString windowTransparencyJson() const;
    Q_SCRIPTABLE void clearAll();
    Q_SCRIPTABLE void removeWindow(const QString &widgetId);
    Q_SCRIPTABLE void setWindowGlass(const QString &widgetId, const QString &stateJson);

Q_SIGNALS:
    Q_SCRIPTABLE void pluginReady(const QString &version);

private:
    ShapelessGlassEffect *m_effect = nullptr;
};

class ShapelessGlassEffect : public Effect
{
    Q_OBJECT

public:
    ShapelessGlassEffect();
    ~ShapelessGlassEffect() override;

    static bool supported();

    int requestedEffectChainPosition() const override;
    bool isActive() const override;
    bool blocksDirectScanout() const override;

    void prePaintScreen(ScreenPrePaintData &data) override;
    void postPaintScreen() override;
    void prePaintWindow(RenderView *view, EffectWindow *w, WindowPrePaintData &data) override;
    bool drawWindow(const RenderTarget &renderTarget,
                    const RenderViewport &viewport,
                    EffectWindow *w,
                    int mask,
                    const Region &deviceRegion,
                    WindowPaintData &data) override;

    // D-Bus state mutations
    void upsertWindowConfig(const WindowGlassConfig &cfg);
    void removeWindowConfig(const QString &widgetId);
    void clearAllConfigs();
    QString buildStatusJson() const;
    QString buildWindowTransparencyJson() const;

private Q_SLOTS:
    void onWindowDeleted(KWin::EffectWindow *w);
    void onWindowFrameGeometryChanged(KWin::EffectWindow *w, const KWin::RectF &oldGeometry);
    void onViewRemoved(KWin::RenderView *view);
    void onDBusServiceUnregistered(const QString &serviceName);

private:
    struct PassFbo
    {
        std::unique_ptr<GLTexture> tex;
        std::unique_ptr<GLFramebuffer> fbo;
        QSize size;
        GLenum format = GL_RGBA8;

        bool ensure(const QSize &targetSize, GLenum targetFormat, bool *reallocated = nullptr);
        void reset();
    };

    struct ViewFboSet
    {
        PassFbo capture;          // Persistent 1x un-darkened backdrop cache (partial-damage safe)
        PassFbo fullA;            // 1x RGBA16F blur scratch / final upsample target
        PassFbo fullB;            // 1x RGBA16F ping-pong for ultra-gentle 1%..5% blur
        PassFbo half;             // 1/2x Dual-Kawase octave
        PassFbo halfScratch;      // 1/2x bottom smoothing scratch
        PassFbo quarter;          // 1/4x Dual-Kawase octave
        PassFbo quarterScratch;   // 1/4x bottom smoothing scratch
        PassFbo eighth;           // 1/8x Dual-Kawase octave
        PassFbo eighthScratch;    // 1/8x bottom smoothing scratch
        PassFbo sixteenth;        // 1/16x Dual-Kawase octave
        PassFbo sixteenthScratch; // 1/16x bottom smoothing scratch
        Rect lastCaptureLogical;
        QSize lastRenderTargetSize;
        double lastScale = 0.0;
        bool captureValid = false;
    };

    struct WindowRenderData
    {
        std::unique_ptr<BackgroundEffectItem> bgItem;
        std::unordered_map<const RenderView *, ViewFboSet> perViewFbos;
        QSizeF lastBgItemSize;
    };

    struct KawaseUniforms
    {
        int srcTex = -1;
        int halfpixel = -1;
        int offset = -1;
        int satComp = -1;
    };

    struct GlassUniforms
    {
        int mvp = -1;
        int backdropTex = -1;
        int resolution = -1;
        int captureOrigin = -1;
        int captureSize = -1;
        int blurTexel = -1;
        int opacity = -1;
        int cornerRadius = -1;
        int mitosisK = -1;
        int shadowPad = -1;
        int rect1 = -1;
        int rect2 = -1;
        int rect3 = -1;
        int tintColor = -1;
        int bgBlur = -1;
        int edgeBlur = -1;
        int saturation = -1;
        int contrast = -1;
        int gain = -1;
        int lightPower = -1;
        int styleMode = -1;
        int neuroIntensity = -1;
        int neuroPanelTone = -1;
        int neuroShadowStrength = -1;
        int grainStrength = -1;
        int surfaceColor = -1;
    };

    bool initShaders();
    void renderFullscreenQuad();
    void runKawasePass(GLTexture *src, PassFbo &dst, float offset, float satComp);
    GLTexture *runProgressiveBlur(ViewFboSet &fbos, int capDevW, int capDevH, float bgBlur);
    const WindowGlassConfig *findConfigForWindow(const EffectWindow *w) const;
    void repaintMatchedWindows(const QString &widgetIdFilter = QString());
    void renderGlassBehind(const RenderTarget &renderTarget,
                           const RenderViewport &viewport,
                           EffectWindow *w,
                           const Region &deviceRegion,
                           WindowPaintData &data,
                           const WindowGlassConfig &cfg);

    static constexpr int kExpandLogicalPx = 48;

    std::unique_ptr<GLShader> m_kawaseShader;
    std::unique_ptr<GLShader> m_glassShader;
    KawaseUniforms m_kawaseLoc;
    GlassUniforms m_glassLoc;
    bool m_glValid = false;
    QString m_shaderError;
    const RenderView *m_currentView = nullptr;

    QHash<QString, WindowGlassConfig> m_configs;
    std::unordered_map<EffectWindow *, WindowRenderData> m_windowData;

    std::unique_ptr<ShapelessGlassDBusEndpoint> m_dbusEndpoint;
    std::unique_ptr<QDBusServiceWatcher> m_serviceWatcher;
};

} // namespace KWin
