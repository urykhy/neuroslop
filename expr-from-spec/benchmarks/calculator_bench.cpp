#include "calculator_fixture.hpp"
#include "engine.hpp"

#include <benchmark/benchmark.h>

#include <cstdint>
#include <exception>
#include <string>
#include <utility>

namespace {

void BM_RuleLoad(benchmark::State& state)
{
    auto rules = Expr::bench::fixtureRules();
    const auto base = rules;
    const auto count = static_cast<std::int64_t>(base.size());
    for (std::int64_t index = count; index < state.range(0); index += count) {
        for (const auto& [name, expression] : base) {
            rules.emplace(name + '-' + std::to_string(index / count), expression);
        }
    }
    try {
        // Verify the fixture outside timing. Only load and teardown are timed below.
        const Expr::Calculator validation(rules);
        if (validation.process(Expr::bench::fixtureParams()).size() != rules.size()) {
            state.SkipWithError("load fixture did not match every rule");
            return;
        }
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
        return;
    }

    for (auto _ : state) {
        const Expr::Calculator calculator(rules);
        benchmark::DoNotOptimize(&calculator);
    }
    state.SetItemsProcessed(state.iterations() * state.range(0));
}

BENCHMARK(BM_RuleLoad)->Arg(12)->Arg(120)->Unit(benchmark::kMicrosecond);

using Expr::detail::CalculatorAccess;
using Expr::detail::ContextAccess;

bool validateWarmTypedReads(const std::map<std::string, std::string>& rules, const Expr::UserParams& params)
{
    // This uses different emitted helpers; it is a separate, untimed validation run.
    const auto counted = CalculatorAccess::loadWithTypedReadCounters(rules);
    Expr::EvaluationContext context;
    CalculatorAccess::prepare(counted, context);
    if (CalculatorAccess::evaluatePrepared(counted, params, context) != Expr::bench::fixtureMatches) {
        return false;
    }
    const auto before = ContextAccess::typedReads(context);
    const auto matches = CalculatorAccess::evaluatePrepared(counted, params, context);
    const auto after = ContextAccess::typedReads(context);
    return matches == Expr::bench::fixtureMatches && after.hits - before.hits == 3 && after.misses == before.misses
        && after.lookups == before.lookups;
}

void benchmarkWarmSweep(benchmark::State& state, bool cacheOperations)
{
    try {
        const auto rules = Expr::bench::fixtureRules();
        const auto params = Expr::bench::fixtureParams();
        const auto calculator = CalculatorAccess::load(rules, {.cacheOperations = cacheOperations});
        Expr::EvaluationContext context;
        CalculatorAccess::prepare(calculator, context);
        if (CalculatorAccess::evaluatePrepared(calculator, params, context) != Expr::bench::fixtureMatches) {
            state.SkipWithError("warm fixture did not match all 12 rules in order");
            return;
        }
        const auto before = context.operationCacheCounts();
        const auto matches = CalculatorAccess::evaluatePrepared(calculator, params, context);
        const auto after = context.operationCacheCounts();
        const std::size_t expectedHits = cacheOperations ? 15 : 0;
        if (matches != Expr::bench::fixtureMatches || after.hits - before.hits != expectedHits
            || after.misses != before.misses || (!cacheOperations && (after.hits != 0 || after.misses != 0))) {
            state.SkipWithError("unexpected operation-cache counts in a warm sweep");
            return;
        }
        if (cacheOperations && !validateWarmTypedReads(rules, params)) {
            state.SkipWithError("expected three typed hits and no misses or lookups in a warm sweep");
            return;
        }

        for (auto _ : state) {
            auto warmMatches = CalculatorAccess::evaluatePrepared(calculator, params, context);
            benchmark::DoNotOptimize(warmMatches);
        }
        state.SetItemsProcessed(state.iterations() * static_cast<std::int64_t>(rules.size()));
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
    }
}

void BM_Calculator(benchmark::State& state)
{
    benchmarkWarmSweep(state, true /* cacheOperations */);
}

BENCHMARK(BM_Calculator)->ArgName("warm")->Arg(1)->Unit(benchmark::kNanosecond);

void BM_CalculatorCold(benchmark::State& state)
{
    try {
        const auto rules = Expr::bench::fixtureRules();
        const auto params = Expr::bench::fixtureParams();
        const auto counted = CalculatorAccess::loadWithTypedReadCounters(rules);
        Expr::EvaluationContext validation;
        for (int sweep = 0; sweep < 2; ++sweep) {
            CalculatorAccess::prepare(counted, validation);
            const auto matches = CalculatorAccess::evaluatePrepared(counted, params, validation);
            const auto operations = validation.operationCacheCounts();
            const auto typed = ContextAccess::typedReads(validation);
            if (matches != Expr::bench::fixtureMatches || operations.hits != 3 || operations.misses != 12
                || typed.hits != 5 || typed.misses != 11 || typed.lookups != 11) {
                state.SkipWithError("unexpected cold fixture matches or cache counts");
                return;
            }
        }

        const Expr::Calculator calculator(rules);
        Expr::EvaluationContext context;
        CalculatorAccess::prepare(calculator, context);
        for (auto _ : state) {
            {
                auto matches = CalculatorAccess::evaluatePrepared(calculator, params, context);
                benchmark::DoNotOptimize(matches);
            }
            CalculatorAccess::prepare(calculator, context);
        }
        state.SetItemsProcessed(state.iterations() * static_cast<std::int64_t>(rules.size()));
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
    }
}

BENCHMARK(BM_CalculatorCold)->Name("BM_Calculator")->ArgName("cold")->Arg(1)->Unit(benchmark::kNanosecond);

enum class BatchWorkload { Fixture, Numeric, StringUtc };
enum class ContextMode { Fresh, Reuse };

struct BatchCase {
    std::map<std::string, std::string> rules;
    Expr::UserParams params;
    std::vector<std::string_view> expected;
};

BatchCase publicBatchCase(BatchWorkload workload)
{
    switch (workload) {
    case BatchWorkload::Fixture:
        return {Expr::bench::fixtureRules(), Expr::bench::fixtureParams(), Expr::bench::fixtureMatches};
    case BatchWorkload::Numeric:
        return {
            {{"a", "p.a >= 1"}, {"b", "p.b < 2"}, {"c", "p.c == 3"}, {"d", "p.d > 4"},
                {"e", "p.e != 5"}, {"f", "p.f == 6"}},
            {{"p", {{"a", 1}, {"b", 2}, {"c", 3}, {"d", 4}, {"e", 6}, {"f", 6}}}},
            {"a", "c", "e", "f"},
        };
    case BatchWorkload::StringUtc:
        return {
            {{"a1", "length(p.name) > 3"}, {"a2", "length(p.name) > 3"}, {"a3", "length(p.name) > 3"},
                {"b1", "year(p.time) == 2024"}, {"b2", "year(p.time) == 2024"}, {"b3", "year(p.time) == 2024"},
                {"c1", R"(like(p.name,"Al%"))"}, {"c2", R"(like(p.name,"Al%"))"}, {"c3", R"(like(p.name,"Al%"))"}},
            {{"p", {{"name", "Alice"}, {"time", "2024-02-29 12:34:56"}}}},
            {"a1", "a2", "a3", "b1", "b2", "b3", "c1", "c2", "c3"},
        };
    }
    std::unreachable();
}

void BM_PublicBatch(benchmark::State& state, BatchWorkload workload, ContextMode mode, bool traced = false)
{
    try {
        const auto batch = publicBatchCase(workload);
        const Expr::Calculator calculator(batch.rules, {.trace = traced});
        Expr::EvaluationContext reusable;
        if (calculator.process(batch.params, reusable) != batch.expected) {
            state.SkipWithError("unexpected public-batch matches");
            return;
        }
        if (workload == BatchWorkload::Fixture) {
            auto changed = batch.params;
            changed["user"]["age"] = 16;
            changed["user"]["role"] = "guest";
            const std::vector<std::string_view> expected{
                "expr10", "expr12", "expr3", "expr4", "expr5", "expr6", "expr7", "expr8",
            };
            if (calculator.process(changed, reusable) != expected
                || calculator.process(batch.params, reusable) != batch.expected) {
                state.SkipWithError("reused public-batch context kept values from a prior batch");
                return;
            }
        }
        if (traced && (reusable.trace().empty() || reusable.traceTruncated())) {
            state.SkipWithError("expected complete public-batch trace");
            return;
        }

        if (mode == ContextMode::Fresh) {
            for (auto _ : state) {
                auto matches = calculator.process(batch.params);
                benchmark::DoNotOptimize(matches);
            }
        } else {
            for (auto _ : state) {
                auto matches = calculator.process(batch.params, reusable);
                benchmark::DoNotOptimize(matches);
            }
        }
        state.SetItemsProcessed(state.iterations() * static_cast<std::int64_t>(batch.rules.size()));
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
    }
}

BENCHMARK_CAPTURE(BM_PublicBatch, fixture_fresh, BatchWorkload::Fixture, ContextMode::Fresh)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_PublicBatch, fixture_reused, BatchWorkload::Fixture, ContextMode::Reuse)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_PublicBatch, numeric_low_reuse, BatchWorkload::Numeric, ContextMode::Reuse)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_PublicBatch, string_utc_high_reuse, BatchWorkload::StringUtc, ContextMode::Reuse)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_PublicBatch, fixture_traced, BatchWorkload::Fixture, ContextMode::Reuse, true /* traced */)
    ->Unit(benchmark::kNanosecond);

