#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace Expr::detail {

inline constexpr std::size_t defaultTraceBudget = 64 * 1024;

class TraceState {
public:
    void reset(std::size_t budget) noexcept
    {
        lines.clear();
        endRule();
        remaining = budget;
        truncated = false;
    }

    void endRule() noexcept
    {
        events.clear();
        eventBytes = 0;
    }

    void event(std::string_view label) noexcept
    {
        if (truncated) {
            return;
        }
        if (eventBytes > remaining || label.size() > remaining - eventBytes) {
            truncated = true;
            return;
        }
        try {
            events.push_back(label); // All labels are static literals.
            eventBytes += label.size();
        } catch (...) {
            truncated = true;
        }
    }

    void append(std::string line)
    {
        const auto size = line.size();
        lines.push_back(std::move(line));
        remaining -= size;
    }

    std::vector<std::string> lines;
    std::vector<std::string_view> events;
    std::size_t remaining = defaultTraceBudget;
    bool truncated = false;

private:
    std::size_t eventBytes = 0;
};

// Keep this layout in sync with the C definition in traceDeclarations().
struct TraceValue {
    std::int64_t kind; // ValueKind, or -1 (unavailable), -2 (skipped)
    std::int64_t integer;
    double real;
    const char* text;
};

class TraceLine {
public:
    explicit TraceLine(std::size_t limit) : limit(limit) {}

    TraceLine& add(std::string_view bytes)
    {
        if (bytes.size() > limit - text.size()) {
            throw BudgetExceeded{};
        }
        text.append(bytes);
        return *this;
    }

    TraceLine& quote(std::string_view value)
    {
        add("\"");
        for (const unsigned char byte : value) {
            escape(byte);
        }
        return add("\"");
    }

    TraceLine& value(const TraceValue& value);

    TraceLine& caches(const TraceState& trace, std::size_t first)
    {
        add(" | caches=[");
        for (auto index = first; index < trace.events.size(); ++index) {
            if (index != first) {
                add(", ");
            }
            add(trace.events[index]);
        }
        return add("]");
    }

    std::string take() && { return std::move(text); }

private:
    struct BudgetExceeded {};

    void escape(unsigned char byte)
    {
        switch (byte) {
        case '"': add("\\\""); break;
        case '\\': add("\\\\"); break;
        case '\n': add("\\n"); break;
        case '\r': add("\\r"); break;
        case '\t': add("\\t"); break;
        default:
            if (byte < 0x20 || byte == 0x7f) {
                constexpr char hex[] = "0123456789abcdef";
                const char encoded[] = {'\\', 'x', hex[byte >> 4], hex[byte & 0x0f]};
                add(std::string_view(encoded, sizeof encoded));
            } else {
                const auto character = static_cast<char>(byte);
                add(std::string_view(&character, 1));
            }
        }
    }

    const std::size_t limit;
    std::string text;
};

} // namespace Expr::detail
