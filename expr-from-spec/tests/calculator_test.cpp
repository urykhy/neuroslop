#define BOOST_TEST_MODULE ExprCalculatorTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "cache_plan.hpp"
#include "engine.hpp"

#include <libtcc.h>

#include <algorithm>
#include <barrier>
#include <future>
#include <utility>

namespace {

using Expr::Calculator;
using Expr::EvaluationContext;
using Expr::EvaluationError;
using Expr::LoadError;
using Expr::UserParams;

template <class T>
concept CanProcess = requires(T&& calculator, const UserParams& params) {
    std::forward<T>(calculator).process(params);
};

static_assert(CanProcess<const Calculator&>);
static_assert(!CanProcess<Calculator>);
static_assert(!CanProcess<const Calculator>);

template <class T>
concept CanProcessWithContext = requires(T&& calculator, const UserParams& params, EvaluationContext& context) {
    std::forward<T>(calculator).process(params, context);
};

static_assert(CanProcessWithContext<const Calculator&>);
static_assert(!CanProcessWithContext<Calculator>);
static_assert(!CanProcessWithContext<const Calculator>);

int compileCalls = 0;
std::vector<std::string>* capturedSources = nullptr;
std::vector<std::string>* capturedSymbols = nullptr;

struct CaptureLoad {
    explicit CaptureLoad(std::vector<std::string>& sources, std::vector<std::string>* symbols = nullptr)
    {
        capturedSources = &sources;
        capturedSymbols = symbols;
    }
    ~CaptureLoad()
    {
        capturedSources = nullptr;
        capturedSymbols = nullptr;
    }
};

} // namespace

// Meson wraps this call in the test executable only.
extern "C" int __real_tcc_compile_string(TCCState* state, const char* source);
extern "C" int __wrap_tcc_compile_string(TCCState* state, const char* source)
{
    ++compileCalls;
    if (capturedSources) {
        capturedSources->emplace_back(source);
    }
    return __real_tcc_compile_string(state, source);
}

extern "C" int __real_tcc_add_symbol(TCCState* state, const char* name, const void* value);
extern "C" int __wrap_tcc_add_symbol(TCCState* state, const char* name, const void* value)
{
    if (capturedSymbols) {
        capturedSymbols->emplace_back(name);
    }
    return __real_tcc_add_symbol(state, name, value);
}

BOOST_AUTO_TEST_CASE(matches_nonzero_rules_in_lexicographic_order)
{
    const Calculator calculator({{"z", "1"}, {"a", "-1"}, {"m", "0"}});
    const auto matches = calculator.process({});

    BOOST_REQUIRE_EQUAL(matches.size(), 2U);
    BOOST_CHECK_EQUAL(matches[0], "a");
    BOOST_CHECK_EQUAL(matches[1], "z");
}

BOOST_AUTO_TEST_CASE(empty_ruleset_has_no_matches)
{
    const Calculator calculator(std::map<std::string, std::string>{});
    BOOST_CHECK(calculator.process({}).empty());
}

BOOST_AUTO_TEST_CASE(batch_stops_at_the_first_failure_and_can_be_retried)
{
    const Calculator calculator({{"a", "1"}, {"b", "p.missing"}, {"c", "q.missing"}});
    EvaluationContext context;
    UserParams params{{"p", glz::generic_i64::object_t{}}};

    // Both reads would fail. The diagnostic for b must survive, not be replaced by c's.
    BOOST_CHECK_EXCEPTION(calculator.process(params, context), EvaluationError,
        [](const EvaluationError& error) {
            return error.ruleName() == "b" && error.diagnostic().contains("p.missing") &&
                error.diagnostic().contains("missing key");
        });
    BOOST_CHECK(context.diagnostic().contains("p.missing"));
    BOOST_CHECK(!context.diagnostic().contains("q.missing"));

    params["p"]["missing"] = 2;
    params["q"]["missing"] = 3;
    const auto matches = calculator.process(params, context);
    const std::vector<std::string_view> expected{"a", "b", "c"};
    BOOST_CHECK_EQUAL_COLLECTIONS(matches.begin(), matches.end(), expected.begin(), expected.end());
    BOOST_CHECK(context.diagnostic().empty());
}