enum class Reuse { Low, High };
enum class CacheMode { Bypassed, Enabled };

void BM_TypedCache(benchmark::State& state, Reuse reuse, CacheMode mode)
{
    try {
        const bool shared = reuse == Reuse::High;
        const bool enabled = mode == CacheMode::Enabled;
        const std::map<std::string, std::string> rules{
            {"a", "length(user.name) > 3"},
            {"b", shared ? R"(user.name == "Alice")" : R"(user.owner == "Alice")"},
        };
        const Expr::UserParams params{{"user", {{"name", "Alice"}, {"owner", "Alice"}}}};
        const std::vector<std::string_view> expected{"a", "b"};
        const auto counted = CalculatorAccess::load(rules,
            {.cacheTypedReads = enabled, .cacheOperations = false, .countTypedReads = true});
        Expr::EvaluationContext validation;
        const auto validationMatches = counted.process(params, validation);
        const auto reads = ContextAccess::typedReads(validation);
        const auto operations = validation.operationCacheCounts();
        const std::size_t lookups = shared && enabled ? 1 : 2;
        if (validationMatches != expected || reads.lookups != lookups || reads.misses != (enabled ? lookups : 0)
            || reads.hits != (enabled ? rules.size() - lookups : 0) || operations.hits != 0 || operations.misses != 0) {
            state.SkipWithError("unexpected typed and underlying lookup counts");
            return;
        }

        const auto calculator = CalculatorAccess::load(rules, {.cacheTypedReads = enabled, .cacheOperations = false});
        Expr::EvaluationContext context;
        if (calculator.process(params, context) != expected) {
            state.SkipWithError("unexpected typed-cache comparison matches");
            return;
        }
        for (auto _ : state) {
            auto matches = calculator.process(params, context);
            benchmark::DoNotOptimize(matches);
        }
        state.SetItemsProcessed(state.iterations() * static_cast<std::int64_t>(rules.size()));
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
    }
}

