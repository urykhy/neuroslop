#define BOOST_TEST_MODULE ExprStringTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <chrono>

#include <limits>

BOOST_AUTO_TEST_CASE(compares_strings_lexicographically_and_infers_parameter_kind)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"eq", R"(p.role == "admin")"},
        {"ge", R"(p.role >= "admin")"},
        {"gt", R"("admin" > (p.a.b))"},
        {"le", R"("admin" <= p.role)"},
        {"lt", R"("a" < "b")"},
        {"lt_chain", R"("a" < "b" < 2)"},
        {"ne", R"(p.role ≠ "Admin")"},
        {"no_match", R"(p.role == "Admin")"},
        {"unsigned_bytes", "\"\x7f\" < \"\x80\""},
    });
    const Expr::UserParams params{{"p", {{"role", "admin"}, {"a.b", "ad"}}}};
    const std::vector<std::string_view> expected{"eq", "ge", "gt", "le", "lt", "lt_chain", "ne", "unsigned_bytes"};
    const auto matches = calculator.process(params);
    BOOST_CHECK_EQUAL_COLLECTIONS(matches.begin(), matches.end(), expected.begin(), expected.end());
}

BOOST_AUTO_TEST_CASE(decodes_and_emits_literal_bytes_without_treating_them_as_c_source)
{
    using namespace std::string_literals;
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"bytes", R"(p.text == "a\"b\\c\t\r\n??/é7")"},
        {"input_nul", R"(p.nul == "x")"},
        {"literal_nul", "\"x\0tail\" == \"x\""s},
    });
    const Expr::UserParams params{{"p", {{"text", "a\"b\\c\t\r\n?" "?/é7"}, {"nul", "x\0suffix"s}}}};
    BOOST_CHECK_EQUAL(calculator.process(params).size(), 3U);
}

BOOST_AUTO_TEST_CASE(conversions_keep_integer_precision_across_reused_batches)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"a", R"(p.high == "9223372036854775807.000000" and p.low == "-9223372036854775808.000000")"},
        {"b", R"(p.large == "9007199254740993.000000" and p.fraction == "-1.750000")"},
        {"c", R"(p.yes == "true" and p.no == "false")"},
        {"d", R"((p.high >= "0" and p.low < "0") == 1)"},
    });
    Expr::EvaluationContext context;
    {
        const Expr::UserParams params{{"p", {
            {"high", std::numeric_limits<std::int64_t>::max()}, {"low", std::numeric_limits<std::int64_t>::min()},
            {"large", std::int64_t{9007199254740993}}, {"fraction", -1.75}, {"yes", true}, {"no", false},
        }}};
        BOOST_CHECK_EQUAL(calculator.process(params, context).size(), 4U);
    }
    const Expr::UserParams changed{{"p", {
        {"high", "00"}, {"low", "-1"}, {"large", "wrong"}, {"fraction", -1.75}, {"yes", false}, {"no", false},
    }}};
    const auto matches = calculator.process(changed, context);
    BOOST_REQUIRE_EQUAL(matches.size(), 1U);
    BOOST_CHECK_EQUAL(matches.front(), "d");
}

BOOST_AUTO_TEST_CASE(converted_strings_stay_valid_across_subsequent_reads)
{
    const auto source = std::string(Expr::detail::runtimeDeclarations()) + R"(
        int64_t test_rule(void* context) {
            const char* first = expr_read_string(context, "p.yes");
            const char* second = expr_read_string(context, "p.no");
            for (int i = 0; i < 128; ++i) {
                expr_read_string(context, "p.large");
            }
            return expr_compare_strings(first, "true") == 0 && expr_compare_strings(second, "false") == 0;
        })";
    const Expr::detail::TccProgram program(source.c_str(), "test_rule");
    Expr::EvaluationContext context;
    const Expr::UserParams params{{"p", {
        {"yes", true}, {"no", false}, {"large", std::int64_t{9007199254740993}},
    }}};
    BOOST_CHECK_EQUAL(program(context, "test_rule", &params), 1);
}

