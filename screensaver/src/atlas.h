// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <span>

namespace atlas {
// Five bits per row, encoded as base-32 digits. Both modes use 0..9 and FPS.
using Glyph = char[8];
constexpr Glyph common[] = {
    "ehjlphe", "4c4444e", "eh1248v", "u11e11u", "26aiv22", "vggu11u",
    "egguhhe", "v124888", "ehhehhe", "ehhf11e", "vgguggg", "uhhuggg", "fgge11u",
};
constexpr int width = 32 * 8, height = 40 * 8;

// Bake a crisp mask and a wider Gaussian halo once, not per display pixel.
inline void generate(std::uint8_t* pixels, std::span<const Glyph> extra) {
    std::fill_n(pixels, width*height*2, 0);
    constexpr int first = std::size(common);
    for (int id = 0; id < first + int(extra.size()); ++id) {
        const char* glyph = id < first ? common[id] : extra[id-first];
        for (int y = 0; y < 40; ++y) {
            for (int x = 0; x < 32; ++x) {
                float core = 0, halo = 0;
                for (int row = 0; row < 7; ++row) {
                    char c = glyph[row];
                    int bits = c <= '9' ? c - '0' : c - 'a' + 10;
                    for (int col = 0; col < 5; ++col) {
                        if (!(bits & (16 >> col))) continue;
                        float dx = std::abs(x + .5f - (8 + 4 * col));
                        float dy = std::abs(y + .5f - (8 + 4 * row));
                        core = std::max(core, std::clamp(2.35f - std::max(dx, dy), 0.f, 1.f));
                        halo += std::exp(-(dx * dx + dy * dy) / 30.f);
                    }
                }
                int offset = 2 * ((id / 8 * 40 + y) * width + id % 8 * 32 + x);
                pixels[offset] = std::uint8_t(core * 255);
                pixels[offset + 1] = std::uint8_t(std::min(255.f, halo * 55));
            }
        }
    }
}
} // namespace atlas
