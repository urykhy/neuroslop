// SPDX-License-Identifier: GPL-3.0-or-later
#include "matrix.h"
#include "../atlas.h"
#include <algorithm>

namespace {
constexpr Uint32 rainCode[] =
#include "rain.frag.h"
;
constexpr atlas::Glyph glyphs[] = {
    "44v44c4", "v124488", "88u9a84", "04v4400", "gkigggv", "v11248g", "4448aka",
    "1v2488v", "aav4448", "ggguggg", "v11v11v", "g44v444", "8v8a984", "0g0g00v",
    "448gv44", "hhh1248", "8u8a984", "1hh1248", "48v8248", "ea48v84", "44u444u",
    "vgg8421", "v484484", "211v248", "v044448", "444v444", "hhhvhhh",
    "44v548g", "v148842", "11v15a4", "88v88g0", "4v4248g", "g8v248g", "aav22c0",
    "11v4aah", "g8v112c", "h19a4a0", "f00111v", "044aahh", "v44v444", "8kivaa4",
    "v14141v", "8gv248g", "a0v4aah", "v2a448g", "4v4e4v4", "111551v", "ggh248g",
    "aav4148", "111v111", "v11vggv"
};
static_assert(std::size(glyphs) + std::size(atlas::common) == 64);
} // namespace

void MatrixSettings::adjust(const SDL_KeyboardEvent& key, float& speed) {
    switch (key.key) {
        case SDLK_UP: speed = std::min(4.f, speed + .1f); break;
        case SDLK_DOWN: speed = std::max(.1f, speed - .1f); break;
        case SDLK_RIGHT: density = std::min(3.f, density + .1f); break;
        case SDLK_LEFT: density = std::max(.1f, density - .1f); break;
        case SDLK_EQUALS: case SDLK_PLUS: size = std::min(80.f, size + 2); break;
        case SDLK_MINUS: size = std::max(10.f, size - 2); break;
        case SDLK_B: if (!key.repeat) glow = 1 - glow; break;
    }
}

Matrix::Matrix(SDL_GPUDevice* device, SDL_GPUTextureFormat format)
    : device(device), pipeline(gpu::fullscreen(device, format, rainCode, 1)) {}

Matrix::~Matrix() {
    SDL_ReleaseGPUGraphicsPipeline(device, pipeline);
}

void Matrix::generateGlyphs(Uint8* pixels) {
    atlas::generate(pixels, glyphs);
}

void Matrix::draw(const gpu::Frame& frame, const MatrixSettings& settings, float time) {
    // Matches Scene's std140 layout in shaders/matrix/rain.frag.
    struct alignas(16) Scene {
        float time, size, density, glow;
        Sint32 fps;
        float brightness;
    } scene{time, settings.size, settings.density, settings.glow, frame.fps, frame.brightness};
    SDL_PushGPUFragmentUniformData(frame.commands, 0, &scene, sizeof(scene));
    gpu::pass(frame.commands, frame.output, pipeline, {&frame.glyphs, 1});
}