BOOST_AUTO_TEST_CASE(empty_batch_clears_a_prior_diagnostic)
{
    const Calculator failing(std::map<std::string, std::string>{{"rule", "p.missing"}});
    const Calculator empty(std::map<std::string, std::string>{});
    EvaluationContext context;

    BOOST_REQUIRE_THROW(failing.process({}, context), EvaluationError);
    BOOST_REQUIRE(!context.diagnostic().empty());
    BOOST_CHECK(empty.process({}, context).empty());
    BOOST_CHECK(context.diagnostic().empty());
}

BOOST_AUTO_TEST_CASE(opt_in_rule_trace_records_only_attempted_rules_and_resets_each_batch)
{
    const std::map<std::string, std::string> rules{{"a", "2.5"}, {"b", "p.value"}, {"c", "9"}};
    const Calculator traced(rules, {.trace = true});
    EvaluationContext context;
    BOOST_REQUIRE_THROW(traced.process({}, context), EvaluationError);
    BOOST_REQUIRE_EQUAL(context.trace().size(), 2U);
    BOOST_CHECK(context.trace()[0].contains(R"(rule="a" | expression="2.5" | result=2)"));
    BOOST_CHECK(context.trace()[1].contains(R"(rule="b" | expression="p.value" | error=)"));
    BOOST_CHECK(context.trace()[1].contains("parameter 'p.value'"));

    const UserParams params{{"p", {{"value", 7}}}};
    BOOST_CHECK_EQUAL(traced.process(params, context).size(), 3U);
    BOOST_REQUIRE_EQUAL(context.trace().size(), 3U);
    BOOST_CHECK(context.trace()[1].contains(R"(rule="b" | expression="p.value" | result=7)"));
    BOOST_CHECK(context.trace()[2].contains(R"(rule="c" | expression="9" | result=9)"));

    const Calculator untraced(rules);
    BOOST_REQUIRE_THROW(untraced.process({}, context), EvaluationError);
    BOOST_CHECK(context.trace().empty());
}

BOOST_AUTO_TEST_CASE(traced_predicates_record_values_ordered_cache_events_and_skipped_arguments)
{
    const Calculator calculator({{"a", "length(p.name) > 3"}, {"b", "length(p.name) > 3"}}, {.trace = true});
    const UserParams params{{"p", {{"name", "A\"B\nC"}}}};
    EvaluationContext context;
    BOOST_CHECK_EQUAL(calculator.process(params, context).size(), 2U);
    BOOST_REQUIRE_EQUAL(context.trace().size(), 5U);
    BOOST_CHECK(context.trace()[0].contains(R"(expression="length" | args=["A\"B\nC"] | result=5)"));
    BOOST_CHECK(context.trace()[1].contains(R"(expression=">" | args=[5, 3] | result=1)"));
    BOOST_CHECK(context.trace()[1].contains("caches=[OpCache:miss, Interning.string:miss]"));
    BOOST_CHECK(context.trace()[2].contains("caches=[OpCache:miss, Interning.string:miss]"));
    BOOST_CHECK(context.trace()[3].contains("args=<skipped> | result=1 | caches=[OpCache:hit]"));
    BOOST_CHECK(context.trace()[4].contains("caches=[OpCache:hit]"));
    BOOST_CHECK(!context.traceTruncated());
}

BOOST_AUTO_TEST_CASE(traces_preserve_lazy_control_flow_and_report_unavailable_values)
{
    const Calculator calculator({
        {"a", R"(1 or year(p.never) == 2024)"},
        {"b", R"(1 ? 7 : length(p.never))"},
        {"c", R"(length(p.missing) > length(p.later))"},
    }, {.trace = true});
    EvaluationContext context;
    const UserParams params{{"p", {{"later", "later"}}}};
    BOOST_CHECK_EXCEPTION(calculator.process(params, context), EvaluationError, [](const EvaluationError& error) {
        return error.ruleName() == "c" && error.diagnostic().contains("p.missing");
    });
    BOOST_REQUIRE_EQUAL(context.trace().size(), 8U);
    BOOST_CHECK(context.trace()[0].contains(R"(expression="or" | args=[1, <skipped>] | result=1 | caches=[])"));
    BOOST_CHECK(context.trace()[2].contains(R"(expression="?:" | args=[1, 7, <skipped>] | result=7 | caches=[])"));
    BOOST_CHECK(context.trace()[4].contains(R"(expression="length" | args=[<unavailable>] | result=<unavailable>)"));
    BOOST_CHECK(context.trace()[6].contains(R"(expression=">" | args=[<unavailable>, <unavailable>])"));
    BOOST_CHECK(context.trace()[7].contains("p.missing"));
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 1U);
}