BOOST_AUTO_TEST_CASE(empty_strings_are_true_and_logical_operators_remain_lazy)
{
    Expr::EvaluationContext context;
    const auto negation = Expr::detail::compileExpression(R"(!"")");
    BOOST_CHECK_EQUAL(negation(context, "negation"), 0);
    const auto lazy = Expr::detail::compileExpression(R"("" or p.missing == "x")");
    BOOST_CHECK_EQUAL(lazy(context, "lazy"), 1);
    const auto reached = Expr::detail::compileExpression(R"("" and p.missing == "x")");
    BOOST_CHECK_THROW(reached(context, "reached"), Expr::EvaluationError);
}

BOOST_AUTO_TEST_CASE(rejects_unsupported_string_types_and_malformed_literals_at_load)
{
    struct Case {
        std::string_view expression;
        std::string_view diagnostic;
    };
    const Case cases[] = {
        {R"("a" == 1)", "comparison"},
        {R"(double(p.x) < "a")", "comparison"},
        {R"("a" < "b" < "c")", "comparison"},
        {R"("a" < "b" == "c")", "comparison"},
        {R"("a")", "result"},
        {R"((("a")))", "result"},
        {R"((p.x + (0 + 1)) == "1")", "comparison"},
        {R"(1 + 1.0 + "a")", "arithmetic"},
        {R"(1 - "a")", "arithmetic"},
        {R"(1 ? "a" : 1)", "conditional"},
        {R"("" ? 1 : 0)", "condition"},
        {R"(p.x == "\q")", "escape"},
        {R"(p.x == "a)", "unterminated"},
        {R"(p.x == "a\)", "unterminated"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", std::string(test.expression)}}),
                Expr::LoadError, [&](const Expr::LoadError& error) {
                    return error.ruleName() == "invalid" && error.diagnostic().contains(test.diagnostic);
                });
        }
    }
}

BOOST_AUTO_TEST_CASE(reached_invalid_string_reads_report_the_parameter_and_keep_the_first_diagnostic)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"read", R"((p.x == "") == (q.y == ""))"},
    });
    Expr::EvaluationContext context;
    struct Case {
        Expr::UserParams params;
        std::string_view diagnostic;
    };
    const Case cases[] = {
        {{}, "missing source"},
        {{{"p", 1}}, "source is not an object"},
        {{{"p", {{"other", ""}}}}, "missing key"},
        {{{"p", {{"x", nullptr}}}}, "expected a string, boolean, or number"},
        {{{"p", {{"x", std::numeric_limits<double>::infinity()}}}}, "non-finite number"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.diagnostic) {
            BOOST_CHECK_EXCEPTION(calculator.process(test.params, context), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) {
                    return error.ruleName() == "read" && error.diagnostic().contains("p.x") &&
                        error.diagnostic().contains(test.diagnostic);
                });
            BOOST_CHECK(context.diagnostic().contains("p.x"));
        }
    }
    const Expr::UserParams valid{{"p", {{"x", ""}}}, {"q", {{"y", ""}}}};
    BOOST_CHECK_EQUAL(calculator.process(valid, context).size(), 1U);
    BOOST_CHECK(context.diagnostic().empty());
}

