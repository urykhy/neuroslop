#pragma once

#include <xxhash.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <memory_resource>
#include <string>
#include <string_view>
#include <vector>

namespace demo {

inline uint64_t hash(std::string_view key, uint64_t seed) noexcept
{
    return XXH3_64bits_withSeed(key.data(), key.size(), seed);
}

// Sorted, owned strings for an exact universe or an exact member set.
using Strings = std::pmr::vector<std::pmr::string>;
struct Less {
    using is_transparent = void;
    bool operator()(std::string_view a, std::string_view b) const { return a < b; }
};

struct Sample {
    std::string_view key;
    bool member;
    bool training;
};

// Section 3 of "Clubcards for the WebPKI", using block-diagonal stitching:
// pack each block's ribbon solutions into shared bit arrays without mixing
// equations across blocks. This is not Firefox's wire format or CT gate.
class Clubcard {
public:
    static constexpr std::size_t blocks = 8;
    using Dataset = std::array<std::vector<Sample>, blocks>;

    static std::size_t block_id(std::string_view key) { return hash(key, 1) % blocks; }

    // `dataset` supplies one label per distinct key in its block. Input views
    // are used only during construction; copied exceptions are owned here.
    Clubcard(const Dataset& dataset, std::pmr::memory_resource* mem)
        : first_(mem), second_(mem), exceptions_(mem)
    {
        for (std::size_t i = 0; i < blocks; ++i)
            build_block(i, dataset[i]);
        std::sort(exceptions_.begin(), exceptions_.end(), Less{});
        first_.words.shrink_to_fit();
        second_.words.shrink_to_fit();
        exceptions_.shrink_to_fit();
    }

    // Precondition for exactness: key is in the input universe, and was filed
    // under block_id(key). A caller with raw strings needs a separate gate.
    bool contains_known(std::string_view key) const
    {
        const auto i = block_id(key);
        const auto& block = meta_[i];
        bool encoded = (block.first_slots || block.second_slots) && first_pass(block, key, i);
        if (encoded && block.second_slots) {
            const auto [start, mask] = row(key, i, 1, block.second_slots);
            encoded = !second_.dot(block.second_offset + start, mask);
            if (encoded && !exceptions_.empty())
                encoded = !std::binary_search(exceptions_.begin(), exceptions_.end(), key, Less{});
        }
        return encoded != block.inverted;
    }

    unsigned rank(std::size_t i) const { return meta_[i].rank; }
    std::size_t exception_count() const { return exceptions_.size(); }

private:
    struct Bits {
        std::pmr::vector<uint64_t> words;
        std::size_t size = 0;
        explicit Bits(std::pmr::memory_resource* mem) : words(mem) {}

        std::size_t append(std::size_t count)
        {
            const auto offset = size;
            size += count;
            words.resize((size + 63) / 64);
            return offset;
        }

        void set(std::size_t i) { words[i / 64] |= uint64_t{1} << (i % 64); }

        // The 64 coefficients can straddle two packed words. Bits beyond
        // the equation's own ribbon, if fetched, are masked off.
        bool dot(std::size_t i, uint64_t mask) const
        {
            const auto word = i / 64;
            const auto shift = i % 64;
            auto window = words[word] >> shift;
            if (shift && word + 1 < words.size())
                window |= words[word + 1] << (64 - shift);
            return std::popcount(window & mask) % 2 != 0;
        }
    };

    struct Equation {
        uint64_t mask = 0;
        bool rhs = false;
    };

    struct System {
        std::vector<Equation> rows;
        explicit System(std::size_t slots) : rows(slots) {}

        // Align the first nonzero coefficient with its pivot. Each XOR
        // cancels that coefficient, so the pivot position moves right.
        // A reduced equation 0 = 1 is inconsistent and leaves the system intact.
        bool insert(std::size_t start, uint64_t mask, bool rhs)
        {
            while (mask) {
                const auto shift = std::countr_zero(mask);
                start += shift;
                mask >>= shift;
                auto& pivot = rows[start];
                if (!pivot.mask) {
                    pivot = {mask, rhs};
                    return true;
                }
                mask ^= pivot.mask;
                rhs ^= pivot.rhs;
            }
            return !rhs;
        }

