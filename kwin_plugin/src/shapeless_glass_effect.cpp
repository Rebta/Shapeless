/*
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include "shapeless_glass_effect.h"

#include "core/output.h"
#include "core/rendertarget.h"
#include "core/renderviewport.h"
#include "opengl/eglcontext.h"
#include "opengl/glshadermanager.h"
#include "opengl/glutils.h"
#include "opengl/glvertexbuffer.h"
#include "scene/surfaceitem.h"
#include "scene/windowitem.h"
#include "wayland/surface.h"

#include <QDBusConnection>
#include <QDBusMessage>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMargins>
#include <QMatrix4x4>
#include <QTimer>
#include <QVector2D>

#include <algorithm>
#include <array>
#include <cmath>

static void initShapelessGlassResources()
{
    Q_INIT_RESOURCE(shaders);
}

namespace KWin
{

namespace
{

constexpr QLatin1StringView kPluginVersion("1.3.0");
constexpr QLatin1StringView kDBusPath("/ShapelessGlass");

QByteArray readQrcText(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) {
        return {};
    }
    return file.readAll();
}

QByteArray glslVersionHeader()
{
    if (EglContext *ctx = EglContext::currentContext()) {
        if (ctx->openglVersionString().contains("OpenGL ES")) {
            return QByteArrayLiteral("#version 300 es\nprecision highp float;\n");
        }
    }
    return QByteArrayLiteral("#version 330 core\n");
}

} // namespace

// ============================================================================
// D-Bus Endpoint (/ShapelessGlass on org.kde.KWin)
// ============================================================================

ShapelessGlassDBusEndpoint::ShapelessGlassDBusEndpoint(ShapelessGlassEffect *effect)
    : QObject(effect)
    , m_effect(effect)
{
}

QString ShapelessGlassDBusEndpoint::version() const
{
    return QString(kPluginVersion);
}

QString ShapelessGlassDBusEndpoint::statusJson() const
{
    return m_effect ? m_effect->buildStatusJson() : QStringLiteral("{}");
}

QString ShapelessGlassDBusEndpoint::windowTransparencyJson() const
{
    return m_effect ? m_effect->buildWindowTransparencyJson() : QStringLiteral("{}");
}

void ShapelessGlassDBusEndpoint::clearAll()
{
    if (m_effect) {
        m_effect->clearAllConfigs();
    }
}

void ShapelessGlassDBusEndpoint::removeWindow(const QString &widgetId)
{
    if (m_effect) {
        m_effect->removeWindowConfig(widgetId);
    }
}

void ShapelessGlassDBusEndpoint::setWindowGlass(const QString &widgetId, const QString &stateJson)
{
    if (!m_effect || widgetId.isEmpty()) {
        return;
    }

    const QJsonDocument doc = QJsonDocument::fromJson(stateJson.toUtf8());
    if (!doc.isObject()) {
        return;
    }
    const QJsonObject obj = doc.object();

    auto readRect = [&obj](const char *key) -> QVector4D {
        const QJsonArray arr = obj.value(QLatin1String(key)).toArray();
        if (arr.size() < 4) {
            return QVector4D(0.0f, 0.0f, 0.0f, 0.0f);
        }
        return QVector4D(
            static_cast<float>(arr.at(0).toDouble(0.0)),
            static_cast<float>(arr.at(1).toDouble(0.0)),
            static_cast<float>(arr.at(2).toDouble(0.0)),
            static_cast<float>(arr.at(3).toDouble(0.0)));
    };

    WindowGlassConfig cfg;
    cfg.widgetId = widgetId;
    cfg.dbusOwner = calledFromDBus() ? message().service() : QString();
    cfg.matchHint = obj.value(QStringLiteral("match_hint")).toString();
    cfg.pid = static_cast<qint64>(obj.value(QStringLiteral("pid")).toInteger(0));
    cfg.surfaceId = static_cast<quint32>(std::max<qint64>(0, obj.value(QStringLiteral("surface_id")).toInteger(0)));
    cfg.enabled = obj.value(QStringLiteral("enabled")).toBool(true);

    cfg.opacity = std::clamp(static_cast<float>(obj.value(QStringLiteral("opacity")).toDouble(1.0)), 0.0f, 1.0f);
    cfg.cornerRadius = std::clamp(static_cast<float>(obj.value(QStringLiteral("corner_radius")).toDouble(25.0)), 0.0f, 200.0f);
    cfg.mitosisK = std::clamp(static_cast<float>(obj.value(QStringLiteral("mitosis_k")).toDouble(0.0)), 0.0f, 120.0f);
    cfg.shadowPad = std::clamp(static_cast<float>(obj.value(QStringLiteral("shadow_pad")).toDouble(0.0)), 0.0f, 128.0f);
    cfg.bgBlur = std::clamp(static_cast<float>(obj.value(QStringLiteral("bg_blur")).toDouble(0.120)), 0.0f, 1.0f);
    cfg.edgeBlur = std::clamp(static_cast<float>(obj.value(QStringLiteral("edge_blur")).toDouble(0.215)), 0.0f, 1.0f);
    cfg.saturation = std::clamp(static_cast<float>(obj.value(QStringLiteral("saturation")).toDouble(1.40)), 0.0f, 3.0f);
    cfg.contrast = std::clamp(static_cast<float>(obj.value(QStringLiteral("contrast")).toDouble(1.15)), 0.0f, 3.0f);
    cfg.gain = std::clamp(static_cast<float>(obj.value(QStringLiteral("gain")).toDouble(0.65)), 0.05f, 3.0f);
    cfg.lightPower = std::clamp(static_cast<float>(obj.value(QStringLiteral("light_power")).toDouble(3.0)), 0.5f, 12.0f);
    cfg.styleMode = std::clamp(static_cast<int>(obj.value(QStringLiteral("style_mode")).toInteger(0)), 0, 3);
    cfg.neuroIntensity = std::clamp(static_cast<float>(obj.value(QStringLiteral("neuro_intensity")).toDouble(0.0)), 0.0f, 1.0f);
    cfg.neuroPanelTone = std::clamp(static_cast<float>(obj.value(QStringLiteral("neuro_panel_tone")).toDouble(0.0)), -0.50f, 0.50f);
    cfg.neuroShadowStrength = std::clamp(static_cast<float>(obj.value(QStringLiteral("neuro_shadow_strength")).toDouble(1.0)), 0.20f, 2.00f);
    cfg.grainStrength = std::clamp(static_cast<float>(obj.value(QStringLiteral("grain_strength")).toDouble(0.0)), 0.0f, 0.20f);

    cfg.rect1 = readRect("rect1");
    cfg.rect2 = readRect("rect2");
    cfg.rect3 = readRect("rect3");

    const QJsonArray tintArr = obj.value(QStringLiteral("tint_rgba")).toArray();
    if (tintArr.size() >= 4) {
        cfg.tintColor = QVector4D(
            std::clamp(static_cast<float>(tintArr.at(0).toDouble(0.08)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(tintArr.at(1).toDouble(0.09)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(tintArr.at(2).toDouble(0.14)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(tintArr.at(3).toDouble(0.22)), 0.0f, 1.0f));
    }

    const QJsonArray surfArr = obj.value(QStringLiteral("surface_rgba")).toArray();
    if (surfArr.size() >= 4) {
        cfg.surfaceColor = QVector4D(
            std::clamp(static_cast<float>(surfArr.at(0).toDouble(0.08)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(surfArr.at(1).toDouble(0.11)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(surfArr.at(2).toDouble(0.16)), 0.0f, 1.0f),
            std::clamp(static_cast<float>(surfArr.at(3).toDouble(0.22)), 0.0f, 1.0f));
    }

    m_effect->upsertWindowConfig(cfg);
}

// ============================================================================
// PassFbo helper
// ============================================================================

bool ShapelessGlassEffect::PassFbo::ensure(const QSize &targetSize, GLenum targetFormat, bool *reallocated)
{
    const QSize clamped(std::max(2, targetSize.width()), std::max(2, targetSize.height()));
    if (tex && fbo && fbo->valid() && size == clamped && format == targetFormat) {
        if (reallocated) {
            *reallocated = false;
        }
        return true;
    }
    reset();

    tex = GLTexture::allocate(targetFormat, clamped);
    if (!tex && targetFormat != GL_RGBA8) {
        targetFormat = GL_RGBA8;
        tex = GLTexture::allocate(targetFormat, clamped);
    }
    if (!tex || tex->isNull()) {
        reset();
        return false;
    }
    tex->setFilter(GL_LINEAR);
    tex->setWrapMode(GL_CLAMP_TO_EDGE);

    fbo = std::make_unique<GLFramebuffer>(tex.get());
    if (!fbo->valid()) {
        reset();
        return false;
    }

    size = clamped;
    format = targetFormat;
    if (reallocated) {
        *reallocated = true;
    }
    return true;
}

void ShapelessGlassEffect::PassFbo::reset()
{
    fbo.reset();
    tex.reset();
    size = QSize();
    format = GL_RGBA8;
}

// ============================================================================
// ShapelessGlassEffect
// ============================================================================

ShapelessGlassEffect::ShapelessGlassEffect()
{
    initShapelessGlassResources();

    m_glValid = initShaders();

    m_dbusEndpoint = std::make_unique<ShapelessGlassDBusEndpoint>(this);
    m_serviceWatcher = std::make_unique<QDBusServiceWatcher>(this);
    m_serviceWatcher->setConnection(QDBusConnection::sessionBus());
    m_serviceWatcher->setWatchMode(QDBusServiceWatcher::WatchForUnregistration);
    connect(m_serviceWatcher.get(),
            &QDBusServiceWatcher::serviceUnregistered,
            this,
            &ShapelessGlassEffect::onDBusServiceUnregistered);

    QDBusConnection::sessionBus().registerObject(
        QString(kDBusPath),
        m_dbusEndpoint.get(),
        QDBusConnection::ExportScriptableSlots | QDBusConnection::ExportScriptableSignals);

    connect(effects, &EffectsHandler::windowDeleted, this, &ShapelessGlassEffect::onWindowDeleted);
    connect(effects, &EffectsHandler::viewRemoved, this, &ShapelessGlassEffect::onViewRemoved);

    // Notify running Shapeless clients asynchronously so live effect reloads auto-resync uniforms
    QTimer::singleShot(0, m_dbusEndpoint.get(), [endpoint = m_dbusEndpoint.get()]() {
        Q_EMIT endpoint->pluginReady(QString(kPluginVersion));
    });
}

ShapelessGlassEffect::~ShapelessGlassEffect()
{
    QDBusConnection::sessionBus().unregisterObject(QString(kDBusPath));

    effects->makeOpenGLContextCurrent();
    m_windowData.clear();
    m_glassShader.reset();
    m_kawaseShader.reset();
}

bool ShapelessGlassEffect::supported()
{
    return effects->isOpenGLCompositing();
}

int ShapelessGlassEffect::requestedEffectChainPosition() const
{
    return 20;
}

bool ShapelessGlassEffect::isActive() const
{
    return m_glValid && !m_configs.isEmpty();
}

bool ShapelessGlassEffect::blocksDirectScanout() const
{
    return false;
}

bool ShapelessGlassEffect::initShaders()
{
    if (!effects->isOpenGLCompositing()) {
        m_shaderError = QStringLiteral("OpenGL compositing is not active");
        return false;
    }

    const QByteArray header = glslVersionHeader();
    const QByteArray kawaseVert = readQrcText(QStringLiteral(":/effects/shapeless_glass/shaders/kawase.vert"));
    const QByteArray kawaseFrag = readQrcText(QStringLiteral(":/effects/shapeless_glass/shaders/kawase.frag"));
    const QByteArray glassVert = readQrcText(QStringLiteral(":/effects/shapeless_glass/shaders/shapeless_glass.vert"));
    const QByteArray glassFrag = readQrcText(QStringLiteral(":/effects/shapeless_glass/shaders/shapeless_glass.frag"));

    if (kawaseVert.isEmpty() || kawaseFrag.isEmpty() || glassVert.isEmpty() || glassFrag.isEmpty()) {
        m_shaderError = QStringLiteral("Embedded GLSL shader resources missing");
        return false;
    }

    m_kawaseShader = ShaderManager::instance()->loadShaderFromCode(header + kawaseVert, header + kawaseFrag);
    if (!m_kawaseShader) {
        m_shaderError = QStringLiteral("Failed to compile/link Kawase shader");
        return false;
    }

    m_glassShader = ShaderManager::instance()->loadShaderFromCode(header + glassVert, header + glassFrag);
    if (!m_glassShader) {
        m_kawaseShader.reset();
        m_shaderError = QStringLiteral("Failed to compile/link Shapeless Glass shader");
        return false;
    }

    m_kawaseLoc.srcTex = m_kawaseShader->uniformLocation("u_srcTex");
    m_kawaseLoc.halfpixel = m_kawaseShader->uniformLocation("u_halfpixel");
    m_kawaseLoc.offset = m_kawaseShader->uniformLocation("u_offset");
    m_kawaseLoc.satComp = m_kawaseShader->uniformLocation("u_satComp");

    m_glassLoc.mvp = m_glassShader->uniformLocation("modelViewProjectionMatrix");
    m_glassLoc.backdropTex = m_glassShader->uniformLocation("u_backdropTex");
    m_glassLoc.resolution = m_glassShader->uniformLocation("u_resolution");
    m_glassLoc.captureOrigin = m_glassShader->uniformLocation("u_captureOrigin");
    m_glassLoc.captureSize = m_glassShader->uniformLocation("u_captureSize");
    m_glassLoc.blurTexel = m_glassShader->uniformLocation("u_blurTexel");
    m_glassLoc.opacity = m_glassShader->uniformLocation("u_opacity");
    m_glassLoc.cornerRadius = m_glassShader->uniformLocation("u_cornerRadius");
    m_glassLoc.mitosisK = m_glassShader->uniformLocation("u_mitosisK");
    m_glassLoc.shadowPad = m_glassShader->uniformLocation("u_shadowPad");
    m_glassLoc.rect1 = m_glassShader->uniformLocation("u_rect1");
    m_glassLoc.rect2 = m_glassShader->uniformLocation("u_rect2");
    m_glassLoc.rect3 = m_glassShader->uniformLocation("u_rect3");
    m_glassLoc.tintColor = m_glassShader->uniformLocation("u_tintColor");
    m_glassLoc.bgBlur = m_glassShader->uniformLocation("u_bgBlur");
    m_glassLoc.edgeBlur = m_glassShader->uniformLocation("u_edgeBlur");
    m_glassLoc.saturation = m_glassShader->uniformLocation("u_saturation");
    m_glassLoc.contrast = m_glassShader->uniformLocation("u_contrast");
    m_glassLoc.gain = m_glassShader->uniformLocation("u_gain");
    m_glassLoc.lightPower = m_glassShader->uniformLocation("u_lightPower");
    m_glassLoc.styleMode = m_glassShader->uniformLocation("u_styleMode");
    m_glassLoc.neuroIntensity = m_glassShader->uniformLocation("u_neuroIntensity");
    m_glassLoc.neuroPanelTone = m_glassShader->uniformLocation("u_neuroPanelTone");
    m_glassLoc.neuroShadowStrength = m_glassShader->uniformLocation("u_neuroShadowStrength");
    m_glassLoc.grainStrength = m_glassShader->uniformLocation("u_grainStrength");
    m_glassLoc.surfaceColor = m_glassShader->uniformLocation("u_surfaceColor");

    m_shaderError.clear();
    return true;
}

void ShapelessGlassEffect::upsertWindowConfig(const WindowGlassConfig &cfg)
{
    if (!cfg.dbusOwner.isEmpty() && !m_serviceWatcher->watchedServices().contains(cfg.dbusOwner)) {
        m_serviceWatcher->addWatchedService(cfg.dbusOwner);
    }
    m_configs.insert(cfg.widgetId, cfg);
    repaintMatchedWindows(cfg.widgetId);
}

void ShapelessGlassEffect::removeWindowConfig(const QString &widgetId)
{
    if (!m_configs.contains(widgetId)) {
        return;
    }
    repaintMatchedWindows(widgetId);
    m_configs.remove(widgetId);
    if (m_configs.isEmpty()) {
        effects->makeOpenGLContextCurrent();
        m_windowData.clear();
    }
}

void ShapelessGlassEffect::clearAllConfigs()
{
    if (m_configs.isEmpty()) {
        return;
    }
    repaintMatchedWindows();
    m_configs.clear();
    effects->makeOpenGLContextCurrent();
    m_windowData.clear();
}

void ShapelessGlassEffect::onDBusServiceUnregistered(const QString &serviceName)
{
    m_serviceWatcher->removeWatchedService(serviceName);
    QStringList toRemove;
    for (auto it = m_configs.constBegin(); it != m_configs.constEnd(); ++it) {
        if (it.value().dbusOwner == serviceName) {
            toRemove.append(it.key());
        }
    }
    if (toRemove.isEmpty()) {
        return;
    }
    for (const QString &wid : toRemove) {
        repaintMatchedWindows(wid);
        m_configs.remove(wid);
    }
    if (m_configs.isEmpty()) {
        effects->makeOpenGLContextCurrent();
        m_windowData.clear();
    }
}

void ShapelessGlassEffect::onWindowDeleted(EffectWindow *w)
{
    auto it = m_windowData.find(w);
    if (it != m_windowData.end()) {
        effects->makeOpenGLContextCurrent();
        m_windowData.erase(it);
    }
}

void ShapelessGlassEffect::onWindowFrameGeometryChanged(EffectWindow *w, const RectF &oldGeometry)
{
    if (!w || w->isDeleted()) {
        return;
    }
    const WindowGlassConfig *cfg = findConfigForWindow(w);
    if (!cfg || !cfg->enabled) {
        return;
    }
    // Always repaint a 2px safety collar around the window's previous frame so fractional
    // Wayland drag positions or sub-pixel rim pixels can never leave 1px edge slivers behind.
    if (!oldGeometry.isEmpty()) {
        effects->addRepaint(oldGeometry.toAlignedRect().grownBy(QMargins(2, 2, 2, 2)));
    }
    auto it = m_windowData.find(w);
    if (it != m_windowData.end()) {
        for (auto &[viewPtr, fbos] : it->second.perViewFbos) {
            fbos.captureValid = false;
        }
    }
}

void ShapelessGlassEffect::onViewRemoved(RenderView *view)
{
    if (m_currentView == view) {
        m_currentView = nullptr;
    }
    bool contextBound = false;
    for (auto &[win, rd] : m_windowData) {
        auto it = rd.perViewFbos.find(view);
        if (it != rd.perViewFbos.end()) {
            if (!contextBound) {
                effects->makeOpenGLContextCurrent();
                contextBound = true;
            }
            rd.perViewFbos.erase(it);
        }
    }
}

const WindowGlassConfig *ShapelessGlassEffect::findConfigForWindow(const EffectWindow *w) const
{
    if (!w || m_configs.isEmpty()) {
        return nullptr;
    }
    const qint64 wPid = static_cast<qint64>(w->pid());
    const SurfaceInterface *surf = w->surface();
    const quint32 wSurfId = surf ? surf->id() : 0;

    // 1. Primary exact Wayland key: (pid, wl_surface_id)
    if (wSurfId != 0) {
        for (auto it = m_configs.constBegin(); it != m_configs.constEnd(); ++it) {
            const WindowGlassConfig &cfg = it.value();
            if (cfg.surfaceId != 0 && cfg.surfaceId == wSurfId && (cfg.pid <= 0 || wPid <= 0 || cfg.pid == wPid)) {
                return &cfg;
            }
        }
    }

    // 2. Fallback match by (pid + matchHint) while strictly excluding hotspots & fullscreen stage
    const QString caption = w->caption();
    const QString role = w->windowRole();
    const QString wClass = w->windowClass();
    if (caption.startsWith(QLatin1String("Shapeless Fullscreen"), Qt::CaseInsensitive)
        || role.contains(QLatin1String("hotspot"), Qt::CaseInsensitive)
        || wClass.contains(QLatin1String("hotspot"), Qt::CaseInsensitive)) {
        return nullptr;
    }

    for (auto it = m_configs.constBegin(); it != m_configs.constEnd(); ++it) {
        const WindowGlassConfig &cfg = it.value();
        if (cfg.pid > 0 && wPid > 0 && cfg.pid != wPid) {
            continue;
        }
        if (cfg.matchHint.isEmpty()) {
            continue;
        }
        if (caption.startsWith(cfg.matchHint, Qt::CaseInsensitive)
            || role.compare(cfg.matchHint, Qt::CaseInsensitive) == 0
            || wClass.contains(cfg.matchHint, Qt::CaseInsensitive)) {
            return &cfg;
        }
    }
    return nullptr;
}

void ShapelessGlassEffect::repaintMatchedWindows(const QString &widgetIdFilter)
{
    const auto windows = effects->stackingOrder();
    for (EffectWindow *w : windows) {
        const WindowGlassConfig *cfg = findConfigForWindow(w);
        if (!cfg) {
            continue;
        }
        if (!widgetIdFilter.isEmpty() && cfg->widgetId != widgetIdFilter) {
            continue;
        }
        w->addRepaintFull();
    }
}

QString ShapelessGlassEffect::buildStatusJson() const
{
    QJsonObject obj;
    obj.insert(QStringLiteral("version"), QString(kPluginVersion));
    obj.insert(QStringLiteral("gl_valid"), m_glValid);
    obj.insert(QStringLiteral("shader_error"), m_shaderError);
    obj.insert(QStringLiteral("registered_count"), static_cast<int>(m_configs.size()));

    QJsonArray registeredArr;
    for (auto it = m_configs.constBegin(); it != m_configs.constEnd(); ++it) {
        QJsonObject c;
        c.insert(QStringLiteral("widget_id"), it.value().widgetId);
        c.insert(QStringLiteral("enabled"), it.value().enabled);
        c.insert(QStringLiteral("pid"), it.value().pid);
        c.insert(QStringLiteral("surface_id"), static_cast<qint64>(it.value().surfaceId));
        c.insert(QStringLiteral("opacity"), static_cast<double>(it.value().opacity));
        registeredArr.append(c);
    }
    obj.insert(QStringLiteral("registered"), registeredArr);

    QJsonArray matchedArr;
    const auto windows = effects->stackingOrder();
    for (EffectWindow *w : windows) {
        if (const WindowGlassConfig *cfg = findConfigForWindow(w)) {
            QJsonObject m;
            m.insert(QStringLiteral("widget_id"), cfg->widgetId);
            m.insert(QStringLiteral("caption"), w->caption());
            m.insert(QStringLiteral("surface_id"), w->surface() ? static_cast<qint64>(w->surface()->id()) : 0);
            m.insert(QStringLiteral("visible"), w->isVisible());
            matchedArr.append(m);
        }
    }
    obj.insert(QStringLiteral("matched_windows"), matchedArr);

    return QString::fromUtf8(QJsonDocument(obj).toJson(QJsonDocument::Compact));
}

QString ShapelessGlassEffect::buildWindowTransparencyJson() const
{
    auto regionArea = [](const RegionF &reg, const RectF &bounds) -> double {
        if (reg.isEmpty() || bounds.width() <= 0.0 || bounds.height() <= 0.0) {
            return 0.0;
        }
        const RegionF clipped = reg.intersected(bounds);
        double area = 0.0;
        for (const RectF &r : clipped.rects()) {
            if (r.width() > 0.0 && r.height() > 0.0) {
                area += r.width() * r.height();
            }
        }
        return area;
    };

    QJsonObject out;
    const auto windows = effects->stackingOrder();
    for (EffectWindow *w : windows) {
        if (!w || w->isDeleted() || w->isDesktop() || w->isDock() || w->isMinimized()) {
            continue;
        }
        const QString winId = w->internalId().toString();
        if (winId.isEmpty()) {
            continue;
        }
        const double opacity = static_cast<double>(w->opacity());
        double alphaMul = 1.0;
        bool hasAlpha = true;
        double opaqueRatio = 0.0;
        double blurRatio = 0.0;

        if (const SurfaceInterface *surf = w->surface()) {
            alphaMul = surf->alphaMultiplier();
            const QSizeF ssz = surf->size();
            const double totalArea = ssz.width() * ssz.height();
            if (totalArea > 1.0) {
                const RectF bounds(0.0, 0.0, ssz.width(), ssz.height());
                opaqueRatio = std::clamp(regionArea(surf->opaque(), bounds) / totalArea, 0.0, 1.0);
                blurRatio = std::clamp(regionArea(surf->blurRegion(), bounds) / totalArea, 0.0, 1.0);
            }
        }
        if (const WindowItem *wi = w->windowItem()) {
            if (const SurfaceItem *si = wi->surfaceItem()) {
                hasAlpha = si->hasAlphaChannel();
            }
        }

        QJsonObject entry;
        entry.insert(QStringLiteral("opacity"), std::round(opacity * 1000.0) / 1000.0);
        entry.insert(QStringLiteral("alpha_multiplier"), std::round(alphaMul * 1000.0) / 1000.0);
        entry.insert(QStringLiteral("has_alpha"), hasAlpha);
        entry.insert(QStringLiteral("opaque_ratio"), std::round(opaqueRatio * 1000.0) / 1000.0);
        entry.insert(QStringLiteral("blur_ratio"), std::round(blurRatio * 1000.0) / 1000.0);
        out.insert(winId, entry);
    }

    return QString::fromUtf8(QJsonDocument(out).toJson(QJsonDocument::Compact));
}

void ShapelessGlassEffect::prePaintScreen(ScreenPrePaintData &data)
{
    // Track the active per-output RenderView so our persistent 1x backdrop cache
    // stays consistent across double/triple-buffered swapchain framebuffers.
    m_currentView = data.view;
    // KWin 6.8 BackgroundEffectItem handles repaint expansion behind each glass window
    // directly inside the scene graph in the exact coordinate space of every output.
    effects->prePaintScreen(data);
}

void ShapelessGlassEffect::postPaintScreen()
{
    effects->postPaintScreen();
    m_currentView = nullptr;
}

void ShapelessGlassEffect::prePaintWindow(RenderView *view, EffectWindow *w, WindowPrePaintData &data)
{
    effects->prePaintWindow(view, w, data);

    const WindowGlassConfig *cfg = m_glValid ? findConfigForWindow(w) : nullptr;
    const bool activeGlass = cfg && cfg->enabled && cfg->opacity > 0.001f && !w->isDeleted();

    if (activeGlass) {
        data.setTranslucent();
        if (WindowItem *winItem = w->windowItem()) {
            WindowRenderData &rd = m_windowData[w];
            if (!rd.bgItem) {
                rd.bgItem = std::make_unique<BackgroundEffectItem>(winItem);
                rd.bgItem->setPixelsToExpandRepaintsBelowOpaqueRegions(kExpandLogicalPx);
                connect(w,
                        &EffectWindow::windowFrameGeometryChanged,
                        this,
                        &ShapelessGlassEffect::onWindowFrameGeometryChanged,
                        Qt::UniqueConnection);
            }
            const QSizeF sz = w->size();
            if (rd.lastBgItemSize != sz) {
                rd.bgItem->setEffectBoundingRect(RectF(QPointF(0.0, 0.0), sz));
                rd.lastBgItemSize = sz;
            }
        }
    } else {
        auto it = m_windowData.find(w);
        if (it != m_windowData.end()) {
            if (it->second.bgItem) {
                it->second.bgItem.reset();
                it->second.lastBgItemSize = QSizeF();
            }
            for (auto &[viewPtr, fbos] : it->second.perViewFbos) {
                fbos.captureValid = false;
            }
        }
    }
}

bool ShapelessGlassEffect::drawWindow(const RenderTarget &renderTarget,
                                      const RenderViewport &viewport,
                                      EffectWindow *w,
                                      int mask,
                                      const Region &deviceRegion,
                                      WindowPaintData &data)
{
    if (m_glValid && w && !w->isDeleted()) {
        if (const WindowGlassConfig *cfg = findConfigForWindow(w)) {
            if (cfg->enabled && (cfg->opacity * static_cast<float>(data.opacity())) > 0.001f) {
                renderGlassBehind(renderTarget, viewport, w, deviceRegion, data, *cfg);
            }
        }
    }
    return effects->drawWindow(renderTarget, viewport, w, mask, deviceRegion, data);
}

void ShapelessGlassEffect::renderFullscreenQuad()
{
    static constexpr std::array<GLVertex2D, 6> kQuadVertices = {
        GLVertex2D{QVector2D(-1.0f, -1.0f), QVector2D(0.0f, 0.0f)},
        GLVertex2D{QVector2D( 1.0f, -1.0f), QVector2D(1.0f, 0.0f)},
        GLVertex2D{QVector2D( 1.0f,  1.0f), QVector2D(1.0f, 1.0f)},
        GLVertex2D{QVector2D(-1.0f, -1.0f), QVector2D(0.0f, 0.0f)},
        GLVertex2D{QVector2D( 1.0f,  1.0f), QVector2D(1.0f, 1.0f)},
        GLVertex2D{QVector2D(-1.0f,  1.0f), QVector2D(0.0f, 1.0f)},
    };
    GLVertexBuffer *vbo = GLVertexBuffer::streamingBuffer();
    vbo->reset();
    vbo->setVertices(kQuadVertices);
    vbo->render(GL_TRIANGLES);
}

void ShapelessGlassEffect::runKawasePass(GLTexture *src, PassFbo &dst, float offset, float satComp)
{
    GLFramebuffer::pushFramebuffer(dst.fbo.get());
    src->bind();
    m_kawaseShader->setUniform(
        m_kawaseLoc.halfpixel,
        QVector2D(0.5f / static_cast<float>(std::max(1, src->width())),
                  0.5f / static_cast<float>(std::max(1, src->height()))));
    m_kawaseShader->setUniform(m_kawaseLoc.offset, offset);
    m_kawaseShader->setUniform(m_kawaseLoc.satComp, satComp);
    renderFullscreenQuad();
    src->unbind();
    GLFramebuffer::popFramebuffer();
}

GLTexture *ShapelessGlassEffect::runProgressiveBlur(ViewFboSet &fbos, int capDevW, int capDevH, float bgBlur)
{
    const float b = std::clamp(bgBlur, 0.0f, 1.0f);
    if (b <= 0.0005f) {
        return fbos.capture.tex.get();
    }

    // Use 16-bit float intermediate FBOs (with automatic RGBA8 fallback in PassFbo::ensure)
    // to eliminate 8-bit quantization grain/banding across multi-pass Dual-Kawase cascades.
    const GLenum blurFmt = GL_RGBA16F;
    const QSize fullSize(capDevW, capDevH);
    const QSize halfSize(std::max(2, (capDevW + 1) / 2), std::max(2, (capDevH + 1) / 2));
    const QSize quarterSize(std::max(2, (halfSize.width() + 1) / 2), std::max(2, (halfSize.height() + 1) / 2));
    const QSize eighthSize(std::max(2, (quarterSize.width() + 1) / 2), std::max(2, (quarterSize.height() + 1) / 2));
    const QSize sixteenthSize(std::max(2, (eighthSize.width() + 1) / 2), std::max(2, (eighthSize.height() + 1) / 2));

    ShaderBinder kawaseBinder(m_kawaseShader.get());
    m_kawaseShader->setUniform(m_kawaseLoc.srcTex, 0);

    // Stage 1 (1%..5%): Native 1x 2-pass blur (sigma 0.0 -> 1.4 px) — zero downsampling jump!
    if (b <= 0.05f) {
        if (!fbos.fullA.ensure(fullSize, blurFmt) || !fbos.fullB.ensure(fullSize, blurFmt)) {
            return fbos.capture.tex.get();
        }
        const float t = b / 0.05f;
        const float o = 1.95f * std::pow(t, 0.85f);
        runKawasePass(fbos.capture.tex.get(), fbos.fullA, o, 1.0f);
        runKawasePass(fbos.fullA.tex.get(), fbos.fullB, o, 1.0f + 0.04f * t);
        return fbos.fullB.tex.get();
    }

    if (!fbos.fullA.ensure(fullSize, blurFmt) || !fbos.half.ensure(halfSize, blurFmt)) {
        return fbos.capture.tex.get();
    }

    // Stage 2 (6%..14%): 1-octave Dual-Kawase (1x -> 1/2x -> 1x, sigma 1.6 -> 3.3 px)
    if (b <= 0.14f) {
        const float t = (b - 0.05f) / 0.09f;
        const float oDn = 1.00f + 0.65f * t;
        const float oMid = 1.65f * t;
        const float oUp = 0.90f + 0.75f * t;

        runKawasePass(fbos.capture.tex.get(), fbos.half, oDn, 1.0f);
        if (oMid > 0.01f && fbos.halfScratch.ensure(halfSize, blurFmt)) {
            runKawasePass(fbos.half.tex.get(), fbos.halfScratch, oMid, 1.0f);
            runKawasePass(fbos.halfScratch.tex.get(), fbos.half, oMid, 1.0f);
        }
        runKawasePass(fbos.half.tex.get(), fbos.fullA, oUp, 1.05f);
        return fbos.fullA.tex.get();
    }

    if (!fbos.quarter.ensure(quarterSize, blurFmt)) {
        return fbos.capture.tex.get();
    }

    // Stage 3 (15%..30%): 2-octave Dual-Kawase (.. -> 1/4x -> .., sigma 3.5 -> 6.8 px)
    if (b <= 0.30f) {
        const float t = (b - 0.14f) / 0.16f;
        const float oDn = 1.00f + 0.65f * t;
        const float oMid = 1.65f * t;
        const float oUp = 0.95f + 0.70f * t;

        runKawasePass(fbos.capture.tex.get(), fbos.half, oDn, 1.0f);
        runKawasePass(fbos.half.tex.get(), fbos.quarter, oDn, 1.0f);
        if (oMid > 0.01f && fbos.quarterScratch.ensure(quarterSize, blurFmt)) {
            runKawasePass(fbos.quarter.tex.get(), fbos.quarterScratch, oMid, 1.0f);
            runKawasePass(fbos.quarterScratch.tex.get(), fbos.quarter, oMid, 1.0f);
        }
        runKawasePass(fbos.quarter.tex.get(), fbos.half, oUp, 1.0f);
        runKawasePass(fbos.half.tex.get(), fbos.fullA, oUp, 1.06f);
        return fbos.fullA.tex.get();
    }

    if (!fbos.eighth.ensure(eighthSize, blurFmt)) {
        return fbos.capture.tex.get();
    }

    // Stage 4 (31%..58%): 3-octave Dual-Kawase (.. -> 1/8x -> .., sigma 7.2 -> 13.8 px)
    if (b <= 0.58f) {
        const float t = (b - 0.30f) / 0.28f;
        const float oDn = 1.00f + 0.65f * t;
        const float oMid = 1.65f * t;
        const float oUp = 0.95f + 0.70f * t;

        runKawasePass(fbos.capture.tex.get(), fbos.half, oDn, 1.0f);
        runKawasePass(fbos.half.tex.get(), fbos.quarter, oDn, 1.0f);
        runKawasePass(fbos.quarter.tex.get(), fbos.eighth, oDn, 1.0f);
        if (oMid > 0.01f && fbos.eighthScratch.ensure(eighthSize, blurFmt)) {
            runKawasePass(fbos.eighth.tex.get(), fbos.eighthScratch, oMid, 1.0f);
            runKawasePass(fbos.eighthScratch.tex.get(), fbos.eighth, oMid, 1.0f);
        }
        runKawasePass(fbos.eighth.tex.get(), fbos.quarter, oUp, 1.0f);
        runKawasePass(fbos.quarter.tex.get(), fbos.half, oUp, 1.0f);
        runKawasePass(fbos.half.tex.get(), fbos.fullA, oUp, 1.06f);
        return fbos.fullA.tex.get();
    }

    if (!fbos.sixteenth.ensure(sixteenthSize, blurFmt)) {
        return fbos.capture.tex.get();
    }

    // Stage 5 (59%..100%): 4-octave Dual-Kawase (.. -> 1/16x -> .., sigma 14.5 -> 27.7 px)
    const float t = (b - 0.58f) / 0.42f;
    const float oDn = 1.00f + 0.65f * t;
    const float oMid = 1.65f * t;
    const float oUp = 0.95f + 0.70f * t;

    runKawasePass(fbos.capture.tex.get(), fbos.half, oDn, 1.0f);
    runKawasePass(fbos.half.tex.get(), fbos.quarter, oDn, 1.0f);
    runKawasePass(fbos.quarter.tex.get(), fbos.eighth, oDn, 1.0f);
    runKawasePass(fbos.eighth.tex.get(), fbos.sixteenth, oDn, 1.0f);
    if (oMid > 0.01f && fbos.sixteenthScratch.ensure(sixteenthSize, blurFmt)) {
        runKawasePass(fbos.sixteenth.tex.get(), fbos.sixteenthScratch, oMid, 1.0f);
        runKawasePass(fbos.sixteenthScratch.tex.get(), fbos.sixteenth, oMid, 1.0f);
    }
    runKawasePass(fbos.sixteenth.tex.get(), fbos.eighth, oUp, 1.0f);
    runKawasePass(fbos.eighth.tex.get(), fbos.quarter, oUp, 1.0f);
    runKawasePass(fbos.quarter.tex.get(), fbos.half, oUp, 1.0f);
    runKawasePass(fbos.half.tex.get(), fbos.fullA, oUp, 1.06f);
    return fbos.fullA.tex.get();
}

void ShapelessGlassEffect::renderGlassBehind(const RenderTarget &renderTarget,
                                             const RenderViewport &viewport,
                                             EffectWindow *w,
                                             const Region &deviceRegion,
                                             WindowPaintData &data,
                                             const WindowGlassConfig &cfg)
{
    if (deviceRegion.isEmpty()) {
        return;
    }

    const RectF winLogical = w->frameGeometry();
    if (winLogical.width() < 2.0 || winLogical.height() < 2.0) {
        return;
    }

    const double scale = std::max(0.25, viewport.scale());
    const double sx = std::max(0.01, data.xScale());
    const double sy = std::max(0.01, data.yScale());

    const RectF paintedLogical(
        winLogical.x() + data.xTranslation(),
        winLogical.y() + data.yTranslation(),
        winLogical.width() * sx,
        winLogical.height() * sy);

    // Snap rendered glass quad strictly to KWin's integer device pixel grid (matches
    // ItemRendererOpenGL and prevents sub-pixel 1px edge slivers during Wayland drags).
    const double x0Dev = std::round(paintedLogical.left() * scale);
    const double y0Dev = std::round(paintedLogical.top() * scale);
    const double x1Dev = std::round(paintedLogical.right() * scale);
    const double y1Dev = std::round(paintedLogical.bottom() * scale);
    const double wDevD = std::max(1.0, x1Dev - x0Dev);
    const double hDevD = std::max(1.0, y1Dev - y0Dev);
    const RectF snappedLogical(x0Dev / scale, y0Dev / scale, wDevD / scale, hDevD / scale);

    const Rect viewportLogical = viewport.renderRect().toAlignedRect();
    if (!snappedLogical.intersects(viewport.renderRect()) || viewportLogical.isEmpty()) {
        return;
    }

    const QMargins expandMargins(kExpandLogicalPx, kExpandLogicalPx, kExpandLogicalPx, kExpandLogicalPx);
    const Rect captureLogical = snappedLogical.toAlignedRect().grownBy(expandMargins).intersected(viewportLogical);
    if (captureLogical.isEmpty()) {
        return;
    }

    const int capDevW = std::max(2, static_cast<int>(std::lround(captureLogical.width() * scale)));
    const int capDevH = std::max(2, static_cast<int>(std::lround(captureLogical.height() * scale)));

    GLenum texFormat = GL_RGBA8;
    if (GLTexture *rtTex = renderTarget.texture()) {
        if (rtTex->internalFormat() == GL_RGBA16F) {
            texFormat = GL_RGBA16F;
        }
    }

    WindowRenderData &rd = m_windowData[w];
    const RenderView *viewKey = m_currentView;
    const bool hasPersistentView = (viewKey != nullptr);
    ViewFboSet &fbos = rd.perViewFbos[viewKey];

    // Keep persistent capture FBO at 1x device resolution so partial-damage sub-rect blits
    // align 1:1 to output pixels with zero half-pixel seams and zero stale-glass feedback.
    bool captureReallocated = false;
    if (!fbos.capture.ensure(QSize(capDevW, capDevH), texFormat, &captureReallocated)) {
        return;
    }
    if (captureReallocated) {
        fbos.captureValid = false;
    }

    // Save GL state we touch so KWin's scene renderer stays completely undisturbed
    const GLboolean prevBlend = glIsEnabled(GL_BLEND);
    const GLboolean prevScissor = glIsEnabled(GL_SCISSOR_TEST);
    GLint prevScissorBox[4] = {0, 0, 0, 0};
    glGetIntegerv(GL_SCISSOR_BOX, prevScissorBox);
    GLint prevViewport[4] = {0, 0, 0, 0};
    glGetIntegerv(GL_VIEWPORT, prevViewport);
    GLint prevActiveTex = GL_TEXTURE0;
    glGetIntegerv(GL_ACTIVE_TEXTURE, &prevActiveTex);

    auto restoreGlState = [&]() {
        glViewport(prevViewport[0], prevViewport[1], prevViewport[2], prevViewport[3]);
        glScissor(prevScissorBox[0], prevScissorBox[1], prevScissorBox[2], prevScissorBox[3]);
        if (prevBlend) {
            glEnable(GL_BLEND);
        } else {
            glDisable(GL_BLEND);
        }
        if (prevScissor) {
            glEnable(GL_SCISSOR_TEST);
        } else {
            glDisable(GL_SCISSOR_TEST);
        }
        glActiveTexture(static_cast<GLenum>(prevActiveTex));
    };

    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_BLEND);
    glActiveTexture(GL_TEXTURE0);

    // Pass 0: Update persistent 1x clean backdrop cache from live backbuffer.
    // On partial-damage frames over a stationary window (e.g. cursor/panel hover), renderTarget
    // only has clean underlying windows INSIDE deviceRegion; outside deviceRegion it still holds
    // Frame N-1's already-darkened glass. Using mapFromDeviceCoordinatesContained + sub-rect blits
    // preserves clean cached pixels outside deviceRegion and eliminates darkening feedback trails.
    const Region dirtyLogical = viewport.mapFromDeviceCoordinatesContained(deviceRegion).intersected(captureLogical);
    const Rect paintedOnScreen = snappedLogical.toAlignedRect().intersected(viewportLogical);
    const bool fullWindowDamaged =
        deviceRegion.contains(viewport.deviceRect())
        || (!paintedOnScreen.isEmpty() && dirtyLogical.contains(paintedOnScreen));
    const bool needFullBlit =
        !hasPersistentView
        || !fbos.captureValid
        || fbos.lastCaptureLogical != captureLogical
        || fbos.lastRenderTargetSize != renderTarget.size()
        || std::abs(fbos.lastScale - scale) > 1e-4
        || fullWindowDamaged;

    if (needFullBlit) {
        const Rect dstFull(0, 0, capDevW, capDevH);
        if (!fbos.capture.fbo->blitFromRenderTarget(renderTarget, viewport, captureLogical, dstFull)) {
            restoreGlState();
            return;
        }
        fbos.lastCaptureLogical = captureLogical;
        fbos.lastRenderTargetSize = renderTarget.size();
        fbos.lastScale = scale;
        fbos.captureValid = hasPersistentView;
    } else if (!dirtyLogical.isEmpty()) {
        for (const Rect &r : dirtyLogical.rects()) {
            const int dx0 = std::clamp(
                static_cast<int>(std::lround((r.left() - captureLogical.left()) * scale)), 0, capDevW);
            const int dy0 = std::clamp(
                static_cast<int>(std::lround((r.top() - captureLogical.top()) * scale)), 0, capDevH);
            const int dx1 = std::clamp(
                static_cast<int>(std::lround((r.right() - captureLogical.left()) * scale)), 0, capDevW);
            const int dy1 = std::clamp(
                static_cast<int>(std::lround((r.bottom() - captureLogical.top()) * scale)), 0, capDevH);
            if (dx1 > dx0 && dy1 > dy0) {
                const Rect dstSub(dx0, dy0, dx1 - dx0, dy1 - dy0);
                fbos.capture.fbo->blitFromRenderTarget(renderTarget, viewport, r, dstSub);
            }
        }
    }

    // Pass 1..K: Smooth noise-free progressive Dual-Kawase pyramid (skipped for zero-blur styles)
    const bool needsBlur = (cfg.styleMode == 0 || cfg.styleMode == 1) && cfg.bgBlur > 0.0005f;
    GLTexture *backdropTex = needsBlur
        ? runProgressiveBlur(fbos, capDevW, capDevH, cfg.bgBlur)
        : fbos.capture.tex.get();

    // Pass Final: Render Shapeless Liquid Glass (Snell + DaVinci + Mitosis + RimGlow) into renderTarget
    {
        ShaderBinder glassBinder(m_glassShader.get());
        backdropTex->bind();

        QMatrix4x4 mvp = viewport.projectionMatrix();
        mvp.translate(static_cast<float>(x0Dev), static_cast<float>(y0Dev));

        const QVector2D resLogical(static_cast<float>(winLogical.width()),
                                   static_cast<float>(winLogical.height()));
        const QVector2D captureOriginInWin(
            static_cast<float>((captureLogical.left() - snappedLogical.left()) / sx),
            static_cast<float>((captureLogical.top() - snappedLogical.top()) / sy));
        const QVector2D captureSizeInWin(
            static_cast<float>(captureLogical.width() / sx),
            static_cast<float>(captureLogical.height() / sy));
        const QVector2D blurTexel(
            1.0f / static_cast<float>(std::max(1, backdropTex->width())),
            1.0f / static_cast<float>(std::max(1, backdropTex->height())));

        // Fallback to full window rect if client hasn't pushed explicit rect1 yet
        QVector4D rect1 = cfg.rect1;
        if (rect1.z() <= 1.0f || rect1.w() <= 1.0f) {
            const float pad = cfg.shadowPad;
            rect1 = QVector4D(pad, pad,
                              std::max(1.0f, resLogical.x() - 2.0f * pad),
                              std::max(1.0f, resLogical.y() - 2.0f * pad));
        }

        const float combinedOpacity = std::clamp(cfg.opacity * static_cast<float>(data.opacity()), 0.0f, 1.0f);

        m_glassShader->setUniform(m_glassLoc.mvp, mvp);
        m_glassShader->setUniform(m_glassLoc.backdropTex, 0);
        m_glassShader->setUniform(m_glassLoc.resolution, resLogical);
        m_glassShader->setUniform(m_glassLoc.captureOrigin, captureOriginInWin);
        m_glassShader->setUniform(m_glassLoc.captureSize, captureSizeInWin);
        m_glassShader->setUniform(m_glassLoc.blurTexel, blurTexel);
        m_glassShader->setUniform(m_glassLoc.opacity, combinedOpacity);
        m_glassShader->setUniform(m_glassLoc.cornerRadius, cfg.cornerRadius);
        m_glassShader->setUniform(m_glassLoc.mitosisK, cfg.mitosisK);
        m_glassShader->setUniform(m_glassLoc.shadowPad, cfg.shadowPad);
        m_glassShader->setUniform(m_glassLoc.rect1, rect1);
        m_glassShader->setUniform(m_glassLoc.rect2, cfg.rect2);
        m_glassShader->setUniform(m_glassLoc.rect3, cfg.rect3);
        m_glassShader->setUniform(m_glassLoc.tintColor, cfg.tintColor);
        m_glassShader->setUniform(m_glassLoc.bgBlur, cfg.bgBlur);
        m_glassShader->setUniform(m_glassLoc.edgeBlur, cfg.edgeBlur);
        m_glassShader->setUniform(m_glassLoc.saturation, cfg.saturation);
        m_glassShader->setUniform(m_glassLoc.contrast, cfg.contrast);
        m_glassShader->setUniform(m_glassLoc.gain, cfg.gain);
        m_glassShader->setUniform(m_glassLoc.lightPower, cfg.lightPower);
        m_glassShader->setUniform(m_glassLoc.styleMode, static_cast<float>(cfg.styleMode));
        m_glassShader->setUniform(m_glassLoc.neuroIntensity, cfg.neuroIntensity);
        m_glassShader->setUniform(m_glassLoc.neuroPanelTone, cfg.neuroPanelTone);
        m_glassShader->setUniform(m_glassLoc.neuroShadowStrength, cfg.neuroShadowStrength);
        m_glassShader->setUniform(m_glassLoc.grainStrength, cfg.grainStrength);
        m_glassShader->setUniform(m_glassLoc.surfaceColor, cfg.surfaceColor);

        const float wDev = static_cast<float>(wDevD);
        const float hDev = static_cast<float>(hDevD);
        const std::array<GLVertex2D, 6> quad = {
            GLVertex2D{QVector2D(0.0f, 0.0f), QVector2D(0.0f, 0.0f)},
            GLVertex2D{QVector2D(wDev, 0.0f), QVector2D(1.0f, 0.0f)},
            GLVertex2D{QVector2D(wDev, hDev), QVector2D(1.0f, 1.0f)},
            GLVertex2D{QVector2D(0.0f, 0.0f), QVector2D(0.0f, 0.0f)},
            GLVertex2D{QVector2D(wDev, hDev), QVector2D(1.0f, 1.0f)},
            GLVertex2D{QVector2D(0.0f, hDev), QVector2D(0.0f, 1.0f)},
        };

        GLVertexBuffer *vbo = GLVertexBuffer::streamingBuffer();
        vbo->reset();
        vbo->setVertices(quad);

        glEnable(GL_BLEND);
        glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);

        const Region windowClipRt = viewport.mapToRenderTarget(snappedLogical.toAlignedRect());
        const bool clipToDamage = !deviceRegion.contains(viewport.deviceRect());
        const Region clipRt = clipToDamage
            ? viewport.mapToRenderTarget(viewport.mapFromDeviceCoordinatesAligned(deviceRegion))
                  .intersected(windowClipRt)
            : windowClipRt;
        if (!clipRt.isEmpty()) {
            glEnable(GL_SCISSOR_TEST);
            vbo->render(clipRt, GL_TRIANGLES, true);
            glDisable(GL_SCISSOR_TEST);
        }

        backdropTex->unbind();
    }

    restoreGlState();
}

} // namespace KWin