BOOST_AUTO_TEST_CASE(length_and_substr_use_byte_offsets_and_clamp_at_the_end)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"byte_offset", R"(substr("éx",2,1) == "x")"},
        {"clamped", R"(substr("hello",1,9223372036854775807) == "ello")"},
        {"empty_length", R"(substr("x",0,0) == "")"},
        {"escaped_length", R"(length("a\"b") == 3)"},
        {"nested", R"(substr(substr(p.text,1,4),1,2) == substr("xcc",1,2))"},
        {"past_end", R"(substr("x",9223372036854775807,1) == "")"},
        {"typed_lazy", R"(length(0 ? p.missing : p.text) == 6)"},
        {"utf8_length", R"(length("é") == 2)"},
    });
    const std::vector<std::string_view> expected{
        "byte_offset", "clamped", "empty_length", "escaped_length", "nested", "past_end", "typed_lazy", "utf8_length",
    };
    Expr::EvaluationContext context;
    const Expr::UserParams first{{"p", {{"text", "abccde"}}}};
    BOOST_CHECK(calculator.process(first, context) == expected);

    const Expr::UserParams second{{"p", {{"text", "x"}}}};
    const std::vector<std::string_view> changed{
        "byte_offset", "clamped", "empty_length", "escaped_length", "past_end", "utf8_length",
    };
    BOOST_CHECK(calculator.process(second, context) == changed);
}

BOOST_AUTO_TEST_CASE(rejects_invalid_length_and_substr_calls_at_load)
{
    const char* expressions[] = {
        R"(length(3))",
        R"(length("x",0))",
        R"(substr("x",0.5,1) == "x")",
        R"(substr("x",0,-1) == "x")",
        R"(substr("x",p.offset,1) == "x")",
        R"(substr("x",0,1 + 0) == "x")",
        R"(substr("x",0,9223372036854775808) == "x")",
        R"(substr("x",0) == "x")",
    };
    for (const auto* expression : expressions) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_THROW(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", expression}}), Expr::LoadError);
        }
    }
}

BOOST_AUTO_TEST_CASE(like_matches_the_entire_string_case_sensitively_by_code_point)
{
    const struct Case {
        const char* expression;
        int expected;
    } cases[] = {
        {R"(like("é","_"))", 1},
        {R"(LIKE("😀á","__"))", 1},
        {R"(like(substr("é",1,1),"_"))", 1},
        {R"(like(p.malformed,"__"))", 1},
        {R"(like("é","__"))", 0},
        {R"(like("ab","a%"))", 1},
        {R"(like("Ab","a%"))", 0},
        {R"(like("ab","a"))", 0},
        {R"(like("","%%"))", 1},
        {R"(like("abcbcxyz","%bc%_xyz"))", 1},
        {R"(like("a%b","a!%b","!"))", 1},
        {R"(like("a_b","a§_b","§"))", 1},
        {R"(like("!","!!","!"))", 1},
        {R"(like("!","!%",""))", 1},
        {R"(1 or like(p.missing,"x!q","!"))", 1},
    };
    const Expr::UserParams params{{"p", {{"malformed", "\xC0\x80"}}}};
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "like", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(like_validates_the_entire_pattern_and_evaluates_arguments_in_order)
{
    const struct Case {
        const char* expression;
        const char* diagnostic;
    } cases[] = {
        {R"(like("no","x!q","!"))", "invalid LIKE pattern escape"},
        {R"(like("no","x!","!"))", "invalid LIKE pattern escape"},
        {R"(like("no","x","!!"))", "one code point"},
        {R"(like(p.value,p.pattern,p.escape))", "p.value"},
        {R"(like("no",p.pattern,p.escape))", "p.pattern"},
    };
    const Expr::UserParams params{{"p", {{"present", "text"}}}};
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"like", test.expression}});
            BOOST_CHECK_EXCEPTION(calculator.process(params), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) { return error.diagnostic().contains(test.diagnostic); });
        }
    }
}

BOOST_AUTO_TEST_CASE(like_rejects_wrong_arity_and_argument_types_at_load)
{
    const char* expressions[] = {R"(like("a"))", R"(like("a",1))", R"(like("a","a","",""))"};
    for (const auto* expression : expressions) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_THROW(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", expression}}), Expr::LoadError);
        }
    }
}

