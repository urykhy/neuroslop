// SPDX-License-Identifier: GPL-3.0-or-later
#include <SDL3/SDL.h>
#include "idle.h"
#include "locker.h"
#include "atlas.h"
#include "matrix/matrix.h"
#include "gpu.h"
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <thread>

namespace {
using gpu::check;
constexpr Uint32 bloomCode[] =
#include "bloom.frag.h"
;

struct Style {
    MatrixSettings matrix;
    float speed = 1, brightness = 1, bloom = 0;
};

struct Options {
    Style style;
    IdleSettings idle;
    unsigned fpsLimit = 0;
    bool daemon = false;
    bool lock = false;
    bool preview = false;
    bool showFps = false;
    unsigned frameLimit = 0;
};

Options parse(int argc, char** argv) {
    Options options;
    bool idleOptions = false;
    bool explicitInhibitors = false;
    for (int i = 1; i < argc; ++i) {
        std::string_view arg = argv[i];
        auto value = [&]() -> std::string_view {
            if (++i >= argc) throw std::invalid_argument(std::string(arg) + " requires a value");
            return argv[i];
        };
        auto number = [&]<class T>(T low, T high) {
            auto text = value();
            T n{};
            auto end = text.data() + text.size();
            auto result = std::from_chars(text.data(), end, n);
            if (result.ec != std::errc{} || result.ptr != end || !std::isfinite(n) || n < low || n > high)
                throw std::invalid_argument(std::string(arg) + ": invalid value; see --help");
            return n;
        };
        if (arg == "--windowed") options.preview = true;
        else if (arg == "--fullscreen") options.preview = false;
        else if (arg == "--show-fps") options.showFps = true;
        else if (arg == "--mode") {
            if (value() != "matrix") throw std::invalid_argument("Expected --mode matrix");
        } else if (arg == "--fps") options.fpsLimit = number(1u, 240u);
        else if (arg == "--speed") options.style.speed = number(.1f, 4.f);
        else if (arg == "--density") options.style.matrix.density = number(.1f, 3.f);
        else if (arg == "--glyph-size") options.style.matrix.size = number(10.f, 80.f);
        else if (arg == "--brightness") options.style.brightness = number(.1f, 2.f);
        else if (arg == "--bloom") {
            bool hasValue = i + 1 < argc && !std::string_view(argv[i + 1]).starts_with("--");
            options.style.bloom = hasValue ? number(0.f, 2.f) : 1.f;
        }
        else if (arg == "--frames") options.frameLimit = number(1u, ~0u);
        else if (arg == "--daemon") options.daemon = true;
        else if (arg == "--xtrlock") options.lock = true;
        else if (arg == "--lock-after") options.idle.lockAfter = number(1u, 86400u);
        else if (arg == "--idle") {
            idleOptions = true;
            options.idle.seconds = number(1u, 86400u);
        } else if (arg == "--inhibit") {
            idleOptions = true;
            explicitInhibitors = true;
            auto mode = value();
            bool both = mode == "fullscreen,media" || mode == "media,fullscreen";
            options.idle.fullscreen = both || mode == "fullscreen";
            options.idle.media = both || mode == "media";
            if (!options.idle.fullscreen && !options.idle.media && mode != "none")
                throw std::invalid_argument("Unknown --inhibit mode");
        } else if (arg == "--help") {
            std::puts("digital-rain [--fullscreen | --windowed] [--show-fps] [--frames N]\n"
                      "  --mode matrix (default)  --fps 1..240 (default: VSync)\n"
                      "  Matrix: --density 0.1..3 (1) --glyph-size 10..80 (28 px)\n"
                      "  --xtrlock [--lock-after SECONDS]  Lock at activation or at total daemon idle time\n"
                      "  --daemon [--idle 1..86400 (300 seconds)] [--inhibit fullscreen|media|fullscreen,media|none]\n"
                      "  --bloom [0..2]  Soft bloom (default off, bare flag = 1)\n"
                      "  --speed 0.1..4 (1)  --brightness 0.1..2 (1)\n"
                      "Preview: arrows speed/density, +/- size, [/] brightness, R reset, B glow, G bloom, F FPS, Space pause, Esc quit.");
            std::exit(0);
        } else throw std::invalid_argument("Invalid argument; see --help");
    }
    if (idleOptions && !options.daemon) throw std::invalid_argument("--idle and --inhibit require --daemon");
    if (options.daemon && (options.preview || options.frameLimit))
        throw std::invalid_argument("--daemon cannot use --windowed or --frames");
    if (options.lock && (options.preview || options.frameLimit))
        throw std::invalid_argument("--xtrlock cannot use --windowed or --frames");
    if (options.idle.lockAfter && (!options.daemon || !options.lock || options.idle.lockAfter < options.idle.seconds))
        throw std::invalid_argument("--lock-after requires --daemon --xtrlock and must be at least --idle");
    const char* session = std::getenv("XDG_SESSION_TYPE");
    if (options.lock && (std::getenv("WAYLAND_DISPLAY") || (session && std::string_view(session) == "wayland")))
        throw std::invalid_argument("--xtrlock requires native Xorg, not Wayland/Xwayland");
    if (options.lock && !explicitInhibitors) options.idle.fullscreen = false;
    return options;
}

struct Renderer {
    SDL_Window* window = nullptr;
    SDL_GPUDevice* device = nullptr;
    SDL_GPUGraphicsPipeline* bloomPipeline = nullptr;
    SDL_GPUTexture* image = nullptr;
    SDL_GPUTexture* small = nullptr;
    SDL_GPUTexture* temporary = nullptr;
    Uint32 width = 0, height = 0;
    SDL_GPUTextureSamplerBinding glyphs{};
    std::unique_ptr<Matrix> matrix;
    bool claimed = false;