BOOST_AUTO_TEST_CASE(trace_budget_limits_payload_without_affecting_matches_or_counters)
{
    const std::map<std::string, std::string> rules{{"a", "length(p.name) > 3"}, {"b", "length(p.name) > 3"}};
    const Calculator small(rules, {.trace = true, .traceBudget = 64});
    const UserParams large{{"p", {{"name", std::string(4096, 'z')}}}};
    EvaluationContext context;
    BOOST_CHECK_EQUAL(small.process(large, context).size(), 2U);
    BOOST_CHECK(context.traceTruncated());
    std::size_t storedBytes = 0;
    for (const auto& line : context.trace()) {
        storedBytes += line.size();
    }
    BOOST_CHECK_LE(storedBytes, 64U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 1U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 1U);

    const Calculator defaultBudget(rules, {.trace = true});
    BOOST_CHECK_EQUAL(defaultBudget.process(large, context).size(), 2U);
    BOOST_CHECK(!context.traceTruncated());
    BOOST_CHECK_EQUAL(context.trace().size(), 5U);
}

BOOST_AUTO_TEST_CASE(traced_utc_and_substring_helpers_report_cache_reuse)
{
    const Calculator calculator({
        {"a", R"(substr(p.name,0,2) == "Al" and year(p.time) == 1970)"},
        {"b", R"(substr(p.name,0,2) != "xx" and day(p.time) == 1)"},
        {"c", R"(now() == p.time + 0)"},
    }, {.trace = true});
    const UserParams params{{"p", {{"name", "Alice"}, {"time", "1970-01-01 00:00:00"}}}};
    EvaluationContext context([] { return std::chrono::sys_seconds{}; });
    BOOST_CHECK_EQUAL(calculator.process(params, context).size(), 3U);
    const auto containsLine = [&](std::string_view fragment) {
        return std::ranges::any_of(context.trace(), [&](const auto& line) { return line.contains(fragment); });
    };
    BOOST_CHECK(containsLine(R"(expression="substr" | args=["Alice", 0, 2] | result="Al" | )"
        "caches=[Substring:miss, Interning.string:miss]"));
    BOOST_CHECK(containsLine(R"(expression="substr" | args=<skipped> | result="Al" | caches=[Substring:hit])"));
    BOOST_CHECK(containsLine("caches=[Interning.string:miss, UTC.parse:miss]"));
    BOOST_CHECK(containsLine("caches=[Interning.string:hit, UTC.parse:hit]"));
    BOOST_CHECK(containsLine("caches=[OpCache:miss, UTC.format:miss, Interning.string:hit, UTC.parse:hit, UTC.format:hit]"));
}

BOOST_AUTO_TEST_CASE(traced_and_untraced_batches_agree_on_matches_first_failure_and_probe_counts)
{
    const std::map<std::string, std::string> rules{
        {"a", R"(0 and year(p.invalid) > 0)"},
        {"b", R"(1 ? length(p.name) > 3 : like(p.never,"x"))"},
        {"c", R"(length(p.name) > 3)"},
        {"d", R"(now() == p.time)"},
        {"e", R"(p.fail ? length(p.missing) > length(p.later) : 1)"},
        {"f", "1"},
    };
    const Calculator untraced(rules);
    const Calculator traced(rules, {.trace = true});
    int plainClockReads = 0;
    int traceClockReads = 0;
    EvaluationContext plainContext([&] { ++plainClockReads; return std::chrono::sys_seconds{}; });
    EvaluationContext traceContext([&] { ++traceClockReads; return std::chrono::sys_seconds{}; });
    const auto compareCounts = [&](std::size_t expectedMisses) {
        for (const auto* context : {&plainContext, &traceContext}) {
            BOOST_CHECK_EQUAL(context->operationCacheCounts().misses, expectedMisses);
            BOOST_CHECK_EQUAL(context->operationCacheCounts().hits, 1U);
        }
        BOOST_CHECK(plainContext.trace().empty());
        BOOST_CHECK(!plainContext.traceTruncated());
    };

    UserParams params{{"p", {{"name", "Alice"}, {"time", "1970-01-01 00:00:00"}, {"fail", 0}}}};
    const std::vector<std::string_view> expectedTrue{"b", "c", "d", "e", "f"};
    BOOST_CHECK(untraced.process(params, plainContext) == expectedTrue);
    BOOST_CHECK(traced.process(params, traceContext) == expectedTrue);
    compareCounts(2);

    params["p"]["name"] = "Al";
    const std::vector<std::string_view> expectedFalse{"d", "e", "f"};
    BOOST_CHECK(untraced.process(params, plainContext) == expectedFalse);
    BOOST_CHECK(traced.process(params, traceContext) == expectedFalse);
    compareCounts(2);

    params["p"]["fail"] = 1;
    const auto firstFailure = [&](const Calculator& calculator, EvaluationContext& context) {
        BOOST_CHECK_EXCEPTION(calculator.process(params, context), EvaluationError, [](const EvaluationError& error) {
            return error.ruleName() == "e" && error.diagnostic().contains("p.missing")
                && !error.diagnostic().contains("p.later");
        });
    };
    firstFailure(untraced, plainContext);
    firstFailure(traced, traceContext);
    BOOST_CHECK_EQUAL(plainContext.diagnostic(), traceContext.diagnostic());
    BOOST_REQUIRE(!traceContext.trace().empty());
    BOOST_CHECK(traceContext.trace().back().contains(R"(rule="e")"));
    BOOST_CHECK_EQUAL(plainClockReads, 3);
    BOOST_CHECK_EQUAL(traceClockReads, plainClockReads);
    compareCounts(3);
}

