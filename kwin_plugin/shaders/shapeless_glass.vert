layout(location = 0) in vec2 position;
layout(location = 1) in vec2 texcoord;

uniform mat4 modelViewProjectionMatrix;

out vec2 v_panelUv;

void main() {
    v_panelUv = texcoord;
    gl_Position = modelViewProjectionMatrix * vec4(position, 0.0, 1.0);
}

