// SPDX-License-Identifier: GPL-3.0-or-later

vec2 ink(uint index, vec2 p) {
    vec2 tile = vec2(index % 8u, index / 8u);
    return textureLod(atlas, (tile + clamp(p, .017, .983)) / 8., 0.).rg;
}

vec3 overlay(vec3 rgb, vec2 p, int rate) {
    if (rate < 0 || p.x >= 130. || p.y >= 37.) return rgb;
    int n = int(p.x / 16.);
    int digits[] = int[](rate/1000, rate/100%10, rate/10%10, rate%10, 0, 10, 11, 12);
    int first = rate >= 1000 ? 0 : rate >= 100 ? 1 : rate >= 10 ? 2 : 3;
    float text = n >= first && n < 8 && n != 4 ? ink(uint(digits[n]), vec2(fract(p.x/16.), (p.y-4.)/28.)).r : 0.;
    return vec3(text);
}
