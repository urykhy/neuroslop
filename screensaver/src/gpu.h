// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <SDL3/SDL.h>
#include <span>
#include <stdexcept>

namespace gpu {
struct Frame {
    SDL_GPUCommandBuffer* commands;
    SDL_GPUTexture* output;
    SDL_GPUTextureSamplerBinding glyphs;
    Uint32 width, height;
    float brightness;
    int fps;
};

SDL_GPUGraphicsPipeline* fullscreen(SDL_GPUDevice* device, SDL_GPUTextureFormat format,
                                    std::span<const Uint32> fragment, Uint32 samplers);
void pass(SDL_GPUCommandBuffer* commands, SDL_GPUTexture* output, SDL_GPUGraphicsPipeline* program,
          std::span<const SDL_GPUTextureSamplerBinding> inputs);

inline void check(bool success) {
    if (!success) throw std::runtime_error(SDL_GetError());
}

inline SDL_GPUTexture* texture(SDL_GPUDevice* device, Uint32 width, Uint32 height,
                               SDL_GPUTextureFormat format, SDL_GPUTextureUsageFlags usage) {
    SDL_GPUTextureCreateInfo info{};
    info.format = format;
    info.usage = usage;
    info.width = width;
    info.height = height;
    info.layer_count_or_depth = 1;
    info.num_levels = 1;
    auto* result = SDL_CreateGPUTexture(device, &info);
    check(result);
    return result;
}

template<class Fill>
void upload(SDL_GPUDevice* device, SDL_GPUTexture* texture, Uint32 width, Uint32 height, Uint32 bytes, Fill fill) {
    SDL_GPUTransferBufferCreateInfo info{};
    info.usage = SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD;
    info.size = bytes;
    SDL_GPUTextureTransferInfo source{};
    source.transfer_buffer = SDL_CreateGPUTransferBuffer(device, &info);
    check(source.transfer_buffer);
    auto* data = SDL_MapGPUTransferBuffer(device, source.transfer_buffer, false);
    check(data);
    fill(data);
    SDL_UnmapGPUTransferBuffer(device, source.transfer_buffer);
    SDL_GPUTextureRegion region{};
    region.texture = texture;
    region.w = width;
    region.h = height;
    region.d = 1;
    auto* commands = SDL_AcquireGPUCommandBuffer(device);
    check(commands);
    auto* copy = SDL_BeginGPUCopyPass(commands);
    check(copy);
    SDL_UploadToGPUTexture(copy, &source, &region, false);
    SDL_EndGPUCopyPass(copy);
    SDL_ReleaseGPUTransferBuffer(device, source.transfer_buffer);
    check(SDL_SubmitGPUCommandBuffer(commands));
}

inline SDL_GPUShader* shader(SDL_GPUDevice* device, std::span<const Uint32> code, SDL_GPUShaderStage stage,
                             Uint32 samplers, Uint32 uniforms) {
    SDL_GPUShaderCreateInfo info{};
    info.code = reinterpret_cast<const Uint8*>(code.data());
    info.code_size = code.size_bytes();
    info.entrypoint = "main";
    info.format = SDL_GPU_SHADERFORMAT_SPIRV;
    info.stage = stage;
    info.num_uniform_buffers = uniforms;
    info.num_samplers = samplers;
    auto* result = SDL_CreateGPUShader(device, &info);
    check(result);
    return result;
}
} // namespace gpu