BOOST_AUTO_TEST_CASE(only_traced_programs_emit_and_register_trace_helpers)
{
    const std::map<std::string, std::string> rules{{"a", R"(year(p.time) == 1970 and length(p.name) > 3)"}};
    std::vector<std::string> sources;
    std::vector<std::string> symbols;
    const CaptureLoad capture(sources, &symbols);
    const Calculator untraced(rules);
    BOOST_REQUIRE_EQUAL(sources.size(), 1U);
    BOOST_CHECK(!sources[0].contains("expr_trace_"));
    BOOST_CHECK(!sources[0].contains("_traced("));
    BOOST_CHECK(sources[0].contains("expr_probe_operation(context,"));
    BOOST_CHECK(!std::ranges::any_of(symbols, [](const auto& symbol) {
        return symbol.starts_with("expr_trace_") || symbol.ends_with("_traced");
    }));

    symbols.clear();
    const Calculator traced(rules, {.trace = true});
    BOOST_REQUIRE_EQUAL(sources.size(), 2U);
    BOOST_CHECK(sources[1].contains("expr_trace_rule(context,"));
    BOOST_CHECK(sources[1].contains("expr_trace_operation(context,"));
    BOOST_CHECK(sources[1].contains("expr_probe_operation_traced(context,"));
    BOOST_CHECK(std::ranges::find(symbols, "expr_trace_rule") != symbols.end());
    BOOST_CHECK(std::ranges::find(symbols, "expr_utc_field_traced") != symbols.end());
}

BOOST_AUTO_TEST_CASE(concurrent_batches_with_separate_contexts_are_independent)
{
    const Calculator calculator({{"x", "p.x"}, {"y", "p.y"}});
    const UserParams first{{"p", glz::generic_i64::object_t{{"x", 1}, {"y", 0}}}};
    const UserParams second{{"p", glz::generic_i64::object_t{{"x", 0}, {"y", 1}}}};
    std::barrier start(2);
    auto firstBatch = std::async(std::launch::async, [&] {
        EvaluationContext context;
        start.arrive_and_wait();
        return calculator.process(first, context);
    });
    EvaluationContext context;
    start.arrive_and_wait();
    const auto secondMatches = calculator.process(second, context);
    const auto firstMatches = firstBatch.get();

    BOOST_REQUIRE_EQUAL(firstMatches.size(), 1U);
    BOOST_REQUIRE_EQUAL(secondMatches.size(), 1U);
    BOOST_CHECK_EQUAL(firstMatches[0], "x");
    BOOST_CHECK_EQUAL(secondMatches[0], "y");
}

BOOST_AUTO_TEST_CASE(invalid_rule_fails_the_entire_load_with_a_named_diagnostic)
{
    const std::map<std::string, std::string> rules{
        {"a valid rule", "1"}, {"b invalid rule", "1 2"}, {"z valid rule", "0"},
    };
    BOOST_CHECK_EXCEPTION(Calculator{rules}, LoadError, [](const LoadError& error) {
        const std::string_view diagnostic(error.what());
        return diagnostic.contains("b invalid rule") &&
            diagnostic.contains("expected end of input at byte 2");
    });
}

