#define BOOST_TEST_MODULE ExprConstantTest
#include <boost/test/unit_test.hpp>

#include "engine.hpp"
#include "evaluation.hpp"
#include "parser.hpp"

#include <limits>

BOOST_AUTO_TEST_CASE(compiles_integer_expressions_and_returns_exact_results)
{
    struct Case {
        std::string_view expression;
        std::int64_t expected;
    };
    const Case cases[] = {
        {"-9223372036854775808", std::numeric_limits<std::int64_t>::min()},
        {"9223372036854775807", std::numeric_limits<std::int64_t>::max()},
        {"0", 0},
        {"-1", -1},
        {"  0008 ", 8},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT("expression: " << test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "constant"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_trailing_tokens_during_parsing)
{
    BOOST_CHECK_THROW(Expr::detail::compileExpression("1 2"), Expr::detail::ParseError);
}
