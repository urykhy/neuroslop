#define BOOST_TEST_MODULE ExprConditionalTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <cstddef>
#include <string>

BOOST_AUTO_TEST_CASE(conditionals_associate_right_and_bind_below_logic)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"1 ? 0 : 1 ? 2 : 3", 0},
        {"0 ? 0 : 1 ? 2 : 3", 2},
        {"0 or 2 and 3 ? 7 : 9", 7},
        {"(1 ? 0 : 1) ? 2 : 3", 3},
        {"1 ? 0 ? 2 : 3 : 4", 3},
        {"-1 ? -9223372036854775808 : 0", INT64_MIN},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "conditional"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(skips_unselected_branches_including_their_statements)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"1 ? 7 : p.missing", 7},
        {"0 ? p.missing + (0 + 1) : 2 + 7", 9},
        {"1 ? 7 - 2 : (p.missing or 1) ? 2 : 3", 5},
        {"1 or (p.missing ? p.left : p.right)", 1},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "lazy"), test.expected);
            BOOST_CHECK(context.diagnostic().empty());
        }
    }
}

BOOST_AUTO_TEST_CASE(reports_errors_from_the_condition_or_selected_branch)
{
    const struct Case {
        const char* expression;
        std::string_view missing;
    } cases[] = {
        {"0 ? 7 : p.missing", "p.missing"},
        {"1 ? p.left : p.right", "p.left"},
        {"p.condition ? p.left : p.right", "p.condition"},
    };
    Expr::UserParams params;
    params["p"]["present"] = 1;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"required", test.expression}});
            BOOST_CHECK_EXCEPTION(calculator.process(params), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) {
                    return error.ruleName() == "required" && error.diagnostic().contains(test.missing);
                });
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_malformed_conditionals_at_load_even_in_unselected_branches)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"1 ? : 3", "expected integer digits at byte 4"},
        {"1 ? 2", "expected ':' at byte 5"},
        {"1 ? 2 :", "expected integer digits at byte 7"},
        {"1 ? 2 : 0 ? 3", "expected ':' at byte 13"},
        {"1 ? 2 : 3 : 4", "expected end of input at byte 10"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"syntax", test.expression}}), Expr::LoadError,
                [&](const Expr::LoadError& error) {
                    return error.ruleName() == "syntax" && error.diagnostic().contains(test.diagnostic);
                });
        }
    }
}

BOOST_AUTO_TEST_CASE(infers_string_branches_and_only_evaluates_the_chosen_branch)
{
    const std::string_view expressions[] = {
        R"((1 ? "yes" : p.missing) == "yes")",
        R"((0 ? p.missing : (p.answer)) == "yes")",
        R"((0 ? "no" : p.answer) == p.expected)",
        R"((1 ? p.answer : "no") == "yes")",
        R"("yes" == (0 ? p.missing : p.answer))",
        R"((1 ? (p.choose ? p.missing : p.answer) : p.other) == "yes")",
        R"((1 ? (0 ? p.missing : p.answer) : "no") == "yes")",
        R"((1 ? "" : p.missing) or p.other)",
    };
    const Expr::UserParams params{{"p", {{"answer", "yes"}, {"expected", "yes"}, {"choose", 0}}}};
    Expr::EvaluationContext context;
    for (const auto expression : expressions) {
        BOOST_TEST_CONTEXT(expression) {
            const auto program = Expr::detail::compileExpression(expression);
            BOOST_CHECK_EQUAL(program(context, "string branch", &params), 1);
            BOOST_CHECK(context.diagnostic().empty());
        }
    }
}

BOOST_AUTO_TEST_CASE(reports_an_invalid_selected_string_read)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"selected", R"((0 ? "yes" : p.missing) == "yes")"},
    });
    const Expr::UserParams params{{"p", {{"answer", "yes"}}}};
    BOOST_CHECK_EXCEPTION(calculator.process(params), Expr::EvaluationError,
        [](const Expr::EvaluationError& error) {
            return error.ruleName() == "selected" && error.diagnostic().contains("p.missing");
        });
}

BOOST_AUTO_TEST_CASE(rejects_invalid_string_conditionals_at_load)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {R"((1 ? "yes" : 0) == "yes")", "conditional branches"},
        {R"((1 ? "yes" : double(p.x)) == "yes")", "conditional branches"},
        {R"((1 ? p.answer : (p.x + (0 + 1))) == "yes")", "comparison"},
        {R"((1 ? "yes" : "no") ? 1 : 0)", "condition must be numeric"},
        {R"(1 ? "yes" : "no")", "string-valued rule result"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"invalid", test.expression}}), Expr::LoadError,
                [&](const Expr::LoadError& error) {
                    return error.ruleName() == "invalid" && error.diagnostic().contains(test.diagnostic);
                });
        }
    }
}

BOOST_AUTO_TEST_CASE(bounds_nested_conditionals)
{
    constexpr std::size_t nestingLimit = 64;
    std::string expression;
    for (std::size_t depth = 0; depth < nestingLimit; ++depth) {
        expression += "0?1:";
    }
    const auto program = Expr::detail::compileExpression(expression + "7");
    Expr::EvaluationContext context;
    BOOST_CHECK_EQUAL(program(context, "nested"), 7);

    BOOST_CHECK_EXCEPTION(
        Expr::Calculator(std::map<std::string, std::string>{{"nested", "(" + expression + "7)"}}), Expr::LoadError,
        [](const Expr::LoadError& error) {
            return error.ruleName() == "nested"
                && error.diagnostic().contains("conditional nesting limit of 64 exceeded");
        });
}
