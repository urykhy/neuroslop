// SPDX-License-Identifier: GPL-3.0-or-later
#version 450

layout(set=2, binding=0) uniform sampler2D source;
layout(set=2, binding=1) uniform sampler2D halo;
layout(set=3, binding=0, std140) uniform Bloom {
    vec2 inverseSize;
    float strength;
    int stage;
};
layout(location=0) out vec4 color;

vec3 bright(vec2 uv) {
    return max(texture(source, uv).rgb - .22, vec3(0.)) * 1.28;
}

void main() {
    vec2 uv = gl_FragCoord.xy * inverseSize;
    if (stage == 0) {
        // Four bilinear samples cover the 4x4 source footprint.
        vec2 d = inverseSize * .25;
        color = vec4(.25 * (bright(uv + d) + bright(uv - d)
                         + bright(uv + vec2(d.x, -d.y)) + bright(uv + vec2(-d.x, d.y))), 1.);
    } else if (stage <= 2) {
        // Separable nine-tap Gaussian, pairing adjacent weights via bilinear filtering.
        vec2 axis = stage == 1 ? vec2(inverseSize.x, 0.) : vec2(0., inverseSize.y);
        vec3 blur = .227027 * texture(source, uv).rgb;
        blur += .316216 * (texture(source, uv + axis * 1.384615).rgb
                         + texture(source, uv - axis * 1.384615).rgb);
        blur += .070270 * (texture(source, uv + axis * 3.230769).rgb
                         + texture(source, uv - axis * 3.230769).rgb);
        color = vec4(blur, 1.);
    } else {
        vec3 base = texelFetch(source, ivec2(gl_FragCoord.xy), 0).rgb;
        color = vec4(base + (1. - base) * texture(halo, uv).rgb * strength, 1.);
    }
}
