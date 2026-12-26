// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "../gpu.h"

struct MatrixSettings {
    float size = 28, density = 1, glow = 1;
    void adjust(const SDL_KeyboardEvent& key, float& speed);
};

class Matrix {
public:
    Matrix(SDL_GPUDevice* device, SDL_GPUTextureFormat format);
    Matrix(const Matrix&) = delete;
    ~Matrix();
    static void generateGlyphs(Uint8* pixels);
    void draw(const gpu::Frame& frame, const MatrixSettings& settings, float time);

private:
    SDL_GPUDevice* device;
    SDL_GPUGraphicsPipeline* pipeline;
};
