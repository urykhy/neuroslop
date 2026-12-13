// Standalone GNU ld allocation check; intentionally not linked into benchmark_bin.
#include "calculator_fixture.hpp"
#include "engine.hpp"

#include <cstddef>
#include <iostream>

namespace {
bool tracking = false;
std::size_t allocations = 0;
std::size_t bytes = 0;
std::size_t frees = 0;
}

extern "C" void* __real__Znwm(std::size_t size);
extern "C" void __real__ZdlPvm(void* data, std::size_t size) noexcept;
extern "C" void __real__ZdlPv(void* data) noexcept;

extern "C" void* __wrap__Znwm(std::size_t size)
{
    if (tracking) {
        ++allocations;
        bytes += size;
    }
    return __real__Znwm(size);
}

extern "C" void __wrap__ZdlPvm(void* data, std::size_t size) noexcept
{
    if (tracking && data) {
        ++frees;
    }
    __real__ZdlPvm(data, size);
}

extern "C" void __wrap__ZdlPv(void* data) noexcept
{
    if (tracking && data) {
        ++frees;
    }
    __real__ZdlPv(data);
}

int main(int argc, char** argv)
{
    using Expr::detail::CalculatorAccess;
    using Expr::detail::ContextAccess;
    const bool cold = argc == 2 && std::string_view(argv[1]) == "cold";
    if (argc != 1 && !cold) {
        std::cerr << "usage: warm_allocations [cold]\n";
        return 2;
    }
    const auto rules = Expr::bench::fixtureRules();
    const auto params = Expr::bench::fixtureParams();
    const auto calculator = CalculatorAccess::loadWithTypedReadCounters(rules);
    Expr::EvaluationContext context;
    CalculatorAccess::prepare(calculator, context);
    if (CalculatorAccess::evaluatePrepared(calculator, params, context) != Expr::bench::fixtureMatches) {
        return 1;
    }
    if (cold) {
        CalculatorAccess::prepare(calculator, context);
    }

    const auto opBefore = context.operationCacheCounts();
    const auto typedBefore = ContextAccess::typedReads(context);
    bool matchesExpected;
    tracking = true;
    {
        const auto matches = CalculatorAccess::evaluatePrepared(calculator, params, context);
        matchesExpected = matches == Expr::bench::fixtureMatches;
    }
    const auto opAfter = context.operationCacheCounts();
    const auto typedAfter = ContextAccess::typedReads(context);
    if (cold) {
        CalculatorAccess::prepare(calculator, context);
    }
    tracking = false;
    std::cout << "allocations=" << allocations << " bytes=" << bytes << " frees=" << frees
              << " op_hits=" << opAfter.hits - opBefore.hits << " op_misses=" << opAfter.misses - opBefore.misses
              << " typed_hits=" << typedAfter.hits - typedBefore.hits
              << " typed_misses=" << typedAfter.misses - typedBefore.misses
              << " typed_lookups=" << typedAfter.lookups - typedBefore.lookups << '\n';
    const bool expectedAllocation = cold || (allocations == 1 && bytes == rules.size() * sizeof(std::string_view) && frees == 1);
    const bool expectedOperationCounts = opAfter.hits - opBefore.hits == (cold ? 3U : 15U)
        && opAfter.misses - opBefore.misses == (cold ? 12U : 0U);
    const bool expectedTypedCounts = typedAfter.hits - typedBefore.hits == (cold ? 5U : 3U)
        && typedAfter.misses - typedBefore.misses == (cold ? 11U : 0U)
        && typedAfter.lookups - typedBefore.lookups == (cold ? 11U : 0U);
    return matchesExpected && expectedAllocation && expectedOperationCounts && expectedTypedCounts ? 0 : 1;
}