    void releaseTargets() {
        if (image) SDL_ReleaseGPUTexture(device, image);
        if (small) SDL_ReleaseGPUTexture(device, small);
        if (temporary) SDL_ReleaseGPUTexture(device, temporary);
        image = small = temporary = nullptr;
    }

    ~Renderer() {
        matrix.reset();
        releaseTargets();
        if (bloomPipeline) SDL_ReleaseGPUGraphicsPipeline(device, bloomPipeline);
        if (glyphs.sampler) SDL_ReleaseGPUSampler(device, glyphs.sampler);
        if (glyphs.texture) SDL_ReleaseGPUTexture(device, glyphs.texture);
        if (claimed) SDL_ReleaseWindowFromGPUDevice(device, window);
        if (device) SDL_DestroyGPUDevice(device);
        if (window) SDL_DestroyWindow(window);
        SDL_Quit();
    }

    void uploadGlyphs() {
        glyphs.texture = gpu::texture(device, atlas::width, atlas::height, SDL_GPU_TEXTUREFORMAT_R8G8_UNORM,
                                      SDL_GPU_TEXTUREUSAGE_SAMPLER);
        SDL_GPUSamplerCreateInfo sampler{};
        sampler.min_filter = sampler.mag_filter = SDL_GPU_FILTER_LINEAR;
        sampler.address_mode_u = sampler.address_mode_v = SDL_GPU_SAMPLERADDRESSMODE_CLAMP_TO_EDGE;
        glyphs.sampler = SDL_CreateGPUSampler(device, &sampler);
        check(glyphs.sampler);

        gpu::upload(device, glyphs.texture, atlas::width, atlas::height, atlas::width * atlas::height * 2,
                    [](void* data) {
                        Matrix::generateGlyphs(static_cast<Uint8*>(data));
                    });
    }

    void open(const Options& options) {
        bool preview = options.preview;
        check(SDL_SetHintWithPriority(SDL_HINT_VIDEO_DRIVER, "x11", SDL_HINT_OVERRIDE));
        SDL_SetHint(SDL_HINT_VIDEO_ALLOW_SCREENSAVER, "1");
        SDL_SetHint(SDL_HINT_NO_SIGNAL_HANDLERS, "1");
        check(SDL_Init(SDL_INIT_VIDEO));
        SDL_Rect bounds{0, 0, 1280, 720};
        if (!preview) check(SDL_GetDisplayBounds(SDL_GetPrimaryDisplay(), &bounds));
        window = SDL_CreateWindow("Digital Rain", bounds.w, bounds.h,
                                  preview ? SDL_WINDOW_RESIZABLE : SDL_WINDOW_FULLSCREEN);
        check(window);
        if (!preview) check(SDL_HideCursor());
        device = SDL_CreateGPUDevice(SDL_GPU_SHADERFORMAT_SPIRV, false, "vulkan");
        check(device);
        // SDL GPU defaults to synchronized presentation at the display's refresh rate.
        claimed = SDL_ClaimWindowForGPUDevice(device, window);
        check(claimed);
        uploadGlyphs();
        auto format = SDL_GetGPUSwapchainTextureFormat(device, window);
        matrix = std::make_unique<Matrix>(device, format);
    }