BOOST_AUTO_TEST_CASE(load_error_preserves_a_rule_name_with_an_embedded_nul)
{
    using namespace std::string_literals;
    const auto name = "invalid\0rule"s;
    const std::map<std::string, std::string> rules{{name, "1 2"}};

    BOOST_CHECK_EXCEPTION(Calculator{rules}, LoadError, [&name](const LoadError& error) {
        const std::string_view message(error.what());
        return error.ruleName() == name &&
            error.diagnostic() == "expected end of input at byte 2" &&
            message.contains("'invalid\\0rule':") &&
            message.contains(error.diagnostic());
    });
}

BOOST_AUTO_TEST_CASE(repeated_batches_do_not_recompile)
{
    const auto beforeLoad = compileCalls;
    const Calculator calculator({{"z", "1"}, {"a", "-1"}, {"m", "0"}});
    const auto afterLoad = compileCalls;
    BOOST_REQUIRE_EQUAL(afterLoad - beforeLoad, 3);

    for (int batch = 0; batch < 10; ++batch) {
        BOOST_TEST_CONTEXT("batch " << batch) {
            BOOST_CHECK_EQUAL(calculator.process({}).size(), 2U);
            BOOST_CHECK_EQUAL(compileCalls, afterLoad);
        }
    }
}

BOOST_AUTO_TEST_CASE(emits_dense_parameter_slots_shared_across_rules_by_read_kind)
{
    std::vector<std::string> sources;
    const CaptureLoad capture(sources);
    const Calculator calculator({
        {"a", R"(p.other == 2 and p.x == 1 and p.x > 1.5)"},
        {"b", R"(p.x == 1 and p.other == "2.000000" and p.x == "1.750000")"},
        {"c", R"(double(p.x) > 1 and p.x != "different")"},
    });
    BOOST_REQUIRE_EQUAL(sources.size(), 3U);
    BOOST_CHECK(sources[0].contains(R"(expr_read_integer_slot(context, 0, "p.other"))"));
    BOOST_CHECK(sources[0].contains(R"(expr_read_integer_slot(context, 1, "p.x"))"));
    BOOST_CHECK(sources[1].contains(R"(expr_read_integer_slot(context, 1, "p.x"))"));
    BOOST_CHECK(sources[0].contains(R"(expr_read_double_slot(context, 0, "p.x"))"));
    BOOST_CHECK(sources[2].contains(R"(expr_read_double_slot(context, 0, "p.x"))"));
    BOOST_CHECK(sources[1].contains(R"(expr_read_string_slot(context, 0, "p.other"))"));
    BOOST_CHECK(sources[1].contains(R"(expr_read_string_slot(context, 1, "p.x"))"));
    BOOST_CHECK(sources[2].contains(R"(expr_read_string_slot(context, 1, "p.x"))"));

    const UserParams params{{"p", {{"x", 1.75}, {"other", 2}}}};
    const std::vector<std::string_view> expected{"a", "b", "c"};
    BOOST_CHECK(calculator.process(params) == expected);
}

BOOST_AUTO_TEST_CASE(typed_reads_cache_only_reached_values_and_reset_on_the_next_batch)
{
    const std::map<std::string, std::string> rules{
        {"a", R"(length(p.name) > 3)"},
        {"b", R"(p.name == "Alice")"},
        {"c", R"(0 and p.missing == "unreached")"},
    };
    const auto calculator = Expr::detail::CalculatorAccess::loadWithTypedReadCounters(rules);
    EvaluationContext context;
    const UserParams first{{"p", {{"name", "Alice"}}}};
    const UserParams second{{"p", {{"name", 42}}}};
    const std::vector<std::string_view> expectedFirst{"a", "b"};
    const std::vector<std::string_view> expectedSecond{"a"};

    BOOST_CHECK(calculator.process(first, context) == expectedFirst);
    const auto firstReads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(firstReads.hits, 1U);
    BOOST_CHECK_EQUAL(firstReads.misses, 1U);
    BOOST_CHECK_EQUAL(firstReads.lookups, 1U);

    BOOST_CHECK(calculator.process(second, context) == expectedSecond);
    const auto secondReads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(secondReads.hits, 1U);
    BOOST_CHECK_EQUAL(secondReads.misses, 1U);
    BOOST_CHECK_EQUAL(secondReads.lookups, 1U);

    const Calculator uncounted(rules);
    BOOST_CHECK(uncounted.process(first, context) == expectedFirst);
    const auto defaultReads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(defaultReads.hits, 0U);
    BOOST_CHECK_EQUAL(defaultReads.misses, 0U);
    BOOST_CHECK_EQUAL(defaultReads.lookups, 0U);
}

