#pragma once

#include <chrono>
#include <cstdint>
#include <optional>
#include <string_view>

namespace Expr::detail {

enum class UtcField { Year, Month, Day, Hour, Minute, Second };

struct UtcFields {
    std::chrono::year_month_day date;
    int hour;
    int minute;
    int second;
};

constexpr std::int64_t utcEpochSeconds(const UtcFields& fields) noexcept
{
    const auto midnight = std::chrono::sys_days(fields.date).time_since_epoch();
    return std::chrono::duration_cast<std::chrono::seconds>(midnight).count()
        + fields.hour * 3600 + fields.minute * 60 + fields.second;
}

inline std::optional<UtcFields> parseUtc(std::string_view text) noexcept
{
    if (text.size() != 19 || text[4] != '-' || text[7] != '-' || text[10] != ' '
        || text[13] != ':' || text[16] != ':') {
        return std::nullopt;
    }
    const auto decimal = [&](std::size_t offset, std::size_t width) {
        int value = 0;
        for (const char digit : text.substr(offset, width)) {
            if (digit < '0' || digit > '9') {
                return -1;
            }
            value = value * 10 + (digit - '0');
        }
        return value;
    };
    const auto year = decimal(0, 4);
    const auto month = decimal(5, 2);
    const auto day = decimal(8, 2);
    const auto hour = decimal(11, 2);
    const auto minute = decimal(14, 2);
    const auto second = decimal(17, 2);
    if (year < 0 || month < 1 || month > 12 || day < 1 || day > 31
        || hour < 0 || hour > 23 || minute < 0 || minute > 59 || second < 0 || second > 59) {
        return std::nullopt;
    }
    const auto date = std::chrono::year(year) / static_cast<unsigned>(month) / static_cast<unsigned>(day);
    if (!date.ok()) {
        return std::nullopt;
    }
    return UtcFields{date, hour, minute, second};
}

} // namespace Expr::detail