    SDL_GPUTexture* makeTarget(Uint32 w, Uint32 h) {
        return gpu::texture(device, w, h, SDL_GetGPUSwapchainTextureFormat(device, window),
                            SDL_GPU_TEXTUREUSAGE_COLOR_TARGET | SDL_GPU_TEXTUREUSAGE_SAMPLER);
    }

    bool draw(const Style& style, float time, int fps) {
        auto* commands = SDL_AcquireGPUCommandBuffer(device);
        check(commands);
        SDL_GPUTexture* screen = nullptr;
        Uint32 w, h;
        check(SDL_WaitAndAcquireGPUSwapchainTexture(commands, window, &screen, &w, &h));
        if (screen) {
            float bloom = style.bloom;
            Uint32 sw = (w + 3) / 4, sh = (h + 3) / 4;
            if (bloom > 0 && (!image || width != w || height != h)) {
                if (!bloomPipeline)
                    bloomPipeline = gpu::fullscreen(device, SDL_GetGPUSwapchainTextureFormat(device, window), bloomCode, 2);
                releaseTargets();
                width = w;
                height = h;
                image = makeTarget(w, h);
                small = makeTarget(sw, sh);
                temporary = makeTarget(sw, sh);
            }
            gpu::Frame frame{commands, bloom > 0 ? image : screen, glyphs, w, h, style.brightness, fps};
            matrix->draw(frame, style.matrix, time);
            if (bloom > 0) {
                auto filter = [&](int stage, SDL_GPUTexture* input, SDL_GPUTexture* output) {
                    struct { float dx, dy, intensity; Sint32 stage; } params{
                        1.f / (stage == 3 ? w : sw), 1.f / (stage == 3 ? h : sh), bloom, stage};
                    SDL_GPUTextureSamplerBinding inputs[] = {
                        {input, glyphs.sampler}, {stage == 3 ? small : input, glyphs.sampler}};
                    SDL_PushGPUFragmentUniformData(commands, 0, &params, sizeof(params));
                    gpu::pass(commands, output, bloomPipeline, inputs);
                };
                filter(0, image, small);
                filter(1, small, temporary);
                filter(2, temporary, small);
                filter(3, image, screen);
            }
        }
        check(SDL_SubmitGPUCommandBuffer(commands));
        return screen != nullptr;
    }
};

struct Animation {
    Style style;
    bool paused = false;
    float dx = 0, dy = 0;

