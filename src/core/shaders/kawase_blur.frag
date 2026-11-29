#version 440

// Shapeless - Dual-Kawase 9-tap blur kernel (exact port of 4v3ngR/kwin-effects-glass
// downsample.glsl & upsample.glsl) with GPU sub-rect UV panning (u_uvRect) so dragging
// windows pans across a cached monitor texture at 144 Hz with ZERO texture uploads.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 u_halfpixel;   // 0.5 / sourceTextureSize
    float u_offset;     // Kawase tap spread multiplier (0.0 = crisp identity crop)
    float u_satComp;    // > 1.001 boosts blurred chroma slightly on upsample pass
    vec4 u_uvRect;      // (u0, v0, uWidth, vHeight) sub-region inside srcTex
};

layout(binding = 1) uniform sampler2D srcTex;

vec2 clampUv(vec2 uv) {
    vec2 lo = u_halfpixel;
    return clamp(uv, lo, vec2(1.0) - lo);
}

void main() {
    vec2 uv = u_uvRect.xy + qt_TexCoord0 * u_uvRect.zw;

    if (u_offset <= 0.001) {
        vec3 sharp = texture(srcTex, clampUv(uv)).rgb;
        fragColor = vec4(sharp, 1.0) * qt_Opacity;
        return;
    }

    vec2 hp = u_halfpixel * u_offset;

    vec4 sum = texture(srcTex, clampUv(uv)) * 4.0;
    sum += texture(srcTex, clampUv(uv + vec2(-hp.x * 2.0, 0.0)));
    sum += texture(srcTex, clampUv(uv + vec2(-hp.x, hp.y))) * 2.0;
    sum += texture(srcTex, clampUv(uv + vec2(0.0, hp.y * 2.0)));
    sum += texture(srcTex, clampUv(uv + vec2(hp.x, hp.y))) * 2.0;
    sum += texture(srcTex, clampUv(uv + vec2(hp.x * 2.0, 0.0)));
    sum += texture(srcTex, clampUv(uv + vec2(hp.x, -hp.y))) * 2.0;
    sum += texture(srcTex, clampUv(uv + vec2(0.0, -hp.y * 2.0)));
    sum += texture(srcTex, clampUv(uv + vec2(-hp.x, -hp.y))) * 2.0;
    sum *= (1.0 / 16.0);

    if (u_satComp > 1.001) {
        float luma = dot(sum.rgb, vec3(0.2126, 0.7152, 0.0722));
        float lumaWeight = smoothstep(0.04, 0.25, luma);
        float effectiveBoost = mix(1.0, u_satComp, lumaWeight);
        sum.rgb = clamp(mix(vec3(luma), sum.rgb, effectiveBoost), 0.0, 1.0);
    }

    fragColor = vec4(sum.rgb, 1.0) * qt_Opacity;
}
