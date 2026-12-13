#define BOOST_TEST_MODULE ExprDoubleLiteralTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <limits>

BOOST_AUTO_TEST_CASE(compiles_and_truncates_binary64_literals)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"-1.9", -1},
        {"1e-3", 0},
        {".5", 0},
        {"1.", 1},
        {"(1.2E+3)", 1200},
        {"-0.0", 0},
        {"5e-324", 0},
        {"0.9999999999999999", 0},
        {"9007199254740993.0", 9007199254740992LL},
        {"9223372036854774784.0", 9223372036854774784LL},
        {"-9223372036854775808.0", std::numeric_limits<std::int64_t>::min()},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "literal"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_finite_out_of_int64_range_results_only_at_evaluation)
{
    Expr::EvaluationContext context;
    for (const auto* expression : {"9223372036854775808.0", "-9223372036854777856.0"}) {
        BOOST_TEST_CONTEXT(expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"literal", expression}});
            BOOST_CHECK_EXCEPTION(calculator.process({}, context), Expr::EvaluationError,
                [](const Expr::EvaluationError& error) {
                    return error.ruleName() == "literal" && error.diagnostic().contains("out of int64 range");
                });
            BOOST_CHECK(context.diagnostic().contains("out of int64 range"));
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_malformed_or_overflowing_literals_at_load)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"1e+", "expected exponent digits at byte 3"},
        {"1e999", "double literal out of range at byte 0"},
        {".", "at byte 0"},
        {"+1.0", "at byte 0"},
        {"1.2.3", "expected end of input at byte 3"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"literal", test.expression}}), Expr::LoadError,
                [&](const Expr::LoadError& error) {
                    return error.ruleName() == "literal" && error.diagnostic().contains(test.diagnostic);
                });
        }
    }
}
