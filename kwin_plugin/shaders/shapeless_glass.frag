// Shapeless - Native KWin 6 Zero-Latency Multi-Style Surface & Liquid Glass Shader (v1.1.0)
// Supports 4 visual presets (0=Glassy, 1=Matte Frost, 2=Obsidian Flat, 3=Tactile Soft)
// plus soft inward-feathered Neuromorphic edges (zero drag-trail edge bleed).

in vec2 v_panelUv;
out vec4 fragColor;

uniform sampler2D u_backdropTex;
uniform vec2 u_resolution;       // Window logical size in pixels (including shadowPad)
uniform vec2 u_captureOrigin;    // Capture rect top-left relative to window top-left (logical px)
uniform vec2 u_captureSize;      // Capture rect size (logical px)
uniform vec2 u_blurTexel;        // 1.0 / backdropTexSize
uniform float u_opacity;         // Combined QML visual opacity * KWin WindowPaintData opacity
uniform float u_cornerRadius;    // Corner radius in logical pixels
uniform float u_mitosisK;        // Liquid metaball bridge smoothness in logical pixels
uniform float u_shadowPad;       // Invisible shadow bleed margin in logical pixels
uniform vec4 u_rect1;            // Primary panel W1: (x, y, w, h) in padded logical pixels
uniform vec4 u_rect2;            // Mitosis child W2 (w <= 1 disables)
uniform vec4 u_rect3;            // Mitosis child W3 (w <= 1 disables)
uniform vec4 u_tintColor;        // Widget jewel glass tint RGBA
uniform float u_bgBlur;          // Background blur factor
uniform float u_edgeBlur;        // Edge bevel / refraction factor
uniform float u_saturation;      // Oklab saturation (default 1.40)
uniform float u_contrast;        // Contrast around 0.5 pivot (default 1.15)
uniform float u_gain;            // DaVinci Fusion gain (default 0.65)
uniform float u_lightPower;      // Specular rim exponent (default 3.0)
uniform float u_styleMode;          // 0=Glassy, 1=Matte Frost, 2=Obsidian Flat, 3=Tactile Soft
uniform float u_neuroIntensity;     // 0..1 soft feathered neumorphic edge intensity
uniform float u_neuroPanelTone;     // -0.50..+0.50 darken/lighten neumorphised panel
uniform float u_neuroShadowStrength;// 0.20..2.00 light & shadow strength multiplier
uniform float u_grainStrength;      // 0..0.15 acrylic / satin micro-grain
uniform vec4 u_surfaceColor;        // Per-style base surface RGBA

float sdRoundBox(vec2 p, vec4 rect, float r) {
    vec2 halfSize = rect.zw * 0.5;
    vec2 center = rect.xy + halfSize;
    float rr = min(r, min(halfSize.x, halfSize.y));
    vec2 q = abs(p - center) - (halfSize - vec2(rr));
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - rr;
}

float smin(float a, float b, float k) {
    if (k <= 0.0001) {
        return min(a, b);
    }
    float kr = k * 1.5;
    float h = max(kr - abs(a - b), 0.0) / kr;
    return min(a, b) - h * h * h * kr * (1.0 / 6.0);
}

float sceneSDF(vec2 p, float r) {
    float d = sdRoundBox(p, u_rect1, r);
    if (u_rect2.z > 1.0 && u_rect2.w > 1.0) {
        d = smin(d, sdRoundBox(p, u_rect2, r), u_mitosisK);
    }
    if (u_rect3.z > 1.0 && u_rect3.w > 1.0) {
        d = smin(d, sdRoundBox(p, u_rect3, r), u_mitosisK);
    }
    return d;
}

vec2 calcSmoothNormal(vec2 p, float rSoft, float eps) {
    float gx = sceneSDF(p + vec2(eps, 0.0), rSoft) - sceneSDF(p - vec2(eps, 0.0), rSoft);
    float gy = sceneSDF(p + vec2(0.0, eps), rSoft) - sceneSDF(p - vec2(0.0, eps), rSoft);
    vec2 g = vec2(gx, gy);
    float len = length(g);
    return (len > 1e-4) ? (g / len) : vec2(0.0, 0.0);
}