    bool handle(const SDL_Event& event, Options& options) {
        if (event.type == SDL_EVENT_QUIT || event.type == SDL_EVENT_WINDOW_CLOSE_REQUESTED) return false;
        if (options.lock) return true;
        if (!options.preview) {
            if (event.type == SDL_EVENT_MOUSE_MOTION) {
                dx += event.motion.xrel;
                dy += event.motion.yrel;
                if (dx * dx + dy * dy >= 64) return false;
            }
            return event.type != SDL_EVENT_KEY_DOWN && event.type != SDL_EVENT_MOUSE_BUTTON_DOWN
                && event.type != SDL_EVENT_MOUSE_WHEEL;
        }
        if (event.type != SDL_EVENT_KEY_DOWN) return true;
        switch (event.key.key) {
            case SDLK_ESCAPE: return false;
            case SDLK_LEFTBRACKET: style.brightness = std::max(.1f, style.brightness - .1f); break;
            case SDLK_RIGHTBRACKET: style.brightness = std::min(2.f, style.brightness + .1f); break;
            case SDLK_R:
                style = {};
                break;
            case SDLK_SPACE: if (!event.key.repeat) paused = !paused; break;
            case SDLK_G:
                if (!event.key.repeat) style.bloom = style.bloom > 0 ? 0 : (options.style.bloom > 0 ? options.style.bloom : 1);
                break;
            case SDLK_F: if (!event.key.repeat) options.showFps = !options.showFps; break;
            default:
                style.matrix.adjust(event.key, style.speed);
        }
        return true;
    }
};

// Recheck X11 inactivity rather than counting time since the first frame:
// inhibitors may have delayed activation, and input resets the X11 clock.
void lockIfDue(Options& options, Locker& locker, const IdleMonitor& monitor) {
    if (!options.lock && options.idle.lockAfter && monitor.idleSeconds() >= options.idle.lockAfter) {
        locker.start();
        options.lock = true;
    }
}

void render(Options& options, Locker& locker, const IdleMonitor& monitor) {
    Renderer renderer;
    renderer.open(options);
    // X11 may reposition the pointer as the window enters fullscreen.
    SDL_PumpEvents();
    SDL_FlushEvent(SDL_EVENT_MOUSE_MOTION);
    Animation animation{options.style};
    float time = 0;
    Uint64 last = SDL_GetTicksNS(), sample = last;
    Uint64 interval = options.fpsLimit ? 1000000000ULL/options.fpsLimit : 0;
    Uint64 nextFrame = last;
    unsigned frames = 0, sampleFrames = 0;
    int fps = 0;
    Uint64 nextPowerCheck = 0;
    while (!options.frameLimit || frames < options.frameLimit) {
        if (options.lock && !locker.active()) return;
        SDL_Event event;
        while (SDL_PollEvent(&event)) {
            if (!animation.handle(event, options)) return;
        }
        Uint64 now = SDL_GetTicksNS();
        if (monitor.displayOn && now >= nextPowerCheck) {
            lockIfDue(options, locker, monitor);
            if (!monitor.displayOn()) {
                if (!options.lock) return;
                SDL_Delay(250);
                last = SDL_GetTicksNS();
                continue;
            }
            nextPowerCheck = now + 500000000;
        }
        // Even a very low frame cap must not delay dismissal or lock checks.
        if (now < nextFrame) {
            Uint64 wait = nextFrame-now;
            if (wait > 35000000) SDL_WaitEventTimeout(nullptr, std::min<Uint64>(100, wait/1000000));
            else SDL_DelayNS(wait);
            continue;
        }
        double dt = animation.paused ? 0 : (now - last) * 1e-9 * animation.style.speed;
        time += dt;
        last = now;
        if (now - sample >= 500000000) {
            fps = std::min(9999, int(sampleFrames * 1e9 / (now - sample) + .5));
            sampleFrames = 0;
            sample = now;
        }
        if (renderer.draw(animation.style, time, options.showFps ? fps : -1)) {
            ++frames;
            ++sampleFrames;
            if (interval) nextFrame = std::max(nextFrame+interval, now);
        } else SDL_Delay(50);
    }
}

void run(Options options, const IdleMonitor& monitor = {}) {
    Locker locker;
    if (options.idle.lockAfter) {
        options.lock = false;
        lockIfDue(options, locker, monitor);
    } else if (options.lock) locker.start();
    if (!monitor.displayOn || monitor.displayOn()) {
        if (!options.lock || locker.active()) render(options, locker, monitor);
    }
    // Neither a powered-down display nor closing the unlocked window should
    // cancel a pending lock when X11 still reports uninterrupted inactivity.
    if (options.idle.lockAfter && !options.lock) {
        while (!options.lock && monitor.idleSeconds() >= options.idle.seconds) {
            lockIfDue(options, locker, monitor);
            if (!options.lock) std::this_thread::sleep_for(std::chrono::milliseconds(250));
        }
    }
    if (options.lock && monitor.displayOn && !monitor.displayOn()) {
        while (locker.active() && !monitor.displayOn())
            std::this_thread::sleep_for(std::chrono::milliseconds(250));
        if (locker.active()) render(options, locker, monitor);
    }
    // A window close may stop rendering before authentication.
    locker.wait();
}
} // namespace

int main(int argc, char** argv) {
    try {
        auto options = parse(argc, argv);
        if (options.daemon) watchIdle(options.idle, [&](const IdleMonitor& monitor) { run(options, monitor); });
        else run(options);
    } catch (const std::exception& error) {
        std::fprintf(stderr, "digital-rain: %s\n", error.what());
        return 1;
    }
}