BOOST_AUTO_TEST_CASE(typed_read_bypass_uses_direct_lookups_with_the_same_conversions_and_errors)
{
    const std::map<std::string, std::string> rules{
        {"a", "length(p.name) > 3"}, {"b", R"(p.name == "12.000000")"},
    };
    std::vector<std::string> sources;
    const CaptureLoad capture(sources);
    const auto enabled = Expr::detail::CalculatorAccess::load(rules, {.cacheOperations = false, .countTypedReads = true});
    const auto bypassed = Expr::detail::CalculatorAccess::load(rules,
        {.cacheTypedReads = false, .cacheOperations = false, .countTypedReads = true});
    BOOST_REQUIRE_EQUAL(sources.size(), 4U);
    BOOST_CHECK(sources[0].contains("expr_read_string_slot_counted(context,"));
    BOOST_CHECK(sources[2].contains("expr_read_string_counted(context,"));
    BOOST_CHECK(!sources[2].contains("expr_read_string_slot_counted(context,"));

    const UserParams params{{"p", {{"name", 12}}}};
    const std::vector<std::string_view> expected{"a", "b"};
    EvaluationContext enabledContext;
    EvaluationContext bypassedContext;
    BOOST_CHECK(enabled.process(params, enabledContext) == expected);
    BOOST_CHECK(bypassed.process(params, bypassedContext) == expected);
    const auto cached = Expr::detail::ContextAccess::typedReads(enabledContext);
    const auto direct = Expr::detail::ContextAccess::typedReads(bypassedContext);
    BOOST_CHECK_EQUAL(cached.lookups, 1U);
    BOOST_CHECK_EQUAL(cached.hits, 1U);
    BOOST_CHECK_EQUAL(cached.misses, 1U);
    BOOST_CHECK_EQUAL(direct.lookups, 2U);
    BOOST_CHECK_EQUAL(direct.hits, 0U);
    BOOST_CHECK_EQUAL(direct.misses, 0U);
    BOOST_CHECK_EQUAL(enabledContext.operationCacheCounts().misses, 0U);
    BOOST_CHECK_EQUAL(bypassedContext.operationCacheCounts().misses, 0U);

    const auto failsFirst = [](const EvaluationError& error) {
        return error.ruleName() == "a" && error.diagnostic().contains("p.name");
    };
    BOOST_CHECK_EXCEPTION(enabled.process({}, enabledContext), EvaluationError, failsFirst);
    BOOST_CHECK_EXCEPTION(bypassed.process({}, bypassedContext), EvaluationError, failsFirst);
    BOOST_CHECK_EQUAL(enabledContext.diagnostic(), bypassedContext.diagnostic());
}

BOOST_AUTO_TEST_CASE(cache_modes_preserve_matches_first_failure_and_the_helper_cache_policy)
{
    const std::map<std::string, std::string> rules{
        {"a", R"(substr(p.name,0,2) == "Al")"},
        {"b", R"(substr(p.name,0,2) != "zz")"},
        {"c", "length(p.name) > 3"},
        {"d", "length(p.name) > 3"},
        {"e", "p.fail == 0 or length(p.missing) > length(p.later)"},
    };
    const UserParams valid{{"p", {{"name", "Alice"}, {"fail", 0}}}};
    const UserParams invalid{{"p", {{"name", "Alice"}, {"fail", 1}}}};
    const std::vector<std::string_view> expected{"a", "b", "c", "d", "e"};
    const Calculator baseline(rules);
    EvaluationContext reference;
    BOOST_REQUIRE_THROW(baseline.process(invalid, reference), EvaluationError);

    for (bool traced : {false, true}) {
        for (bool typed : {true, false}) {
            for (bool operations : {true, false}) {
                BOOST_TEST_CONTEXT("trace=" << traced << " typed=" << typed << " operations=" << operations) {
                    std::vector<std::string> sources;
                    const CaptureLoad capture(sources);
                    const auto calculator = Expr::detail::CalculatorAccess::load(rules,
                        {.cacheTypedReads = typed, .cacheOperations = operations}, {.trace = traced});
                    if (!operations) {
                        for (const auto& source : sources) {
                            const auto entry = source.find("int64_t expr_entry(void* context)");
                            BOOST_REQUIRE(entry != std::string::npos);
                            const auto body = std::string_view(source).substr(entry);
                            BOOST_CHECK(!body.contains("expr_probe_operation"));
                            BOOST_CHECK(!body.contains("expr_store_operation"));
                        }
                    }
                    EvaluationContext context;
                    BOOST_CHECK(calculator.process(valid, context) == expected);
                    BOOST_CHECK_EQUAL(Expr::detail::ContextAccess::substringCacheSize(context), 1U);
                    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, operations ? 3U : 0U);
                    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, operations ? 1U : 0U);
                    BOOST_CHECK_EXCEPTION(calculator.process(invalid, context), EvaluationError,
                        [](const EvaluationError& error) { return error.ruleName() == "e"; });
                    BOOST_CHECK_EQUAL(context.diagnostic(), reference.diagnostic());
                    BOOST_CHECK(context.diagnostic().contains("p.missing"));
                    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, operations ? 4U : 0U);
                    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, operations ? 1U : 0U);
                }
            }
        }
    }
}