float gaussCdf(float x) {
    float cx = clamp(x, -12.0, 12.0);
    return 1.0 / (1.0 + exp(-1.702 * cx));
}

float ign(vec2 fc) {
    return fract(52.9829189 * fract(dot(fc, vec2(0.06711056, 0.00583715))));
}

vec2 logicalToBackdropUv(vec2 pLogical) {
    vec2 norm = (pLogical - u_captureOrigin) / max(u_captureSize, vec2(1.0));
    vec2 uv = vec2(norm.x, 1.0 - norm.y);
    vec2 lo = u_blurTexel * 0.5;
    return clamp(uv, lo, vec2(1.0) - lo);
}

vec3 srgbToLinear(vec3 c) {
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c));
}

vec3 linearToSrgb(vec3 c) {
    return mix(c * 12.92, 1.055 * pow(max(c, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
}

vec3 linearToOklab(vec3 c) {
    float l = 0.4122214708 * c.r + 0.5363325363 * c.g + 0.0514459929 * c.b;
    float m = 0.2119034982 * c.r + 0.6806995451 * c.g + 0.1073969566 * c.b;
    float s = 0.0883024619 * c.r + 0.2817188376 * c.g + 0.6299787005 * c.b;

    float l_ = pow(max(l, 0.0), 1.0 / 3.0);
    float m_ = pow(max(m, 0.0), 1.0 / 3.0);
    float s_ = pow(max(s, 0.0), 1.0 / 3.0);

    return vec3(
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    );
}

vec3 oklabToLinear(vec3 c) {
    float l_ = c.r + 0.3963377774 * c.g + 0.2158037573 * c.b;
    float m_ = c.r - 0.1055613458 * c.g - 0.0638541728 * c.b;
    float s_ = c.r - 0.0894841775 * c.g - 1.2914855480 * c.b;

    float l = l_ * l_ * l_;
    float m = m_ * m_ * m_;
    float s = s_ * s_ * s_;

    return vec3(
         4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    );
}

vec3 oklabSaturate(vec3 srgb, float sat) {
    if (abs(sat - 1.0) < 0.001) {
        return srgb;
    }
    vec3 lab = linearToOklab(srgbToLinear(clamp(srgb, 0.0, 1.0)));
    lab.gb *= sat;
    return linearToSrgb(clamp(oklabToLinear(lab), 0.0, 1.0));
}

float adjustedTintStrength(float baseStrength, vec3 bgRgb, vec3 tintRgb) {
    float strength = clamp(baseStrength, 0.0, 1.0);
    const vec3 grayW = vec3(0.299, 0.587, 0.114);
    float bgGray = dot(bgRgb, grayW);
    float tintGray = dot(tintRgb, grayW);
    float scale = clamp(abs(bgGray - tintGray), 0.0, 1.0);
    return strength * scale;
}

vec3 sampleScreenAmbient(vec4 panelRect) {
    float pad = 10.0;
    float x0 = panelRect.x;
    float y0 = panelRect.y;
    float w = max(panelRect.z, 1.0);
    float h = max(panelRect.w, 1.0);
    vec3 acc = vec3(0.0);
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 - pad, y0 + h * 0.25))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 - pad, y0 + h * 0.75))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w + pad, y0 + h * 0.25))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w + pad, y0 + h * 0.75))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w * 0.25, y0 - pad))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w * 0.75, y0 - pad))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w * 0.25, y0 + h + pad))).rgb;
    acc += texture(u_backdropTex, logicalToBackdropUv(vec2(x0 + w * 0.75, y0 + h + pad))).rgb;
    return acc * 0.125;
}