BOOST_AUTO_TEST_CASE(extracts_utc_fields_and_aliases)
{
    const struct Case {
        const char* expression;
        int expected;
    } cases[] = {
        {R"(day_of_month("2024-02-29 12:34:56"))", 29},
        {"year(p.time)", 2000}, {"month(p.time)", 2}, {"day(p.time)", 29},
        {"hour(p.time)", 12}, {"hours(p.time)", 12}, {"minute(p.time)", 34}, {"minutes(p.time)", 34},
        {"second(p.time)", 56}, {"seconds(p.time)", 56},
        {R"(day("0000-02-29 00:00:00"))", 29},
        {R"(year("9999-12-31 23:59:59"))", 9999},
        {R"(0 and year("invalid"))", 0},
    };
    const Expr::UserParams params{{"p", {{"time", "2000-02-29 12:34:56"}}}};
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "utc", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(validates_timestamps_only_in_reached_utc_operations)
{
    const Expr::Calculator extraction(std::map<std::string, std::string>{{"utc", "day(p.time)"}});
    const Expr::Calculator comparison(std::map<std::string, std::string>{{"text", R"(p.time != "")"}});
    const char* invalid[] = {
        "1900-02-29 00:00:00", "2024-02-29 24:00:00", "2024-02-29T12:34:56", "2024-04-31 00:00:00",
        "2024-13-01 00:00:00", "2024-01-00 00:00:00", "2024-01-01 00:00:60", "2024-01-01 00:60:00",
        "2024-01-01 00:00:0Z", "2024-1-01 00:00:00", "2024-01-01 00:00:00Z",
    };
    const std::vector<std::string_view> expected{"text"};
    Expr::EvaluationContext context;
    for (const auto* text : invalid) {
        BOOST_TEST_CONTEXT(text) {
            const Expr::UserParams params{{"p", {{"time", text}}}};
            BOOST_CHECK_EXCEPTION(extraction.process(params, context), Expr::EvaluationError,
                [](const Expr::EvaluationError& error) { return error.diagnostic().contains("invalid UTC timestamp"); });
            BOOST_CHECK(comparison.process(params, context) == expected);
            BOOST_CHECK(context.diagnostic().empty());
        }
    }
}

BOOST_AUTO_TEST_CASE(utc_arithmetic_shifts_and_subtracts_with_contextual_inference)
{
    const struct Case {
        const char* expression;
        int expected;
    } cases[] = {
        {R"(datetimeDiff("1970-01-01 00:00:00","1970-01-01 00:00:00"))", 0},
        {R"("1970-01-01 00:00:00" + 1 == "1970-01-01 00:00:01")", 1},
        {R"(p.time + 60 == "2024-03-01 00:00:00")", 1},
        {R"(60 + p.time == "2024-03-01 00:00:00")", 1},
        {"p.time - p.later", -60},
        {R"("2024-03-01 00:00:00" - p.time)", 60},
        {"datetimeDiff(p.later,p.time)", 60},
        {R"("1970-01-01 00:00:00" - 1 == "1969-12-31 23:59:59")", 1},
        {R"("9999-12-31 23:59:58" + 1 == "9999-12-31 23:59:59")", 1},
        {R"("0000-01-01 00:00:01" - 1 == "0000-01-01 00:00:00")", 1},
        {R"(p.time + 60 - 1 - "2024-02-29 23:59:59")", 0},
    };
    const Expr::UserParams params{{"p", {{"time", "2024-02-29 23:59:00"}, {"later", "2024-03-01 00:00:00"}}}};
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "UTC arithmetic", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(utc_arithmetic_rejects_invalid_timestamps_and_out_of_range_shifts)
{
    const struct Case {
        const char* expression;
        const char* diagnostic;
    } cases[] = {
        {R"("9999-12-31 23:59:59" + 1 == "unused")", "out of supported year range"},
        {R"("0000-01-01 00:00:00" - 1 == "unused")", "out of supported year range"},
        {R"("1970-01-01 00:00:00" - -9223372036854775808 == "unused")", "out of supported year range"},
        {R"("1970-01-01 00:00:00" + -9223372036854775808 == "unused")", "out of supported year range"},
        {R"("malformed" + 0 == "unused")", "invalid UTC timestamp"},
        {R"(datetimeDiff("1970-01-01 00:00:00","malformed"))", "invalid UTC timestamp"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"utc", test.expression}});
            BOOST_CHECK_EXCEPTION(calculator.process({}), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) { return error.diagnostic().contains(test.diagnostic); });
        }
    }
}

