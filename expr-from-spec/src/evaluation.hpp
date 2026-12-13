#pragma once

#include "operation_cache.hpp"
#include "trace.hpp"
#include "utc_cache.hpp"

#include <glaze/json/generic.hpp>

#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <list>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

namespace Expr {

using UserParams = std::map<std::string, glz::generic_i64>;

namespace detail {
struct RuntimeAccess;
struct ContextAccess;
class TccProgram;

using SubstringKey = std::tuple<std::uint64_t, std::int64_t, std::int64_t>; // string slot, start, length

struct TypedReadCounts {
    std::size_t hits = 0;
    std::size_t misses = 0;
    std::size_t lookups = 0;
};
} // namespace detail

class EvaluationError : public std::runtime_error {
public:
    EvaluationError(std::string_view ruleName, std::string_view diagnostic);

    std::string_view ruleName() const noexcept { return failingRuleName; }
    std::string_view diagnostic() const noexcept { return evaluationDiagnostic; }

private:
    std::string failingRuleName;
    std::string evaluationDiagnostic;
};

class EvaluationContext {
public:
    using Clock = std::function<std::chrono::sys_seconds()>;

    EvaluationContext() = default;
    explicit EvaluationContext(Clock clock) : clock(std::move(clock)) {}

    // The view remains valid until the next evaluation or context mutation.
    std::string_view diagnostic() const noexcept
    {
        if (!currentDiagnostic) {
            return {};
        }
        if (currentDiagnostic->empty()) {
            return "runtime helper failed";
        }
        return *currentDiagnostic;
    }

    OperationCacheCounts operationCacheCounts() const noexcept { return operationCache.counts(); }
    const std::vector<std::string>& trace() const noexcept { return traceState.lines; }
    bool traceTruncated() const noexcept { return traceState.truncated; }

private:
    friend class Calculator;
    friend struct detail::RuntimeAccess;
    friend struct detail::ContextAccess;
    friend class detail::TccProgram;

    void prepareBatch(const std::array<std::size_t, 3>& slotCounts, std::size_t operationSlots = 0,
        std::size_t traceBudget = detail::defaultTraceBudget)
    {
        currentDiagnostic.reset();
        traceState.reset(traceBudget);
        integerSlots.clear();
        doubleSlots.clear();
        stringSlots.clear();
        clockSampled = false;
        batchEpoch.reset();
        utcCache.reset();
        substrings.clear();
        ownedStrings.clear();
        typedReadCounts = {};
        operationCache.reset(operationSlots);
        const auto [integers, doubles, strings] = slotCounts;
        integerSlots.resize(integers);
        doubleSlots.resize(doubles);
        stringSlots.resize(strings);
    }

    // Appending preserves earlier strings, including their inline buffers.
    std::list<std::string> ownedStrings;
    std::vector<std::optional<std::int64_t>> integerSlots;
    std::vector<std::optional<double>> doubleSlots;
    // Observers only: pointers refer either to bound inputs or to ownedStrings.
    std::vector<std::optional<const char*>> stringSlots;
    detail::TypedReadCounts typedReadCounts;
    detail::OperationCache operationCache;
    detail::UtcCache utcCache;
    std::map<detail::SubstringKey, std::string> substrings;
    std::optional<std::string> currentDiagnostic;
    detail::TraceState traceState;
    Clock clock;
    bool clockSampled = false;
    std::optional<std::int64_t> batchEpoch;
    const UserParams* currentParams = nullptr;
};

namespace detail {

struct ContextAccess {
    static TypedReadCounts typedReads(const EvaluationContext& context) noexcept { return context.typedReadCounts; }
    static UtcCacheSizes utcCacheSizes(const EvaluationContext& context) noexcept { return context.utcCache.sizes(); }
    static std::size_t substringCacheSize(const EvaluationContext& context) noexcept { return context.substrings.size(); }
    static void prepare(EvaluationContext& context, const std::array<std::size_t, 3>& slotCounts,
        std::size_t operationSlots = 0)
    {
        context.prepareBatch(slotCounts, operationSlots);
    }
};

} // namespace detail

} // namespace Expr
