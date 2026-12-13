#define BOOST_TEST_MODULE ExprArithmeticTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <limits>

BOOST_AUTO_TEST_CASE(evaluates_integer_arithmetic_exactly_and_left_to_right)
{
    constexpr auto min = std::numeric_limits<std::int64_t>::min();
    constexpr auto max = std::numeric_limits<std::int64_t>::max();
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"7 - 2 - 1", 4},
        {"7-2+1", 6},
        {"7--2", 9},
        {"9007199254740993 + -1", 9007199254740992LL},
        {"9223372036854775806 + 1", max},
        {"-9223372036854775807 + -1", min},
        {"9223372036854775806 - -1", max},
        {"-9223372036854775807 - 1", min},
        {"-9223372036854775808 - -9223372036854775808", 0},
        {"p.n + (0 + 1) - p.m", 2},
        {"p.n-1", 13},
    };
    Expr::EvaluationContext context;
    Expr::UserParams params;
    params["p"]["n"] = 8;
    params["p"]["m"] = 7;
    params["p"]["n-1"] = 13;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "arithmetic", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(reports_integer_overflow_during_evaluation_not_loading)
{
    const struct Case {
        const char* expression;
        std::string_view operation;
    } cases[] = {
        {"9223372036854775807 + 1", "addition"},
        {"-9223372036854775808 + -1", "addition"},
        {"-9223372036854775808 - 1", "subtraction"},
        {"9223372036854775807 - -1", "subtraction"},
        {"0 - -9223372036854775808", "subtraction"},
        {"9223372036854775807 + 1 - 1", "addition"},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"overflow", test.expression}});
            BOOST_CHECK_EXCEPTION(calculator.process({}, context), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) {
                    return error.ruleName() == "overflow" && error.diagnostic().contains("overflow") &&
                        error.diagnostic().contains(test.operation);
                });
            BOOST_CHECK(context.diagnostic().contains("overflow"));
        }
    }
}

BOOST_AUTO_TEST_CASE(retains_the_first_failure_in_operand_order)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"p.left + p.right", "p.left"},
        {"9223372036854775807 + 1 + p.right", "addition overflow"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"ordered", test.expression}});
            BOOST_CHECK_EXCEPTION(calculator.process({}), Expr::EvaluationError,
                [&](const Expr::EvaluationError& error) {
                    return error.ruleName() == "ordered" && error.diagnostic().contains(test.diagnostic);
                });
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_missing_operands_and_unsupported_unary_operators_at_load)
{
    for (const auto* expression : {"1 +", "1 -", "+1", "1++2", "1 - -p.n"}) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_THROW(
                Expr::Calculator(std::map<std::string, std::string>{{"syntax", expression}}), Expr::LoadError);
        }
    }
}
