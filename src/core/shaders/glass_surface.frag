#version 440

// Shapeless - Analytic Gaussian SDF Neumorphic & Tinted-Glass Surface Shader
// Renders zero-FBO, noise-free, silky Gaussian dual box-shadows (extruded & inset),
// matched seamless backgrounds, and crisp or borderless soft edges across all 4 styles:
//   0 = Glassy (crisp translucent glass -> soft borderless neumorphic glass as u_neuro increases)
//   1 = Matte Frost (frosted neutral surface + optional soft Gaussian neumorphic elevation)
//   2 = Obsidian Flat (OLED charcoal with crisp 1px hairline border & top sheen)
//   3 = Tactile Soft (true Soft UI neumorphism: matched parent surface, 0 hard borders,
//                     smooth Gaussian top-left light + bottom-right dark shadows & carved insets)

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 u_size;          // Padded ShaderEffect quad size in logical px (elemSize + 2*u_pad)
    float u_pad;          // Outer shadow bleed margin in logical px
    float u_radius;       // Corner radius in logical px
    vec4 u_fillColor;     // Base surface RGBA (matches parent container in tactile_soft)
    vec4 u_tintColor;     // Optional accent / status tint RGBA (alpha = mix amount)
    vec4 u_borderColor;   // Crisp border RGBA (automatically faded out in neumorphism)
    float u_borderWidth;  // Border width in px (0 when borderless)
    float u_styleMode;    // 0=Glassy, 1=Matte Frost, 2=Obsidian Flat, 3=Tactile Soft
    float u_neuro;        // 0.0..1.0 neumorphic softness & shadow depth
    float u_recessed;     // 0.0 = raised/extruded, 1.0 = recessed/inset/pressed (animatable)
    float u_hovered;      // 0.0..1.0 hover lift
    float u_active;       // 0.0..1.0 active / primary state
    float u_elevScale;    // 0.65 for subtle nested cards, 1.0 for buttons/pills
    float u_panelTone;    // -0.50..+0.50 darken/lighten neumorphised surface
    float u_shadowStrength; // 0.20..2.00 light & shadow strength multiplier
    float u_lightMode;    // 0.0 = dark theme, 1.0 = light mode / Light Glass
};

float sdRoundBox(vec2 p, vec2 center, vec2 halfSize, float r) {
    float rr = min(r, min(halfSize.x, halfSize.y));
    vec2 q = abs(p - center) - (halfSize - vec2(rr));
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - rr;
}

// Smooth logistic approximation of Gaussian CDF (max error < 0.01) for silky box-shadows
float gaussCdf(float x) {
    float cx = clamp(x, -12.0, 12.0);
    return 1.0 / (1.0 + exp(-1.702 * cx));
}

float ign(vec2 fc) {
    return fract(52.9829189 * fract(dot(fc, vec2(0.06711056, 0.00583715))));
}

