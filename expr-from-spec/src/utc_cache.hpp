#pragma once

#include "utc.hpp"

#include <map>
#include <string>
#include <unordered_map>

namespace Expr::detail {

struct ParsedUtc {
    UtcFields fields;
    std::optional<std::int64_t> epoch;

    std::int64_t epochSeconds() noexcept
    {
        if (!epoch) {
            epoch = utcEpochSeconds(fields);
        }
        return *epoch;
    }
};

struct UtcCacheSizes {
    std::size_t parsed;
    std::size_t formatted;
};

class UtcCache {
public:
    struct IgnoreProbe { void operator()(bool) const noexcept {} };

    template <class Probe = IgnoreProbe>
    ParsedUtc* parse(std::string_view text, Probe probe = {})
    {
        if (const auto found = parsed.find(text); found != parsed.end()) {
            probe(true);
            return &found->second;
        }
        probe(false);
        const auto fields = parseUtc(text);
        if (!fields) {
            return nullptr;
        }
        return &parsed.try_emplace(std::string(text), ParsedUtc{*fields, std::nullopt}).first->second;
    }

    template <class Format, class Probe = IgnoreProbe>
    const char* format(std::int64_t epoch, Format formatText, Probe probe = {})
    {
        if (const auto found = formatted.find(epoch); found != formatted.end()) {
            probe(true);
            return found->second.c_str();
        }
        probe(false);
        return formatted.try_emplace(epoch, formatText(epoch)).first->second.c_str();
    }

    void reset() noexcept
    {
        parsed.clear();
        formatted.clear();
    }

    UtcCacheSizes sizes() const noexcept { return {parsed.size(), formatted.size()}; }

private:
    // Both maps own their text; formatted string addresses survive hash table growth.
    std::map<std::string, ParsedUtc, std::less<>> parsed;
    std::unordered_map<std::int64_t, std::string> formatted;
};

} // namespace Expr::detail
