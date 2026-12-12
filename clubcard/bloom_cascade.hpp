#pragma once

#include "clubcard.hpp" // Shared labeled input and byte-string types.

#include <cmath>

namespace demo {

// Original CRLite Bloom cascade (Oakland 2017, Section III-B/C), not the
// certificate pipeline, client coverage checks, or an interoperable format.
class BloomCascade {
    struct Level {
        std::pmr::vector<uint8_t> bits;
        unsigned hashes;
        uint64_t seed;

        Level(std::size_t count, double p, uint64_t salt, std::pmr::memory_resource* mem)
            : bits(mem), hashes(static_cast<unsigned>(std::max(1.0, std::round(-std::log2(p))))), seed(salt)
        {
            // Invert the standard Bloom FPR estimate at this integer k.
            const double bit_count = -static_cast<double>(count) * hashes /
                std::log1p(-std::pow(p, 1.0 / hashes));
            bits.resize(static_cast<std::size_t>(std::ceil(bit_count / 8.0)));
        }

        // Double hashing with a separate seed per level. Insertion and
        // lookup share this path, so sizing only affects cost, not correctness.
        template<class Visit>
        bool visit(std::string_view key, Visit fn) const
        {
            const auto h = XXH3_128bits_withSeed(key.data(), key.size(), seed);
            const uint64_t size = bits.size() * 8;
            for (unsigned j = 0; j < hashes; ++j) {
                const auto bit = (h.low64 + j * (h.high64 | 1)) % size;
                if (!fn(bit / 8, 1u << (bit % 8))) return false;
            }
            return true;
        }

        void insert(std::string_view key)
        {
            visit(key, [&](auto byte, auto mask) { bits[byte] |= mask; return true; });
        }

        bool contains(std::string_view key) const
        {
            return visit(key, [&](auto byte, auto mask) { return bits[byte] & mask; });
        }
    };

    std::pmr::vector<Level> levels_;
    Strings tail_;

public:
    // Blocks are intentionally ignored; the 2017 cascade uses one global
    // revoked set and one global nonrevoked set.
    BloomCascade(const Clubcard::Dataset& input, std::pmr::memory_resource* mem)
        : levels_(mem), tail_(mem)
    {
        std::vector<std::string_view> include, exclude;
        for (const auto& block : input)
            for (const auto& s : block) (s.member ? include : exclude).push_back(s.key);

        constexpr double p = 0.5;
        // Section III-C's first-level target is r * sqrt(p) / s. Cap it at
        // 1/2 for dense or all-member toy inputs; later levels use p = 1/2.
        const double first_p = exclude.empty() ? p
            : std::min(p, include.size() * std::sqrt(p) / exclude.size());

        while (!include.empty()) {
            // Normally construction stops when the *observed* FP set is
            // empty. Bound pathological depth by storing the residual exact
            // toggles; this fallback is not part of the unbounded analysis.
            if (levels_.size() == 64) {
                tail_.reserve(include.size());
                for (auto k : include) tail_.emplace_back(k);
                std::sort(tail_.begin(), tail_.end(), Less{});
                break;
            }
            auto& level = levels_.emplace_back(include.size(), levels_.empty() ? first_p : p,
                                               5000 + levels_.size(), mem);
            for (auto k : include) level.insert(k);
            std::erase_if(exclude, [&](auto k) { return !level.contains(k); });
            if (exclude.empty()) break;
            // Only keys surviving every preceding filter remain eligible.
            // The false positives become the next level's inserted class.
            include.swap(exclude);
        }
        levels_.shrink_to_fit();
    }

    // Like Clubcard, exact only for keys in the construction universe.
    bool contains_known(std::string_view key) const
    {
        bool member = false;
        for (const auto& level : levels_) {
            if (!level.contains(key)) return member;
            member = !member;
        }
        if (!tail_.empty() && std::binary_search(tail_.begin(), tail_.end(), key, Less{}))
            member = !member;
        return member;
    }

    std::size_t levels() const { return levels_.size(); }
    std::size_t tail_size() const { return tail_.size(); }
};

} // namespace demo
