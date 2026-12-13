#define BOOST_TEST_MODULE ExprTccProgramTest
#include <boost/test/unit_test.hpp>

#include "evaluation.hpp"
#include "tcc_program.hpp"

namespace {

using Expr::EvaluationContext;
using Expr::EvaluationError;
using Expr::detail::runtimeDeclarations;
using Expr::detail::TccLoadError;
using Expr::detail::TccProgram;

constexpr auto constantSource = R"c(
    #include <stdint.h>
    int64_t entry(void* context) { return 42; }
)c";

} // namespace

BOOST_AUTO_TEST_CASE(calls_the_same_relocated_entry_twice)
{
    const TccProgram program(constantSource, "entry");
    EvaluationContext context;
    BOOST_CHECK_EQUAL(program(context, "constant"), 42);
    BOOST_CHECK_EQUAL(program(context, "constant"), 42);
}

BOOST_AUTO_TEST_CASE(helper_failure_preserves_the_first_diagnostic_and_allows_context_reuse)
{
    const auto source = std::string(runtimeDeclarations()) + R"c(
        static int consumed_fallbacks;
        int64_t entry(void* context) {
            if (consumed_fallbacks) return 7;
            int64_t left = expr_fail(context, "left operand failed");
            int64_t right = expr_fail(context, "right operand failed");
            consumed_fallbacks = (left == 0 && right == 0);
            return left + right;
        }
    )c";
    const TccProgram failingRule(source.c_str(), "entry");
    const TccProgram nextRule(constantSource, "entry");
    EvaluationContext context;

    BOOST_CHECK_EXCEPTION(failingRule(context, "failing rule"), EvaluationError,
        [](const EvaluationError& error) {
            return error.ruleName() == "failing rule" &&
                error.diagnostic() == "left operand failed" &&
                std::string_view(error.what()).contains("failing rule");
        });
    BOOST_CHECK_EQUAL(context.diagnostic(), "left operand failed");

    BOOST_CHECK_EQUAL(nextRule(context, "next rule"), 42);
    BOOST_CHECK(context.diagnostic().empty());
    // The native frame must have consumed both fallbacks before the host threw.
    BOOST_CHECK_EQUAL(failingRule(context, "retried rule"), 7);
}

BOOST_AUTO_TEST_CASE(rejects_invalid_c_at_compilation)
{
    BOOST_CHECK_EXCEPTION(TccProgram("int invalid = ;", "entry"), TccLoadError,
        [](const TccLoadError& error) {
            const std::string_view diagnostic(error.what());
            return diagnostic.starts_with("TCC compilation failed:") &&
                diagnostic.contains("error:");
        });
}

BOOST_AUTO_TEST_CASE(operation_cache_distinguishes_false_from_a_miss_and_ignores_failed_stores)
{
    const auto source = std::string(runtimeDeclarations()) + R"c(
        int64_t seed(void* context) {
            int64_t cold = expr_probe_operation(context, 0);
            expr_store_operation(context, 0, 0);
            expr_store_operation(context, 1, 1);
            return cold;
        }
        int64_t fail(void* context) {
            expr_fail(context, "failed operation");
            expr_store_operation(context, 0, 1);
            expr_store_operation(context, 2, 1);
            return 0;
        }
        int64_t check(void* context) {
            int64_t first = expr_probe_operation(context, 0);
            int64_t second = expr_probe_operation(context, 1);
            int64_t third = expr_probe_operation(context, 2);
            return 100 * (first + 1) + 10 * (second + 1) + (third + 1);
        }
    )c";
    const TccProgram seed(source.c_str(), "seed");
    const TccProgram fail(source.c_str(), "fail");
    const TccProgram check(source.c_str(), "check");
    EvaluationContext context;
    Expr::detail::ContextAccess::prepare(context, {}, 3);

    BOOST_CHECK_EQUAL(seed(context, "seed"), -1);
    BOOST_CHECK_THROW(fail(context, "fail"), EvaluationError);
    BOOST_CHECK_EQUAL(check(context, "check"), 120); // false, true, miss
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 2U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 2U);

    Expr::detail::ContextAccess::prepare(context, {}, 3);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 0U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 0U);
    BOOST_CHECK_EQUAL(check(context, "check"), 0); // all misses
    BOOST_CHECK_EQUAL(context.operationCacheCounts().misses, 3U);
    BOOST_CHECK_EQUAL(context.operationCacheCounts().hits, 0U);
}