BOOST_AUTO_TEST_CASE(failed_typed_read_can_be_retried_without_resetting_the_slot)
{
    Expr::detail::TypedLayout layout;
    const auto program = Expr::detail::compileExpression("p.value", layout, true /* countTypedReads */);
    EvaluationContext context;
    Expr::detail::ContextAccess::prepare(context, layout.sizes());
    UserParams params{{"p", glz::generic_i64::object_t{}}};
    BOOST_CHECK_EXCEPTION(program(context, "typed", &params), EvaluationError,
        [](const EvaluationError& error) { return error.diagnostic().contains("missing key"); });
    params["p"]["value"] = 17;
    BOOST_CHECK_EQUAL(program(context, "typed", &params), 17);
    BOOST_CHECK_EQUAL(program(context, "typed", &params), 17);
    const auto reads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(reads.hits, 1U);
    BOOST_CHECK_EQUAL(reads.misses, 2U);
    BOOST_CHECK_EQUAL(reads.lookups, 2U);
}

BOOST_AUTO_TEST_CASE(cached_predicates_skip_operand_reads_for_both_true_and_false)
{
    const auto calculator = Expr::detail::CalculatorAccess::loadWithTypedReadCounters({
        {"a", "length(p.name) > 3"},
        {"b", "length(p.name) > 3"},
        {"c", R"(0 and p.missing == "unreached")"},
    });
    EvaluationContext context;
    const UserParams first{{"p", {{"name", "Alice"}}}};
    const UserParams second{{"p", {{"name", "Al"}}}};
    const std::vector<std::string_view> expected{"a", "b"};
    const auto checkCounts = [&] {
        const auto operations = context.operationCacheCounts();
        BOOST_CHECK_EQUAL(operations.hits, 1U);
        BOOST_CHECK_EQUAL(operations.misses, 1U);
        const auto reads = Expr::detail::ContextAccess::typedReads(context);
        BOOST_CHECK_EQUAL(reads.hits, 0U);
        BOOST_CHECK_EQUAL(reads.misses, 1U);
    };
    BOOST_CHECK(calculator.process(first, context) == expected);
    checkCounts();
    BOOST_CHECK(calculator.process(second, context).empty());
    checkCounts();
}

BOOST_AUTO_TEST_CASE(operation_keys_keep_child_order_operators_literals_and_read_kinds_distinct)
{
    const Calculator calculator({
        {"a", "length(p.name) + p.score > 5.5"},
        {"b", "length(p.name) + double(p.score) > 5.5"},
        {"c", "length(p.name) + double(p.score) < 5.5"},
        {"d", "5.5 > length(p.name) + double(p.score)"},
        {"e", "length(p.name) + double(p.score) > 5.7"},
        {"f", "p.score > 0"}, // Plain numeric, not an operation-cache probe.
    });
    const UserParams params{{"p", {{"name", "abcd"}, {"score", 1.75}}}};
    EvaluationContext context;
    const std::vector<std::string_view> expected{"b", "e", "f"};
    BOOST_CHECK(calculator.process(params, context) == expected);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 5U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 0U);
}

