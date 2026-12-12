#pragma once

#include "clubcard.hpp" // Shared labeled input type.

#include <cmath>
#include <limits>
#include <span>
#include <stdexcept>

namespace demo {

// RecSplit (Esposito, Mueller, Vigna) with balanced binary splitting,
// 8-key leaves, and plain bucket offsets instead of Elias–Fano offsets.
// Splits and leaf bijections use searched seeds encoded with Golomb–Rice.
// The MPHF indexes all of U; a separate bit at each index holds its label.
class RecSplitBitmap {
    static constexpr uint32_t bucket_target = 64;
    static constexpr uint32_t leaf_limit = 8;
    static constexpr uint32_t seed_limit = 1u << 20;

    struct Key { uint64_t signature; bool member; };
    struct Bucket { uint32_t first_key, first_bit; };
    struct Shape { uint32_t fixed_bits = 0, nodes = 0; unsigned rice = 0; };

    class Codes {
        std::pmr::vector<uint64_t> words_;
    public:
        std::size_t bits = 0;
        explicit Codes(std::pmr::memory_resource* mem) : words_(mem) {}

        void append(std::size_t count)
        {
            if (count > std::numeric_limits<uint32_t>::max() - bits)
                throw std::length_error("RecSplit seed codes exceed 32-bit offsets");
            bits += count;
            words_.resize((bits + uint64_t{63}) / 64);
        }

        // Callers reserve the fixed-width portion up front. Each field is
        // written once, so OR into the initially zeroed words is sufficient.
        void write(std::size_t pos, unsigned width, uint32_t value)
        {
            if (!width) return;
            const auto word = pos / 64;
            const auto shift = pos % 64;
            words_[word] |= uint64_t{value} << shift;
            if (shift + width > 64) words_[word + 1] |= uint64_t{value} >> (64 - shift);
        }

        uint32_t read(std::size_t pos, unsigned width) const
        {
            if (!width) return 0;
            const auto word = pos / 64;
            const auto shift = pos % 64;
            uint64_t value = words_[word] >> shift;
            if (shift + width > 64) value |= words_[word + 1] << (64 - shift);
            return static_cast<uint32_t>(value & ((uint64_t{1} << width) - 1));
        }

        // Each unary quotient ends with a 1. Skipping n quotients only
        // requires finding the nth 1, without decoding the skipped seeds.
        std::size_t skip_unary(std::size_t pos, uint32_t n) const
        {
            if (!n) return pos;
            auto word = pos / 64;
            uint64_t window = words_[word] & (~uint64_t{0} << (pos % 64));
            while (true) {
                const auto ones = static_cast<uint32_t>(std::popcount(window));
                if (ones >= n) break;
                n -= ones;
                window = words_[++word];
            }
            while (--n) window &= window - 1;
            return word * 64 + std::countr_zero(window) + 1;
        }

        void compact() { words_.shrink_to_fit(); }
    };

    std::pmr::vector<Bucket> buckets_;
    std::pmr::vector<Shape> shapes_;
    Codes codes_;
    std::pmr::vector<uint64_t> labels_;
    uint64_t hash_seed_ = 7001;

    static uint64_t mix(uint64_t x)
    {
        x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
        x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
        return x ^ (x >> 31);
    }

    static uint32_t reduce(uint64_t hash, uint32_t n)
    {
        return static_cast<uint32_t>((uint64_t{static_cast<uint32_t>(hash)} * n) >> 32);
    }

    static uint32_t slot(uint64_t signature, uint64_t salt, uint32_t seed, uint32_t n)
    {
        return reduce(mix(signature + salt + seed), n);
    }

    static uint64_t next_salt(uint64_t salt) { return salt + 0x9e3779b97f4a7c15ULL; }

    XXH128_hash_t signature(std::string_view key) const
    {
        return XXH3_128bits_withSeed(key.data(), key.size(), hash_seed_);
    }

    static unsigned rice_width(uint32_t n)
    {
        // Model the number of failed seeds as geometric. The success
        // probability is n!/n^n for leaf bijections, or the binomial mass at
        // the desired left-part size for an internal node.
        const auto lg_factorial = [](uint32_t k) { return std::lgamma(k + 1.0); };
        double log_p = lg_factorial(n) - n * std::log(n);
        if (n > leaf_limit) {
            const auto left = n / 2, right = n - left;
            log_p += left * std::log(left) + right * std::log(right)
                   - lg_factorial(left) - lg_factorial(right);
        }
        const double log_q = std::log1p(-std::exp(log_p));
        const auto expected_bits = [log_q](unsigned k) {
            return k + 1.0 + 1.0 / std::expm1(-std::ldexp(log_q, static_cast<int>(k)));
        };
        unsigned k = 0;
        while (k < 31 && expected_bits(k + 1) < expected_bits(k)) ++k;
        return k;
    }

    template<class Accept>
    static uint32_t find_seed(const Accept& accept)
    {
        for (uint32_t seed = 0; seed < seed_limit; ++seed)
            if (accept(seed)) return seed;
        throw std::runtime_error("RecSplit seed search exhausted");
    }

    void set_label(uint32_t index, bool member)
    {
        if (member) labels_[index / 64] |= uint64_t{1} << (index % 64);
    }

