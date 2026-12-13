#pragma once

#include "calculator.hpp"

#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <optional>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

namespace Expr::fuzz {

inline constexpr std::size_t maxInputSize = 1024;

inline std::string_view takeLine(std::string_view& input)
{
    const auto delimiter = input.find('\n');
    const auto line = input.substr(0, delimiter);
    input.remove_prefix(delimiter == std::string_view::npos ? input.size() : delimiter + 1);
    return line;
}

template <class Number>
std::optional<glz::generic_i64> number(std::string_view text)
{
    if (text.empty()) {
        return std::nullopt;
    }
    Number value{};
    const auto* end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    if (result.ec == std::errc{} && result.ptr == end) {
        return glz::generic_i64(value);
    }
    return std::nullopt;
}

inline std::optional<glz::generic_i64> typedField(std::string_view line)
{
    if (line.starts_with("i:")) {
        return number<std::int64_t>(line.substr(2));
    }
    if (line.starts_with("d:")) {
        return number<double>(line.substr(2));
    }
    if (line.starts_with("s:")) {
        return glz::generic_i64(std::string(line.substr(2)));
    }
    if (line == "true" || line == "false") {
        return glz::generic_i64(line == "true");
    }
    if (line == "null") {
        return glz::generic_i64(nullptr);
    }
    if (line == "array") {
        return glz::generic_i64(glz::generic_i64::array_t{});
    }
    if (line == "object") {
        return glz::generic_i64(glz::generic_i64::object_t{});
    }
    return std::nullopt;
}

inline UserParams decodeParams(std::string_view input)
{
    // The source mode is followed by fixed-position LF-separated fields.
    // Missing/truncated/unknown fields are omitted. Strings preserve raw bytes.
    const auto mode = takeLine(input);
    if (mode == "missing") {
        return {};
    }
    if (mode == "scalar") {
        return {{"p", 9}};
    }
    glz::generic_i64::object_t fields;
    for (const auto* key : {"flag", "n", "x", "text", "time", "pattern", "escape"}) {
        if (auto value = typedField(takeLine(input))) {
            fields.emplace(key, std::move(*value));
        }
    }
    return {{"p", std::move(fields)}};
}

inline std::chrono::sys_seconds fixedClock() noexcept
{
    using namespace std::chrono;
    return sys_days(year(2024) / 2 / 29) + hours(12) + minutes(34) + seconds(56);
}

struct Outcome {
    std::vector<std::string_view> matches;
    std::string rule;
    std::string diagnostic;
    std::size_t hits = 0;
    std::size_t misses = 0;

    bool operator==(const Outcome&) const = default;
};

inline Outcome runBatch(const Calculator& calculator, const UserParams& params, EvaluationContext& context)
{
    Outcome outcome;
    try {
        outcome.matches = calculator.process(params, context);
    } catch (const EvaluationError& error) {
        outcome.rule = error.ruleName();
        outcome.diagnostic = error.diagnostic();
    }
    const auto counts = context.operationCacheCounts();
    outcome.hits = counts.hits;
    outcome.misses = counts.misses;
    return outcome;
}

inline void checkParity(const Calculator& untraced, const Calculator& traced, const UserParams& params)
{
    EvaluationContext plainContext(fixedClock);
    EvaluationContext traceContext(fixedClock);
    const auto expected = runBatch(untraced, params, plainContext);
    if (runBatch(traced, params, traceContext) != expected || !plainContext.trace().empty()) {
        std::abort();
    }
    // Reuse contexts after an unrelated input (which may fail) to exercise reset as well.
    if (runBatch(untraced, {}, plainContext) != runBatch(traced, {}, traceContext)
        || runBatch(untraced, params, plainContext) != expected || runBatch(traced, params, traceContext) != expected) {
        std::abort();
    }
}

} // namespace Expr::fuzz