void main() {
    vec2 res = max(u_size, vec2(2.0));
    vec2 p = qt_TexCoord0 * res;

    vec2 elemSize = max(res - vec2(u_pad * 2.0), vec2(2.0));
    vec2 halfSize = elemSize * 0.5;
    vec2 center = res * 0.5;
    float minDim = min(elemSize.x, elemSize.y);
    float r = clamp(u_radius, 0.0, minDim * 0.5);

    int mode = int(floor(u_styleMode + 0.5));
    float neuro = (mode == 2) ? 0.0 : clamp(u_neuro, 0.0, 1.0);
    float rec = clamp(u_recessed, 0.0, 1.0);
    float raised = 1.0 - rec;
    float elev = clamp(u_elevScale, 0.25, 1.25);
    float shadowStr = clamp(u_shadowStrength, 0.20, 2.00);
    float panelTone = clamp(u_panelTone, -0.50, 0.50);

    // Qt Quick ShaderEffect passes `property color` uniforms premultiplied by alpha.
    // Un-premultiply once here so translucent light cards/tints never double-darken!
    vec3 fillRgb = (u_fillColor.a > 0.001) ? clamp(u_fillColor.rgb / u_fillColor.a, 0.0, 1.0) : vec3(0.0);
    vec3 tintRgb = (u_tintColor.a > 0.001) ? clamp(u_tintColor.rgb / u_tintColor.a, 0.0, 1.0) : vec3(0.0);
    vec3 borderRgb = (u_borderColor.a > 0.001) ? clamp(u_borderColor.rgb / u_borderColor.a, 0.0, 1.0) : vec3(0.0);
    float fillLum = dot(fillRgb, vec3(0.299, 0.587, 0.114));
    float lightSurf = max(clamp(u_lightMode, 0.0, 1.0), (mode == 3 || mode == 2) ? smoothstep(0.42, 0.68, fillLum) : 0.0);

    float d = sdRoundBox(p, center, halfSize, r);
    // Clean anti-aliased element mask (never fuzzy/smudged)
    float inside = 1.0 - smoothstep(-0.65, 0.65, d);
    float outside = 1.0 - inside;

    // -----------------------------------------------------------------------
    // 1. True Analytic Gaussian Dual Outer Shadows (Raised / Extruded State)
    //    Global light source: fixed Top-Left (-1, -1)
    //    - Top-Left soft light bloom (-off, -off)
    //    - Bottom-Right soft dark drop shadow (+off, +off)
    // -----------------------------------------------------------------------
    vec4 halo = vec4(0.0);
    float outerDepth = neuro * raised * elev * (1.0 + 0.14 * u_hovered);
    if (outerDepth > 0.005 && u_pad > 1.5) {
        // Proportion shadow offset & Gaussian blur cleanly to control size & elevation
        // Negative spread (+off * 0.28) prevents top-left light and bottom-right dark
        // from cross-contaminating across opposite edges.
        float maxOff = min(minDim * 0.16, u_pad * 0.34) * mix(0.65, 1.0, (elev - 0.5) * 2.0);
        float off = max(1.5, maxOff * (0.48 + 0.52 * neuro));
        float sigma = clamp(off * 1.08, 1.9, max(2.2, u_pad * 0.36));
        float spread = off * 0.28;

        // Smooth fade strictly to 0 before reaching the ShaderEffect quad boundary
        float quadEdge = min(min(p.x, p.y), min(res.x - p.x, res.y - p.y));
        float padFade = smoothstep(0.0, max(2.0, u_pad * 0.38), quadEdge);

        float dDark = sdRoundBox(p - vec2(off, off), center, halfSize, r) + spread;
        float dLight = sdRoundBox(p + vec2(off, off), center, halfSize, r) + spread;

        float darkMask = gaussCdf(-dDark / sigma) * padFade;
        float lightMask = gaussCdf(-dLight / sigma) * padFade;

        // Adapt dual shadow contrast cleanly between dark slate and bright light ceramic/glass surfaces
        float darkBase = mix((mode == 3) ? 0.64 : 0.46, (mode == 3) ? 0.30 : 0.32, lightSurf);
        float lightBase = mix((mode == 3) ? 0.145 : 0.125, (mode == 3) ? 0.88 : 0.86, lightSurf);
        float darkStrength = darkBase * outerDepth * shadowStr;
        float lightStrength = lightBase * outerDepth * shadowStr;

        float darkA = clamp(darkMask * darkStrength, 0.0, mix(0.88, 0.52, lightSurf));
        float lightA = clamp(lightMask * lightStrength, 0.0, mix(0.46, 0.94, lightSurf));

        // Light tint slightly warmed/lifted from surface for natural ceramic/glass bounce
        vec3 lightTint = (mode == 3) ? mix(vec3(1.0), clamp(fillRgb * 2.2 + 0.25, 0.0, 1.0), 0.32 * (1.0 - lightSurf)) : vec3(1.0);
        vec3 shadowTint = mix(vec3(0.0), vec3(0.07, 0.10, 0.18), lightSurf);
        halo = vec4(lightTint * lightA, lightA) + vec4(shadowTint * darkA, darkA) * (1.0 - lightA);
    }

    if (inside <= 0.001 && halo.a <= 0.001) {
        fragColor = vec4(0.0);
        return;
    }

    // -----------------------------------------------------------------------
    // 2. Base Surface Body (Matched Surface in Tactile Soft, Translucent in Glassy)
    // -----------------------------------------------------------------------
    vec3 rgb = fillRgb;
    float alpha = clamp(u_fillColor.a, 0.0, 1.0);

    // Match panel darken/lighten tone (-50%..+50%) on neumorphised controls
    if ((neuro > 0.01 || mode == 3) && abs(panelTone) > 0.002) {
        if (mode == 3) {
            if (panelTone < 0.0) {
                rgb = mix(rgb, vec3(0.03, 0.04, 0.07), clamp(-panelTone, 0.0, 0.50));
            } else {
                rgb = mix(rgb, vec3(0.92, 0.94, 0.97), clamp(panelTone, 0.0, 0.50));
            }
        } else {
            if (panelTone < 0.0) {
                rgb = mix(rgb, vec3(0.04, 0.05, 0.09), clamp(-panelTone * 0.75, 0.0, 0.42));
                alpha = clamp(alpha + (-panelTone) * 0.18, 0.0, 0.92);
            } else {
                rgb = mix(rgb, vec3(0.95, 0.96, 0.99), clamp(panelTone * 0.65, 0.0, 0.40));
                alpha = clamp(alpha + panelTone * 0.12, 0.0, 0.92);
            }
        }
    }

    // Optional soft accent / status tint infusion
    if (u_tintColor.a > 0.005) {
        float tMix = clamp(u_tintColor.a, 0.0, 1.0);
        if (mode == 0 || mode == 1) {
            // Clean pastel luminous tint in Light Glass, rich jewel glass in Dark Glass
            float darkTintW = clamp(0.55 + tMix * 0.45, 0.0, 0.96);
            float lightTintW = clamp(tMix * 0.65, 0.0, 0.62);
            rgb = mix(rgb, tintRgb, mix(darkTintW, lightTintW, lightSurf));
            float alphaGain = mix(0.62, 0.28, lightSurf);
            alpha = clamp(alpha + tMix * alphaGain * (1.0 - alpha), 0.0, 0.88);
        } else {
            rgb = mix(rgb, tintRgb, tMix);
        }
    }

    // Normalized local position along the global top-left (-1,-1) -> bottom-right (+1,+1) light axis
    vec2 nPos = clamp((p - center) / max(halfSize, vec2(1.0)), vec2(-1.0), vec2(1.0));
    float lightAxis = clamp((-nPos.x - nPos.y) * 0.5, -1.0, 1.0); // +1 top-left, -1 bottom-right

    // -----------------------------------------------------------------------
    // 3. Sculpted Convex Dome (Raised) & True Gaussian Inset Shadows (Recessed/Pressed)
    // -----------------------------------------------------------------------
    if (neuro > 0.005) {
        float bodyLum = dot(rgb, vec3(0.299, 0.587, 0.114));
        float lightBody = max(lightSurf, (mode == 3 || mode == 2) ? smoothstep(0.42, 0.68, bodyLum) : 0.0);
        // Gentle directional dome lighting on raised soft surfaces
        float domeAmp = ((mode == 3) ? mix(0.042, 0.058, lightBody) : mix(0.055, 0.082, lightBody)) * mix(0.6, 1.35, clamp((shadowStr - 0.2) / 1.8, 0.0, 1.0));
        float dome = lightAxis * domeAmp * neuro * (raised - 0.45 * rec);
        rgb = clamp(rgb + vec3(dome), 0.0, 1.0);

        // True analytic CSS `inset` dual shadows for recessed wells (inputs, toggle tracks, pressed buttons)
        if (rec > 0.005) {
            float inOff = clamp(minDim * 0.16, 1.6, 5.2) * (0.55 + 0.45 * neuro);
            float inSigma = clamp(inOff * 1.10, 1.8, 6.4);

            float dInDark = sdRoundBox(p - vec2(inOff, inOff), center, halfSize, r);
            float dInLight = sdRoundBox(p + vec2(inOff, inOff), center, halfSize, r);

            float inDark = gaussCdf((dInDark + inOff * 0.35) / inSigma);
            float inLight = gaussCdf((dInLight + inOff * 0.35) / inSigma);

            float darkK = mix((mode == 3) ? 0.54 : 0.42, (mode == 3) ? 0.28 : 0.28, lightBody) * rec * neuro * shadowStr;
            float lightK = mix((mode == 3) ? 0.16 : 0.16, (mode == 3) ? 0.78 : 0.74, lightBody) * rec * neuro * shadowStr;

            // Subtle darkening of recessed floor + carved top-left shadow + bottom-right inner catchlight
            vec3 inShadowCol = mix(vec3(0.0), vec3(0.09, 0.13, 0.22), lightBody);
            rgb = mix(rgb, rgb * mix(0.86, 0.92, lightBody), clamp(0.32 * rec * neuro * shadowStr, 0.0, 0.55));
            rgb = mix(rgb, inShadowCol, clamp(inDark * darkK, 0.0, mix(0.78, 0.46, lightBody)));
            rgb = mix(rgb, vec3(1.0), clamp(inLight * lightK, 0.0, mix(0.42, 0.88, lightBody)));
            if (mode == 0 || mode == 1) {
                // Give carved glass inputs/pressed wells tangible inner depth over translucent backdrops
                alpha = clamp(alpha + clamp(inDark * darkK, 0.0, 0.78) * 0.56 + clamp(inLight * lightK, 0.0, 0.88) * 0.42, 0.0, 0.90);
            }
        } else {
            // Crisp directional specular lip on raised curved edge (gives tactile frosted pillowing)
            float edgeDist = max(-d, 0.0);
            float softLip = exp(-(edgeDist * edgeDist) / 2.6);
            float tlBias = smoothstep(-0.35, 0.85, lightAxis);
            float brBias = smoothstep(-0.35, 0.85, -lightAxis);
            rgb = mix(rgb, vec3(1.0), clamp(softLip * tlBias * mix((mode == 3) ? 0.08 : 0.15, (mode == 3) ? 0.52 : 0.72, lightBody) * neuro * shadowStr, 0.0, 0.85));
            rgb = mix(rgb, mix(vec3(0.0), vec3(0.10, 0.14, 0.22), lightBody), clamp(softLip * brBias * mix((mode == 3) ? 0.10 : 0.09, 0.20, lightBody) * neuro * shadowStr, 0.0, 0.34));
            if (mode == 0 && lightBody > 0.5) {
                // Lift translucent rim alpha slightly along the lit top-left bevel so the glass ridge catches light
                alpha = clamp(alpha + softLip * tlBias * 0.24 * neuro * shadowStr, 0.0, 0.94);
            }
        }
    } else if (mode == 2) {
        // Obsidian Flat: crisp top hairline catchlight
        float topDist = max(0.0, p.y - (center.y - halfSize.y));
        float topLine = (1.0 - smoothstep(0.0, 1.6, topDist)) * raised;
        rgb = mix(rgb, vec3(1.0), topLine * 0.08);
    } else {
        // Crisp Glassy / Matte Frost (when soft neumorphic edges are OFF):
        // Clean vertical glass specular sheen from top edge
        float vNorm = clamp((p.y - (center.y - halfSize.y)) / max(elemSize.y, 1.0), 0.0, 1.0);
        float sheen = (1.0 - smoothstep(0.0, 0.46, vNorm)) * ((mode == 1) ? 0.06 : 0.12) * raised;
        float recShade = (1.0 - smoothstep(0.0, 0.38, vNorm)) * 0.12 * rec;
        rgb = clamp(rgb + vec3(sheen) - vec3(recShade), 0.0, 1.0);
    }

    // -----------------------------------------------------------------------
    // 4. Optional Crisp Border (Strictly faded away in Neumorphism / Tactile Soft)
    // -----------------------------------------------------------------------
    if (u_borderWidth > 0.05 && u_borderColor.a > 0.005) {
        float bw = u_borderWidth;
        float borderBand = smoothstep(-(bw + 0.6), -bw + 0.3, d) * inside;
        float bAlpha = clamp(u_borderColor.a * borderBand, 0.0, 1.0);
        // Premultiplied blend of crisp border over body
        rgb = mix(rgb, borderRgb, bAlpha);
        alpha = max(alpha, bAlpha * 0.92);
    }

    // Sub-LSB anti-banding dither
    float dither = (ign(gl_FragCoord.xy) - 0.5) / 255.0;
    rgb = clamp(rgb + vec3(dither), 0.0, 1.0);

    vec4 body = vec4(rgb * alpha, alpha) * inside;
    fragColor = (body + halo * outside) * qt_Opacity;
}
