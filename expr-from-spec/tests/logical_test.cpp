#define BOOST_TEST_MODULE ExprLogicalTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

BOOST_AUTO_TEST_CASE(skips_entire_unneeded_right_operands)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"0 and p.missing", 0},
        {"1 or p.missing", 1},
        {"0&&(p.missing + (0 + 1) == 2)", 0},
        {"-7||(0 and 1 or p.missing)", 1},
        {"0 and p.missing && p.other", 0},
        {"1 or p.missing || p.other", 1},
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

BOOST_AUTO_TEST_CASE(evaluates_needed_operands_in_source_order)
{
    const struct Case {
        const char* expression;
        std::string_view missing;
    } cases[] = {
        {"1 and p.missing", "p.missing"},
        {"0||p.missing", "p.missing"},
        {"p.left && p.right", "p.left"},
        {"p.left or p.right", "p.left"},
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

BOOST_AUTO_TEST_CASE(logical_tiers_preserve_precedence_and_normalize_truth)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"1 or 0 and 0", 1},
        {"(1 or 0) and 0", 0},
        {"not 1 == 1 && 0", 0},
        {"1 && 2 == 1", 0},
        {"2 and -3", 1},
        {"0 or -3", 1},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "precedence"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(logical_rhs_can_nest_to_the_grouping_limit)
{
    constexpr std::size_t groupingLimit = 64;
    std::string expression;
    for (std::size_t depth = 0; depth < groupingLimit; ++depth) {
        expression += "0 or 1 and (";
    }
    expression += "-3";
    expression.append(groupingLimit, ')');

    const auto program = Expr::detail::compileExpression(expression);
    Expr::EvaluationContext context;
    BOOST_CHECK_EQUAL(program(context, "nested logical"), 1);
}

BOOST_AUTO_TEST_CASE(rejects_malformed_logical_expressions_at_load)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"1 & 0", "0x26 at byte 2"},
        {"1 | 0", "0x7C at byte 2"},
        {"1 and", "expected integer digits at byte 5"},
        {"1 || (0 and)", "expected integer digits at byte 11"},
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