void main() {
    vec2 res = max(u_resolution, vec2(1.0));
    vec2 p = v_panelUv * res;
    float r = max(0.0, u_cornerRadius);
    float edgeBlur = clamp(u_edgeBlur, 0.0, 1.0);
    int mode = int(floor(u_styleMode + 0.5));
    float neuro = (mode == 2) ? 0.0 : clamp(u_neuroIntensity, 0.0, 1.0);
    if (mode == 3) {
        neuro = max(0.35, neuro);
    }

    float d1 = sdRoundBox(p, u_rect1, r);
    float d2 = (u_rect2.z > 1.0 && u_rect2.w > 1.0) ? sdRoundBox(p, u_rect2, r) : 1e6;
    float d3 = (u_rect3.z > 1.0 && u_rect3.w > 1.0) ? sdRoundBox(p, u_rect3, r) : 1e6;
    float d = d1;
    if (d2 < 1e5) {
        d = smin(d, d2, u_mitosisK);
    }
    if (d3 < 1e5) {
        d = smin(d, d3, u_mitosisK);
    }

    // Soft inward-feathered outer window edge when neumorphised (zero outside drag-trail bleed)
    float shadowStr = clamp(u_neuroShadowStrength, 0.20, 2.00);
    float panelTone = clamp(u_neuroPanelTone, -0.50, 0.50);
    float innerFeather = (mode == 0 || mode == 1)
                         ? mix(0.65, 6.2, neuro)
                         : ((mode == 3) ? mix(0.65, 3.2, neuro) : 0.65);
    float shapeAlpha = 1.0 - smoothstep(-innerFeather, 0.85, d);

    // Smooth Gaussian drop shadow + soft top-left neumorphic light halo strictly inside shadowPad
    vec4 shadow = vec4(0.0);
    if (u_shadowPad > 0.5) {
        float border = min(min(p.x, p.y), min(res.x - p.x, res.y - p.y));
        float padFade = smoothstep(0.0, max(4.0, u_shadowPad * 0.42), border);
        float shadowSigma = max(3.5, u_shadowPad * (0.30 + 0.14 * neuro));
        vec2 darkOff = vec2(neuro * 5.0, shadowSigma * 0.50 + neuro * 2.5);
        float dShadow = sceneSDF(p - darkOff, r);
        float darkGain = (neuro > 0.02 && mode != 2) ? mix(1.0, shadowStr, neuro) : 1.0;
        float darkA = clamp((0.30 + 0.20 * neuro) * darkGain * gaussCdf(-(dShadow + 1.0) / shadowSigma) * padFade, 0.0, 0.82);

        float lightA = 0.0;
        if (neuro > 0.02 && mode != 2) {
            vec2 lightOff = vec2(-neuro * 4.5, -neuro * 4.5);
            float dLight = sceneSDF(p - lightOff, r);
            float lightSigma = max(3.5, u_shadowPad * 0.36);
            lightA = clamp(((mode == 3) ? 0.15 : 0.12) * neuro * shadowStr * gaussCdf(-(dLight + 0.5) / lightSigma) * padFade, 0.0, 0.42);
        }
        shadow = vec4(vec3(1.0) * lightA, lightA) + vec4(0.0, 0.0, 0.0, darkA) * (1.0 - lightA);
    }

    if (shapeAlpha <= 0.0015 && shadow.a <= 0.0015) {
        fragColor = vec4(0.0);
        return;
    }

    vec4 activeRect = u_rect1;
    if (d2 < d1 && d2 <= d3) {
        activeRect = u_rect2;
    } else if (d3 < d1 && d3 < d2) {
        activeRect = u_rect3;
    }

    vec2 halfSize = max(activeRect.zw * 0.5, vec2(1.0));
    float minHalf = min(halfSize.x, halfSize.y);
    vec2 panelCenter = activeRect.xy + halfSize;
    vec2 posLocal = p - panelCenter;
    vec2 nPos = clamp(posLocal / halfSize, vec2(-1.0), vec2(1.0));
    float tlLight = 1.0 - smoothstep(0.0, 1.15, distance(nPos, vec2(-1.0, -1.0)));
    float brLight = 1.0 - smoothstep(0.0, 1.15, distance(nPos, vec2(1.0, 1.0)));
    float edgeDist = max(-d, 0.0);

    float noiseRaw = ign(gl_FragCoord.xy) - 0.5;
    float dither = noiseRaw / 255.0;

    float tintChroma = max(u_tintColor.r, max(u_tintColor.g, u_tintColor.b))
                     - min(u_tintColor.r, min(u_tintColor.g, u_tintColor.b));
    float chromaGate = smoothstep(0.05, 0.20, tintChroma);

    vec3 outlined = vec3(0.0);

    if (mode == 2) {
        // Style 2: Obsidian Flat (Linear / Raycast OLED minimal, crisp 1px border & top sheen)
        vec3 bgFlat = texture(u_backdropTex, logicalToBackdropUv(p)).rgb;
        float surfA = clamp(u_surfaceColor.a, 0.65, 1.0);
        vec3 baseCol = mix(bgFlat, u_surfaceColor.rgb, surfA);
        baseCol = mix(baseCol, u_tintColor.rgb, clamp(u_tintColor.a * chromaGate * 0.35, 0.0, 0.28));

        // Crisp 1px hairline border + delicate top sheen
        float hairline = exp(-(edgeDist * edgeDist) / 1.4) * shapeAlpha;
        float topEdge = (1.0 - smoothstep(0.0, 2.2, max(0.0, p.y - activeRect.y))) * shapeAlpha;
        outlined = mix(baseCol, vec3(1.0), clamp(hairline * 0.14 + topEdge * 0.09, 0.0, 0.30));
    } else if (mode == 3) {
        // Style 3: Tactile Soft (True Neumorphic Soft UI - clean uniform ceramic surface
        // matching inner elements, zero hard border, gentle convex dome shading)
        vec3 bgSoft = texture(u_backdropTex, logicalToBackdropUv(p)).rgb;
        float surfA = clamp(u_surfaceColor.a, 0.85, 1.0);
        vec3 baseCol = mix(bgSoft, u_surfaceColor.rgb, surfA);
        baseCol = mix(baseCol, u_tintColor.rgb, clamp(u_tintColor.a * chromaGate * 0.24, 0.0, 0.20));

        // Ultra-subtle continuous directional ceramic light across surface (keeps inner match intact)
        float diagLight = clamp((-nPos.x - nPos.y) * 0.5, -1.0, 1.0);
        float pillowWidth = mix(12.0, 30.0, neuro);
        float pillowEdge = 1.0 - smoothstep(0.0, pillowWidth, edgeDist);
        outlined = clamp(
            baseCol
            + vec3(diagLight * 0.022 * neuro * shadowStr)
            + vec3(tlLight * pillowEdge * 0.070 * neuro * shadowStr)
            - vec3(brLight * pillowEdge * 0.080 * neuro * shadowStr),
            0.0,
            1.0
        );
        outlined += vec3(noiseRaw * clamp(u_grainStrength, 0.0, 0.12));
    } else if (mode == 1) {
        // Style 1: Matte Frost (Fluent / macOS Acrylic - zero Snell distortion, frosted grain)
        vec3 bg = texture(u_backdropTex, logicalToBackdropUv(p)).rgb;
        vec3 graded = clamp(bg * mix(0.82, 1.0, u_gain * 0.5), 0.0, 1.0);
        float surfA = clamp(u_surfaceColor.a, 0.15, 0.85);
        vec3 frosted = mix(graded, u_surfaceColor.rgb, surfA);
        frosted = mix(frosted, u_tintColor.rgb, clamp(u_tintColor.a * chromaGate * 0.45, 0.0, 0.42));

        // Optional soft neumorphic pillow lift when enabled
        if (neuro > 0.01) {
            float pillowW = mix(14.0, 38.0, neuro);
            float pEdge = 1.0 - smoothstep(0.0, pillowW, edgeDist);
            frosted += vec3(1.0) * (tlLight * pEdge * 0.12 * neuro * shadowStr);
            frosted -= vec3(1.0) * (brLight * pEdge * 0.12 * neuro * shadowStr);
        }

        // Subtle acrylic micro-grain & clean diffused edge
        frosted += vec3(noiseRaw * clamp(u_grainStrength, 0.0, 0.15));
        float fineEdge = exp(-(edgeDist * edgeDist) / mix(2.0, 7.0, neuro)) * shapeAlpha;
        outlined = mix(frosted, vec3(1.0), clamp(fineEdge * (0.14 + 0.12 * tlLight) * (1.0 - neuro), 0.0, 0.35));
    } else {
        // Style 0: Glassy (Flagship Snell Liquid Glass + DaVinci Grade + Optional Neuromorphic Soft Edge)
        float bandWidth = clamp(140.0, 12.0, minHalf * 0.85);
        float edgeFactor = 1.0 - clamp(abs(min(d, 0.0)) / bandWidth, 0.0, 1.0);
        const float refrNormalPow = 11.0;
        float sEdge = smoothstep(0.0, 1.0, edgeFactor);
        float concaveFactor = 1.0 - sqrt(max(1.0 - pow(sEdge, refrNormalPow) * 0.996, 0.004));

        float rSoft = clamp(r * 1.5, min(32.0, minHalf), min(72.0, minHalf));
        float normEps = clamp(min(bandWidth * 0.18, rSoft * 0.45), 2.0, 18.0);
        vec2 outwardDir = calcSmoothNormal(p, rSoft, normEps);

        float refrStrength = clamp(0.20 * (edgeBlur / 0.215), 0.0, 0.45);
        float ior = 1.0 + refrStrength;
        vec3 glassNormal = normalize(vec3(outwardDir * concaveFactor, 1.0));
        vec3 refrRay = refract(vec3(0.0, 0.0, -1.0), glassNormal, 1.0 / ior);
        vec2 refrDir = (length(refrRay.xy) > 0.001) ? normalize(refrRay.xy) : vec2(0.0);

        float bezelPx = concaveFactor * min(bandWidth * 0.14, 22.0) * (refrStrength / 0.20);
        float bodyReach = min(38.0, minHalf);
        float bodyT = 1.0 - clamp(max(-d, 0.0) / max(bodyReach, 1.0), 0.0, 1.0);
        float bodyPx = (1.0 - sqrt(max(1.0 - bodyT * bodyT * 0.96, 0.04))) * 4.5 * (refrStrength / 0.20);

        vec2 baseShiftPx = -outwardDir * (bezelPx * 0.65 + bodyPx);
        float dispMag = bezelPx * 0.55;
        float fringe = 0.15 * 0.38;

        vec3 bg;
        if ((bezelPx + bodyPx) > 0.05) {
            vec2 uvR = logicalToBackdropUv(p + baseShiftPx + refrDir * (dispMag * (1.0 + fringe)));
            vec2 uvG = logicalToBackdropUv(p + baseShiftPx + refrDir * dispMag);
            vec2 uvB = logicalToBackdropUv(p + baseShiftPx + refrDir * (dispMag * (1.0 - fringe)));
            bg = vec3(
                texture(u_backdropTex, uvR).r,
                texture(u_backdropTex, uvG).g,
                texture(u_backdropTex, uvB).b
            );
        } else {
            bg = texture(u_backdropTex, logicalToBackdropUv(p)).rgb;
        }

        // DaVinci Fusion ColorCorrector grading (gain < 1 darkens, gain > 1 lifts cleanly toward luminous light glass)
        float lightLift = clamp(u_gain - 1.0, 0.0, 1.0);
        vec3 graded = (u_gain <= 1.0)
            ? clamp(bg * u_gain, 0.0, 1.0)
            : mix(bg, vec3(1.0), lightLift * 0.72);
        float contrastPivot = mix(0.5, 0.88, lightLift);
        graded = clamp((graded - contrastPivot) * u_contrast + contrastPivot, 0.0, 1.0);
        graded = oklabSaturate(graded, clamp(u_saturation, 0.0, 2.5));

        // 1. Base AutoTintAlpha veil (dark slate in dark glass, soft pearl white in light glass)
        float lightVeil = smoothstep(0.05, 0.35, lightLift);
        vec3 baseTintRgb = mix(vec3(0.1333, 0.1765, 0.2392), vec3(0.95, 0.965, 0.99), lightVeil);
        float baseTintAlpha = mix(0.0980, 0.24, lightVeil);
        vec3 tinted = mix(graded, baseTintRgb, adjustedTintStrength(baseTintAlpha, graded, baseTintRgb));

        // 2. Explicit widget glass tint (e.g. Music Player album-art jewel glass)
        float customTintMix = u_tintColor.a * mix(0.28, 0.96, chromaGate);
        vec3 jewelTint = oklabSaturate(u_tintColor.rgb, mix(1.0, 1.28, chromaGate));
        tinted = mix(tinted, jewelTint, clamp(customTintMix, 0.0, 0.72));

        // 3. Per-panel consistent RimGlow (softens into pillowy neuromorphic bevel when neuro > 0)
        float edgeBand = max(bandWidth * (0.22 + 0.16 * neuro), 0.1);
        float rimEdge = 1.0 - clamp(-min(d, 0.0) / edgeBand, 0.0, 1.0);
        float rimPow = mix(refrNormalPow, 4.0, neuro);
        float rimFalloff = 1.0 - sqrt(max(1.0 - pow(smoothstep(0.0, 1.0, rimEdge), rimPow) * 0.996, 0.004));

        vec3 ambRaw = sampleScreenAmbient(activeRect);
        vec3 ambLab = linearToOklab(srgbToLinear(clamp(ambRaw, 0.0, 1.0)));
        ambLab.x = clamp(max(ambLab.x, 0.56) * 1.18, 0.56, 0.90);
        ambLab.gb *= 1.35;
        vec3 ambReflect = linearToSrgb(clamp(oklabToLinear(ambLab), 0.0, 1.0));
        vec3 brRimColor = mix(vec3(1.0), ambReflect, 0.90);

        outlined = mix(tinted, vec3(1.0), clamp(tlLight * rimFalloff * mix(0.85, 0.08, neuro), 0.0, 1.0));
        outlined = mix(outlined, brRimColor, clamp(brLight * rimFalloff * mix(0.78, 0.06, neuro), 0.0, 1.0));

        // Broad, pillowy neumorphic inner light/shadow cushion scaled by shadow strength
        if (neuro > 0.01) {
            float pillowW = mix(16.0, 44.0, neuro);
            float pEdge = 1.0 - smoothstep(0.0, pillowW, edgeDist);
            outlined += vec3(1.0) * (tlLight * pEdge * 0.13 * neuro * shadowStr);
            outlined -= vec3(1.0) * (brLight * pEdge * 0.14 * neuro * shadowStr);
        }

        // Crisp 1px crystalline edge fades completely away in soft neumorphic glass mode
        float fineEdge = exp(-(edgeDist * edgeDist) / 2.0) * shapeAlpha;
        vec3 fineEdgeColor = mix(vec3(1.0), brRimColor, clamp(brLight / max(tlLight + brLight, 0.001), 0.0, 1.0));
        float fineEdgeAlpha = clamp(fineEdge * (0.12 + 0.22 * max(tlLight, brLight)) * (1.0 - neuro), 0.0, 0.50);
        outlined = mix(outlined, fineEdgeColor, fineEdgeAlpha);
    }

    // Neumorphised panel readability darken/lighten offset (-50% to +50%)
    if ((neuro > 0.01 || mode == 3) && abs(panelTone) > 0.002) {
        if (panelTone < 0.0) {
            outlined = mix(outlined, vec3(0.03, 0.04, 0.07), clamp(-panelTone, 0.0, 0.50));
        } else {
            outlined = mix(outlined, vec3(0.92, 0.94, 0.97), clamp(panelTone, 0.0, 0.50));
        }
    }

    vec3 finalRgb = clamp(outlined + vec3(dither), 0.0, 1.0);
    vec4 body = vec4(finalRgb * shapeAlpha, shapeAlpha);
    fragColor = (body + shadow * (1.0 - shapeAlpha)) * u_opacity;
}
