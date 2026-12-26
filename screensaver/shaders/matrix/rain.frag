// SPDX-License-Identifier: GPL-3.0-or-later
#version 450
layout(set=2, binding=0) uniform sampler2D atlas;
layout(set=3, binding=0, std140) uniform Scene {
    float time, size, density, glow;
    int fps;
    float brightness;
};
layout(location=0) out vec4 color;

float random01(uint x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    return float((x ^ (x >> 16)) >> 8) / 16777216.0;
}

#include "../shared/fps.glsl"

vec3 layer(vec2 pixel, float height, uint seed, float speed) {
    vec2 grid = pixel / vec2(round(height * .714), height);
    uint column = uint(grid.x) + seed;
    float period = (32. + random01(column + 37u) * 38.) / density;
    float head = time * speed * (6. + 13. * random01(column)) + period * random01(column + 99u);
    float age = mod(head - floor(grid.y) + .55, period) - .55;
    float length = min(period - .55, 17. + 19. * random01(column + 202u));
    if (age > length) return vec3(0.);
    uint id = column * 7919u + uint(grid.y);
    uint tick = uint(time * (.25 + 2. * random01(id)) + random01(id + 7u));
    uint symbol = uint(random01(id + tick * 101u) * 64.);
    vec2 uv = fract(grid);
    if (symbol >= 13u && (id & 1u) != 0u) uv.x = 1. - uv.x;
    vec2 mask = ink(symbol, uv);
    float light = exp2(-4. * age / length) * (.65 + .52 * random01(id + 5u));
    float headLight = 1. - smoothstep(.15, 1.65, age);
    float fade = smoothstep(-.55, .08, age) * (1. - smoothstep(.78 * length, length, age));
    vec3 tint = mix(vec3(.02, 1., .25) * light, vec3(.85, 1.2, .88), headLight);
    return fade * tint * (mask.r + glow * mask.g * (.58 + .45 * headLight));
}

void main() {
    vec2 p = gl_FragCoord.xy;
    vec3 rgb = brightness * (.24 * layer(p, size * .68, 1431u, .65) + layer(p, size, 47u, 1.));
    color = vec4(overlay(rgb,p,fps), 1.);
}
