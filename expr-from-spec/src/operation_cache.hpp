#pragma once

#include <cassert>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace Expr {

struct OperationCacheCounts {
    std::size_t hits = 0;
    std::size_t misses = 0;
};

namespace detail {

// Match the native helper ABI: -1 is a miss; 0 and 1 are cached booleans.
enum class CachedBoolean : std::int8_t { Missing = -1, False = 0, True = 1 };

class OperationCache {
public:
    void reset(std::size_t size)
    {
        entries.clear();
        probeCounts = {};
        entries.resize(size, CachedBoolean::Missing);
    }

    CachedBoolean probe(std::size_t slot) noexcept
    {
        assert(slot < entries.size());
        const auto value = entries[slot];
        if (value == CachedBoolean::Missing) {
            ++probeCounts.misses;
        } else {
            ++probeCounts.hits;
        }
        return value;
    }

    void store(std::size_t slot, bool value) noexcept
    {
        assert(slot < entries.size());
        entries[slot] = value ? CachedBoolean::True : CachedBoolean::False;
    }

    OperationCacheCounts counts() const noexcept { return probeCounts; }

private:
    // One byte per operation avoids bit extraction on the warm path.
    std::vector<CachedBoolean> entries;
    OperationCacheCounts probeCounts;
};

} // namespace detail
} // namespace Expr