BOOST_AUTO_TEST_CASE(utc_arithmetic_rejects_incompatible_operand_types_at_load)
{
    const char* expressions[] = {
        R"("1970-01-01 00:00:00" + "1970-01-01 00:00:00" == "unused")",
        R"(1 - "1970-01-01 00:00:00")",
        R"("1970-01-01 00:00:00" - 1.0 == "unused")",
        R"(datetimeDiff("1970-01-01 00:00:00",0))",
    };
    for (const auto* expression : expressions) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_THROW(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", expression}}), Expr::LoadError);
        }
    }
}

BOOST_AUTO_TEST_CASE(utc_clock_is_lazy_and_samples_once_per_batch)
{
    using namespace std::chrono;
    const sys_seconds start = sys_days(year(2024) / 2 / 29) + hours(12) + minutes(34) + seconds(56);
    int reads = 0;
    Expr::EvaluationContext context([&] { return start + seconds(reads++); });
    const Expr::Calculator skipped(std::map<std::string, std::string>{
        {"or", R"(1 or length(now()))"},
        {"ternary", R"(0 ? length(current_datetime) : 1)"},
    });
    const std::vector<std::string_view> skippedMatches{"or", "ternary"};
    BOOST_CHECK(skipped.process({}, context) == skippedMatches);
    BOOST_CHECK_EQUAL(reads, 0);

    const Expr::Calculator clockRules(std::map<std::string, std::string>{
        {"coherent", "current_datetime == now() and current_datetime() == now"},
        {"first", R"(substr(now(),17,2) == "56")"},
        {"month_day", R"(substr(now(),5,5) == "02-29")"},
        {"second", R"(substr(now(),17,2) == "57")"},
    });
    const std::vector<std::string_view> firstMatches{"coherent", "first", "month_day"};
    BOOST_CHECK(clockRules.process({}, context) == firstMatches);
    BOOST_CHECK_EQUAL(reads, 1);

    const std::vector<std::string_view> secondMatches{"coherent", "month_day", "second"};
    BOOST_CHECK(clockRules.process({}, context) == secondMatches);
    BOOST_CHECK_EQUAL(reads, 2);
}

BOOST_AUTO_TEST_CASE(utc_clock_uses_runtime_errors_for_out_of_range_instants)
{
    using namespace std::chrono;
    const Expr::Calculator calculator(std::map<std::string, std::string>{{"clock", "now() == current_datetime"}});
    int reads = 0;
    Expr::EvaluationContext context([&] {
        ++reads;
        return sys_seconds(sys_days(year(10000) / 1 / 1));
    });
    BOOST_CHECK_EXCEPTION(calculator.process({}, context), Expr::EvaluationError,
        [](const Expr::EvaluationError& error) { return error.diagnostic().contains("out of supported year range"); });
    BOOST_CHECK_EQUAL(reads, 1);
}

BOOST_AUTO_TEST_CASE(utc_field_and_clock_calls_reject_wrong_arity_and_types_at_load)
{
    const struct Case {
        const char* expression;
        const char* diagnostic;
    } cases[] = {
        {"year()", "expected integer digits"},
        {"month(2)", "requires a string argument"},
        {R"(day("2024-01-01 00:00:00", "extra"))", "expected ')'"},
        {"1 or now(0)", "expected ')'"},
        {R"(1 or current_datetime("extra"))", "expected ')'"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", test.expression}}), Expr::LoadError,
                [&](const Expr::LoadError& error) { return error.diagnostic().contains(test.diagnostic); });
        }
    }
}