BOOST_AUTO_TEST_CASE(cached_comparison_fold_and_like_skip_their_children)
{
    const auto calculator = Expr::detail::CalculatorAccess::loadWithTypedReadCounters({
        {"a", "length(p.name) > 3 < 2"},
        {"b", "length(p.name) > 3 < 2"},
        {"c", R"(like(p.name,"Al%"))"},
        {"d", R"(LIKE(p.name,"Al%"))"},
    });
    const UserParams params{{"p", {{"name", "Alice"}}}};
    EvaluationContext context;
    const std::vector<std::string_view> expected{"a", "b", "c", "d"};
    BOOST_CHECK(calculator.process(params, context) == expected);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 3U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 2U);
    const auto reads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(reads.misses, 1U);
    BOOST_CHECK_EQUAL(reads.hits, 1U);
}

BOOST_AUTO_TEST_CASE(failed_utc_and_like_predicates_are_not_cached)
{
    const struct Case {
        const char* expression;
        const char* diagnostic;
    } cases[] = {
        {"year(p.value) == 2024", "invalid UTC timestamp"},
        {R"(like(p.value,p.pattern,"!"))", "invalid LIKE pattern"},
    };
    const UserParams params{{"p", {{"value", "not a timestamp"}, {"pattern", "x!q"}}}};
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            Expr::detail::TypedLayout layout;
            Expr::detail::OperationRegistry operations;
            const auto program = Expr::detail::compileExpression(test.expression, layout, operations);
            EvaluationContext context;
            Expr::detail::ContextAccess::prepare(context, layout.sizes(), operations.size());
            for (int attempt = 0; attempt < 2; ++attempt) {
                BOOST_CHECK_EXCEPTION(program(context, "predicate", &params), EvaluationError,
                    [&](const EvaluationError& error) { return error.diagnostic().contains(test.diagnostic); });
            }
            BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 2U);
            BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 0U);
        }
    }
}

BOOST_AUTO_TEST_CASE(substring_cache_reuses_only_direct_parameter_slices_in_the_same_batch)
{
    const auto calculator = Expr::detail::CalculatorAccess::loadWithTypedReadCounters({
        {"a", R"(substr(p.name,0,2) == "Al")"},
        {"b", R"(substr((p.name),0,2) != "zz")"},
        {"c", R"(substr(p.name,1,2) == "li")"},
        {"d", R"(substr(p.name,0,1) == "A")"},
        {"e", R"(substr(p.other,0,2) == "Bo")"},
        {"f", R"(substr(1 ? p.name : "unused",0,2) == "Al")"},
    });
    const UserParams first{{"p", {{"name", "Alice"}, {"other", "Bob"}}}};
    const UserParams second{{"p", {{"name", "Eve"}, {"other", "Bob"}}}};
    const std::vector<std::string_view> expectedFirst{"a", "b", "c", "d", "e", "f"};
    const std::vector<std::string_view> expectedSecond{"b", "e"};
    EvaluationContext context;
    BOOST_CHECK(calculator.process(first, context) == expectedFirst);
    BOOST_CHECK_EQUAL(Expr::detail::ContextAccess::substringCacheSize(context), 4U);
    const auto reads = Expr::detail::ContextAccess::typedReads(context);
    BOOST_CHECK_EQUAL(reads.misses, 2U);
    BOOST_CHECK_EQUAL(reads.hits, 3U); // New ranges and the computed argument only.
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 0U);

    BOOST_CHECK(calculator.process(second, context) == expectedSecond);
    BOOST_CHECK_EQUAL(Expr::detail::ContextAccess::substringCacheSize(context), 4U);

    BOOST_CHECK_THROW(calculator.process({}, context), EvaluationError);
    BOOST_CHECK_EQUAL(Expr::detail::ContextAccess::substringCacheSize(context), 0U);
}

BOOST_AUTO_TEST_CASE(repeated_batches_borrow_the_same_owned_rule_name)
{
    std::map<std::string, std::string> rules{{"rule with spaces", "1"}};
    const Calculator calculator(rules);
    rules.clear();

    const auto first = calculator.process({});
    const auto second = calculator.process({});

    BOOST_REQUIRE_EQUAL(first.size(), 1U);
    BOOST_REQUIRE_EQUAL(second.size(), 1U);
    BOOST_CHECK_EQUAL(first[0], "rule with spaces");
    BOOST_CHECK_EQUAL(second[0], first[0]);
    BOOST_CHECK(second[0].data() == first[0].data());
}