    void encode(std::span<Key> keys, uint32_t base, uint64_t salt, std::size_t& fixed)
    {
        const auto n = static_cast<uint32_t>(keys.size());
        if (!n) return;
        if (n == 1) {
            set_label(base, keys.front().member);
            return;
        }

        const auto left = n / 2;
        const auto seed = find_seed([&](uint32_t trial) {
            if (n <= leaf_limit) {
                unsigned seen = 0;
                for (const auto& k : keys) {
                    const auto bit = 1u << slot(k.signature, salt, trial, n);
                    if (seen & bit) return false;
                    seen |= bit;
                }
                return true;
            }
            uint32_t count = 0;
            for (const auto& k : keys) count += slot(k.signature, salt, trial, n) < left;
            return count == left;
        });

        const auto k = shapes_[n].rice;
        codes_.write(fixed, k, seed & ((uint32_t{1} << k) - 1));
        fixed += k;
        codes_.append((seed >> k) + 1);
        codes_.write(codes_.bits - 1, 1, 1);
        if (n <= leaf_limit) {
            for (const auto& key : keys) set_label(base + slot(key.signature, salt, seed, n), key.member);
        } else {
            // Each branch owns a disjoint interval of exactly its own size.
            std::partition(keys.begin(), keys.end(), [&](const Key& key) {
                return slot(key.signature, salt, seed, n) < left;
            });
            encode(keys.first(left), base, next_salt(salt), fixed);
            encode(keys.subspan(left), base + left, next_salt(salt), fixed);
        }
    }

public:
    RecSplitBitmap(const Clubcard::Dataset& input, std::pmr::memory_resource* mem)
        : buckets_(mem), shapes_(mem), codes_(mem), labels_(mem)
    {
        std::size_t total = 0;
        for (const auto& block : input) total += block.size();
        if (total > std::numeric_limits<uint32_t>::max())
            throw std::length_error("RecSplit needs 32-bit key offsets");
        const auto count = static_cast<uint32_t>((total + uint64_t{bucket_target - 1}) / bucket_target);
        if (!count) return;

        std::vector<std::vector<Key>> scratch(count);
        bool collision = false;
        for (int attempt = 0; attempt < 4; ++attempt, ++hash_seed_) {
            for (auto& bucket : scratch) bucket.clear();
            for (const auto& block : input) {
                for (const auto& s : block) {
                    const auto h = signature(s.key);
                    scratch[reduce(h.high64, count)].push_back({h.low64, s.member});
                }
            }
            // Equal signatures inside a bucket could never be split. Retry
            // the global seed rather than leaving a search loop to find out.
            collision = false;
            for (auto& bucket : scratch) {
                std::sort(bucket.begin(), bucket.end(), [](const Key& a, const Key& b) {
                    return a.signature < b.signature;
                });
                if (std::adjacent_find(bucket.begin(), bucket.end(), [](const Key& a, const Key& b) {
                    return a.signature == b.signature;
                }) != bucket.end()) {
                    collision = true;
                    break;
                }
            }
            if (!collision) break;
        }
        if (collision) throw std::runtime_error("RecSplit input has duplicate keys or unresolved hash collisions");

        std::size_t largest = 0;
        for (const auto& bucket : scratch) largest = std::max(largest, bucket.size());
        shapes_.resize(largest + 1);
        for (uint32_t n = 2; n < shapes_.size(); ++n) {
            const auto k = rice_width(n);
            auto& shape = shapes_[n];
            shape = {k, 1, k};
            if (n > leaf_limit) {
                const auto& a = shapes_[n / 2];
                const auto& b = shapes_[n - n / 2];
                shape.fixed_bits += a.fixed_bits + b.fixed_bits;
                shape.nodes += a.nodes + b.nodes;
            }
        }

        labels_.resize((total + uint64_t{63}) / 64);
        buckets_.reserve(static_cast<std::size_t>(count) + 1);
        uint32_t base = 0;
        for (auto& bucket : scratch) {
            auto fixed = codes_.bits;
            buckets_.push_back({base, static_cast<uint32_t>(fixed)});
            // Like the paper, store all Rice remainders for a bucket first,
            // then its unary quotients. The tree shape itself is implicit.
            codes_.append(shapes_[bucket.size()].fixed_bits);
            encode(bucket, base, 0, fixed);
            base += static_cast<uint32_t>(bucket.size());
        }
        buckets_.push_back({base, static_cast<uint32_t>(codes_.bits)});
        codes_.compact();
    }

    // No original strings are stored. Unknown keys can map to an occupied
    // bitmap bit; exactness requires a known key or an external universe gate.
    bool contains_known(std::string_view key) const
    {
        if (buckets_.empty()) return false;
        const auto h = signature(key);
        const auto i = reduce(h.high64, static_cast<uint32_t>(buckets_.size() - 1));
        auto base = buckets_[i].first_key;
        auto n = buckets_[i + 1].first_key - base;
        if (!n) return false;
        std::size_t fixed = buckets_[i].first_bit;
        std::size_t unary = fixed + shapes_[n].fixed_bits;
        uint64_t salt = 0;
        while (n > 1) {
            const auto k = shapes_[n].rice;
            const auto next = codes_.skip_unary(unary, 1);
            const auto seed = (static_cast<uint32_t>(next - unary - 1) << k) | codes_.read(fixed, k);
            unary = next;
            fixed += k;
            const auto s = slot(h.low64, salt, seed, n);
            if (n <= leaf_limit) {
                base += s;
                break;
            }
            const auto left = n / 2;
            if (s < left) {
                n = left;
            } else {
                // Skip the entire left subtree in the two bit streams.
                fixed += shapes_[left].fixed_bits;
                unary = codes_.skip_unary(unary, shapes_[left].nodes);
                base += left;
                n -= left;
            }
            salt = next_salt(salt);
        }
        return (labels_[base / 64] >> (base % 64)) & 1;
    }
};

} // namespace demo
