in vec2 v_uv;
out vec4 fragColor;

uniform sampler2D u_srcTex;
uniform vec2 u_halfpixel;
uniform float u_offset;
uniform float u_satComp;

vec2 clampUv(vec2 uv) {
    vec2 lo = u_halfpixel;
    return clamp(uv, lo, vec2(1.0) - lo);
}

void main() {
    vec2 uv = v_uv;
    if (u_offset <= 0.001) {
        fragColor = vec4(texture(u_srcTex, clampUv(uv)).rgb, 1.0);
        return;
    }

    vec2 hp = u_halfpixel * u_offset;

    vec4 sum = texture(u_srcTex, clampUv(uv)) * 4.0;
    sum += texture(u_srcTex, clampUv(uv + vec2(-hp.x * 2.0, 0.0)));
    sum += texture(u_srcTex, clampUv(uv + vec2(-hp.x, hp.y))) * 2.0;
    sum += texture(u_srcTex, clampUv(uv + vec2(0.0, hp.y * 2.0)));
    sum += texture(u_srcTex, clampUv(uv + vec2(hp.x, hp.y))) * 2.0;
    sum += texture(u_srcTex, clampUv(uv + vec2(hp.x * 2.0, 0.0)));
    sum += texture(u_srcTex, clampUv(uv + vec2(hp.x, -hp.y))) * 2.0;
    sum += texture(u_srcTex, clampUv(uv + vec2(0.0, -hp.y * 2.0)));
    sum += texture(u_srcTex, clampUv(uv + vec2(-hp.x, -hp.y))) * 2.0;
    sum *= (1.0 / 16.0);

    if (u_satComp > 1.001) {
        float luma = dot(sum.rgb, vec3(0.2126, 0.7152, 0.0722));
        float lumaWeight = smoothstep(0.04, 0.25, luma);
        float effectiveBoost = mix(1.0, u_satComp, lumaWeight);
        sum.rgb = clamp(mix(vec3(luma), sum.rgb, effectiveBoost), 0.0, 1.0);
    }

    fragColor = vec4(sum.rgb, 1.0);
}