        void solve(Bits& out, std::size_t offset, uint64_t seed) const
        {
            for (std::size_t j = rows.size(); j-- > 0;) {
                const auto [mask, rhs] = rows[j];
                // Random free variables prevent the homogeneous level from
                // degenerating into the all-zero solution.
                const bool value = mask
                    ? rhs != out.dot(offset + j, mask & ~uint64_t{1})
                    : (XXH3_64bits_withSeed(&j, sizeof(j), seed) & 1) != 0;
                if (value) out.set(offset + j);
            }
        }
    };

    struct Block {
        std::size_t first_offset = 0, first_slots = 0;
        std::size_t second_offset = 0, second_slots = 0;
        unsigned rank = 0;
        bool inverted = false;
    };

    struct Row { std::size_t start; uint64_t mask; };

    // Slack for elimination (12.5%) and room for the last 64-bit window.
    static std::size_t slots_for(std::size_t n) { return n + (n + 7) / 8 + 63; }

    static Row row(std::string_view key, std::size_t block, unsigned level, std::size_t slots)
    {
        const auto h = XXH3_128bits_withSeed(key.data(), key.size(), 100 + 2 * block + level);
        return {static_cast<std::size_t>(h.low64 % (slots - 63)), h.high64 | 1};
    }

    bool first_pass(const Block& block, std::string_view key, std::size_t i) const
    {
        if (!block.rank) return true;
        const auto [start, mask] = row(key, i, 0, block.first_slots);
        for (unsigned plane = 0; plane < block.rank; ++plane)
            if (first_.dot(block.first_offset + plane * block.first_slots + start, mask))
                return false;
        return true;
    }

    void build_block(std::size_t i, const std::vector<Sample>& input)
    {
        auto& block = meta_[i];
        const auto members = static_cast<std::size_t>(std::count_if(
            input.begin(), input.end(), [](const Sample& s) { return s.member; }));
        block.inverted = members > input.size() - members;
        const auto encoded = [&](const Sample& s) { return s.member != block.inverted; };
        const auto count = block.inverted ? input.size() - members : members;
        // Empty and full blocks need no ribbon data (full blocks are inverted).
        if (!count) return;

        // Fit k to a deterministic sample using the paper's rank heuristic.
        // Add one pseudo-observation per class and cap the number of planes.
        std::size_t train_yes = 1, train_no = 1;
        for (const auto& s : input) {
            if (s.training) ++(encoded(s) ? train_yes : train_no);
        }
        if (train_no >= train_yes)
            block.rank = std::min(12, std::bit_width(train_no / train_yes) - 1);

        if (block.rank) {
            block.first_slots = slots_for(count);
            System system(block.first_slots);
            for (const auto& s : input) {
                if (!encoded(s)) continue;
                const auto [start, mask] = row(s.key, i, 0, block.first_slots);
                system.insert(start, mask, false); // Homogeneous: cannot fail.
            }
            block.first_offset = first_.append(block.rank * block.first_slots);
            for (unsigned p = 0; p < block.rank; ++p)
                system.solve(first_, block.first_offset + p * block.first_slots, 1000 + 16 * i + p);
        }

        // Level 2 only constrains keys in U that could pass level 1. Insert
        // encoded keys (rhs=0) first, so only nonencoded keys can conflict.
        std::vector<std::string_view> candidates;
        for (const auto& s : input)
            if (!encoded(s) && first_pass(block, s.key, i)) candidates.push_back(s.key);
        // With no second-level negatives, the first level already suffices.
        if (candidates.empty()) return;
        block.second_slots = slots_for(count + candidates.size());
        block.second_offset = second_.append(block.second_slots);
        System system(block.second_slots);
        for (const auto& s : input) {
            if (!encoded(s)) continue;
            const auto [start, mask] = row(s.key, i, 1, block.second_slots);
            system.insert(start, mask, false);
        }
        for (auto key : candidates) {
            const auto [start, mask] = row(key, i, 1, block.second_slots);
            if (!system.insert(start, mask, true)) exceptions_.emplace_back(key);
        }
        system.solve(second_, block.second_offset, 2000 + i);
    }

    std::array<Block, blocks> meta_{};
    Bits first_, second_;
    Strings exceptions_;
};

} // namespace demo