BENCHMARK_CAPTURE(BM_TypedCache, high_enabled, Reuse::High, CacheMode::Enabled)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_TypedCache, high_bypassed, Reuse::High, CacheMode::Bypassed)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_TypedCache, low_enabled, Reuse::Low, CacheMode::Enabled)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_TypedCache, low_bypassed, Reuse::Low, CacheMode::Bypassed)->Unit(benchmark::kNanosecond);

void BM_OperationCache(benchmark::State& state, Reuse reuse, CacheMode mode)
{
    try {
        auto batch = publicBatchCase(BatchWorkload::StringUtc);
        if (reuse == Reuse::Low) {
            // Same operands and parameters, but every reached predicate is structurally distinct.
            batch.rules.at("a2") = "length(p.name) >= 4";
            batch.rules.at("a3") = "length(p.name) < 20";
            batch.rules.at("b2") = "year(p.time) >= 2024";
            batch.rules.at("b3") = "year(p.time) < 2025";
            batch.rules.at("c2") = R"(like(p.name,"A%"))";
            batch.rules.at("c3") = R"(like(p.name,"Alice"))";
        }
        const bool enabled = mode == CacheMode::Enabled;
        const auto calculator = CalculatorAccess::load(batch.rules, {.cacheOperations = enabled});
        Expr::EvaluationContext context;
        const auto validated = calculator.process(batch.params, context);
        const auto counts = context.operationCacheCounts();
        const std::size_t misses = enabled ? (reuse == Reuse::High ? 3 : batch.rules.size()) : 0;
        const std::size_t hits = enabled ? batch.rules.size() - misses : 0;
        if (validated != batch.expected || counts.hits != hits || counts.misses != misses) {
            state.SkipWithError("unexpected operation-cache comparison matches or counts");
            return;
        }
        for (auto _ : state) {
            auto matches = calculator.process(batch.params, context);
            benchmark::DoNotOptimize(matches);
        }
        state.SetItemsProcessed(state.iterations() * static_cast<std::int64_t>(batch.rules.size()));
    } catch (const std::exception& error) {
        state.SkipWithError(error.what());
    }
}

void BM_OperationCacheWarm(benchmark::State& state, CacheMode mode)
{
    benchmarkWarmSweep(state, mode == CacheMode::Enabled);
}

BENCHMARK_CAPTURE(BM_OperationCache, high_enabled, Reuse::High, CacheMode::Enabled)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_OperationCache, high_bypassed, Reuse::High, CacheMode::Bypassed)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_OperationCache, low_enabled, Reuse::Low, CacheMode::Enabled)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_OperationCache, low_bypassed, Reuse::Low, CacheMode::Bypassed)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_OperationCacheWarm, enabled, CacheMode::Enabled)->Unit(benchmark::kNanosecond);
BENCHMARK_CAPTURE(BM_OperationCacheWarm, bypassed, CacheMode::Bypassed)->Unit(benchmark::kNanosecond);

} // namespace

BENCHMARK_MAIN();