BOOST_AUTO_TEST_CASE(utc_parse_cache_owns_text_and_derives_epoch_lazily)
{
    Expr::detail::UtcCache cache;
    std::string input = "1970-01-01 00:00:00";
    auto* entry = cache.parse(input);
    BOOST_REQUIRE(entry != nullptr);
    input[0] = 'x';
    BOOST_CHECK(cache.parse(input) == nullptr);
    BOOST_CHECK_EQUAL(cache.sizes().parsed, 1U);
    BOOST_CHECK(cache.parse("1970-01-01 00:00:00") == entry);
    BOOST_CHECK(!entry->epoch.has_value());
    BOOST_CHECK_EQUAL(entry->epochSeconds(), 0);
    BOOST_REQUIRE(entry->epoch.has_value());
    BOOST_CHECK_EQUAL(*entry->epoch, 0);

    cache.reset();
    BOOST_CHECK_EQUAL(cache.sizes().parsed, 0U);
    const auto* fresh = cache.parse("1970-01-01 00:00:00");
    BOOST_REQUIRE(fresh != nullptr);
    BOOST_CHECK(!fresh->epoch.has_value());
}

BOOST_AUTO_TEST_CASE(utc_helpers_share_formatted_epoch_zero_and_reset_at_batch_start)
{
    const auto source = std::string(runtimeDeclarations()) + R"c(
        int64_t valid(void* context) {
            const char* first = expr_datetime_add(context, "1970-01-01 00:00:00", 0);
            const char* second = expr_datetime_subtract(context, "1970-01-01 00:00:01", 1);
            const char* clock = expr_now(context);
            return first == second && second == clock;
        }
        int64_t invalid(void* context) {
            expr_datetime_add(context, "1900-02-29 12:00:00", 0);
            return 0;
        }
    )c";
    const TccProgram valid(source.c_str(), "valid");
    const TccProgram invalid(source.c_str(), "invalid");
    EvaluationContext context([] { return std::chrono::sys_seconds{}; });
    BOOST_CHECK_EQUAL(valid(context, "same epoch"), 1);
    BOOST_CHECK_EQUAL(valid(context, "same epoch again"), 1);
    const auto counts = Expr::detail::ContextAccess::utcCacheSizes(context);
    BOOST_CHECK_EQUAL(counts.parsed, 2U);
    BOOST_CHECK_EQUAL(counts.formatted, 1U);

    Expr::detail::ContextAccess::prepare(context, {});
    BOOST_CHECK_THROW(invalid(context, "invalid date"), EvaluationError);
    const auto resetCounts = Expr::detail::ContextAccess::utcCacheSizes(context);
    BOOST_CHECK_EQUAL(resetCounts.parsed, 0U);
    BOOST_CHECK_EQUAL(resetCounts.formatted, 0U);
}

BOOST_AUTO_TEST_CASE(rejects_unresolved_reference_at_relocation)
{
    constexpr auto source = R"c(
        #include <stdint.h>
        extern int64_t expr_test_unresolved(void*);
        int64_t entry(void* context) { return expr_test_unresolved(context); }
    )c";
    BOOST_CHECK_EXCEPTION(TccProgram(source, "entry"), TccLoadError,
        [](const TccLoadError& error) {
            const std::string_view diagnostic(error.what());
            return diagnostic.starts_with("TCC relocation failed:") &&
                diagnostic.contains("expr_test_unresolved");
        });
}

BOOST_AUTO_TEST_CASE(rejects_a_missing_entry_symbol_after_relocation)
{
    BOOST_CHECK_EXCEPTION(TccProgram(constantSource, "missing_entry"), TccLoadError,
        [](const TccLoadError& error) {
            return std::string_view(error.what()).contains("entry symbol 'missing_entry' not found");
        });
}
