// SPDX-License-Identifier: GPL-3.0-or-later
#include "gpu.h"

namespace gpu {
constexpr Uint32 vertexCode[] =
#include "fullscreen.vert.h"
;

SDL_GPUGraphicsPipeline* fullscreen(SDL_GPUDevice* device, SDL_GPUTextureFormat format,
                                    std::span<const Uint32> fragment, Uint32 samplers) {
    SDL_GPUColorTargetDescription target{};
    target.format = format;
    SDL_GPUGraphicsPipelineCreateInfo info{};
    info.vertex_shader = shader(device, vertexCode, SDL_GPU_SHADERSTAGE_VERTEX, 0, 0);
    info.fragment_shader = shader(device, fragment, SDL_GPU_SHADERSTAGE_FRAGMENT, samplers, 1);
    info.primitive_type = SDL_GPU_PRIMITIVETYPE_TRIANGLELIST;
    info.target_info.color_target_descriptions = &target;
    info.target_info.num_color_targets = 1;
    auto* result = SDL_CreateGPUGraphicsPipeline(device, &info);
    SDL_ReleaseGPUShader(device, info.fragment_shader);
    SDL_ReleaseGPUShader(device, info.vertex_shader);
    check(result);
    return result;
}

void pass(SDL_GPUCommandBuffer* commands, SDL_GPUTexture* output, SDL_GPUGraphicsPipeline* program,
          std::span<const SDL_GPUTextureSamplerBinding> inputs) {
    SDL_GPUColorTargetInfo target{};
    target.texture = output;
    target.load_op = SDL_GPU_LOADOP_DONT_CARE;
    target.store_op = SDL_GPU_STOREOP_STORE;
    auto* renderPass = SDL_BeginGPURenderPass(commands, &target, 1, nullptr);
    check(renderPass);
    SDL_BindGPUGraphicsPipeline(renderPass, program);
    SDL_BindGPUFragmentSamplers(renderPass, 0, inputs.data(), inputs.size());
    SDL_DrawGPUPrimitives(renderPass, 3, 1, 0, 0);
    SDL_EndGPURenderPass(renderPass);
}
} // namespace gpu
