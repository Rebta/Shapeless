#version 440

// Smart Widget System - pass-through vertex stage for glass_mitosis.frag.
// The uniform block is declared identically to the fragment stage so Qt RHI
// shares one std140 buffer layout between both stages.

layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;

layout(location = 0) out vec2 qt_TexCoord0;

layout(std140, binding = 0) uniform buf {
  mat4 qt_Matrix;
  float qt_Opacity;
  float u_mode;
  float u_cornerRadius;
  float u_mitosisK;
  vec2 u_resolution;
  vec2 u_refraction;
  vec4 u_rect1;
  vec4 u_rect2;
  vec4 u_rect3;
  vec4 u_tintColor;
  float u_bgBlur;
  float u_edgeBlur;
  float u_saturation;
  float u_contrast;
  float u_gain;
  float u_lightPower;
  vec2 u_blurTexel;
  float u_blurSigma;
  float u_shadowPad;
};

void main() {
  qt_TexCoord0 = qt_MultiTexCoord0;
  gl_Position = qt_Matrix * qt_Vertex;
}
