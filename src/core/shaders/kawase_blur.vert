#version 440

// Shapeless - Dual-Kawase blur pass vertex stage with GPU UV-rect sub-window panning

layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;

layout(location = 0) out vec2 qt_TexCoord0;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 u_halfpixel;
    float u_offset;
    float u_satComp;
    vec4 u_uvRect;
};

void main() {
    qt_TexCoord0 = qt_MultiTexCoord0;
    gl_Position = qt_Matrix * qt_Vertex;
}
