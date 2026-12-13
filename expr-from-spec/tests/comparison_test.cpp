#define BOOST_TEST_MODULE ExprComparisonTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

BOOST_AUTO_TEST_CASE(normalizes_all_integer_comparisons_without_losing_precision)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"9007199254740993 ≠ 9007199254740992", 1},
        {"p.n>9007199254740992", 1},
        {"p.n==9007199254740992", 0},
        {"-9223372036854775808<9223372036854775807", 1},
        {"9223372036854775807<-9223372036854775808", 0},
        {"-1<=-1", 1},
        {"0<=-1", 0},
        {"1>=1", 1},
        {"0>=1", 0},
        {"0>1", 0},
        {"2!=3", 1},
        {"2!=2", 0},
        {"2≠2", 0},
    };
    Expr::EvaluationContext context;
    Expr::UserParams params;
    params["p"]["n"] = std::int64_t{9007199254740993};
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "comparison", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(comparison_tiers_bind_and_fold_in_language_order)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"1 + 2 == 3", 1},
        {"1 < 2 == 1", 1},
        {"1 + 2 < 4 - 2", 0},
        {"0 == 2 < 1", 1},
        {"3 < 2 < 1", 1},
        {"2 == 2 == 1", 1},
        {"2 != 3 == 1", 1},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "precedence"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(comparisons_evaluate_operands_left_to_right_and_preserve_failures)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"p.left == p.right", "p.left"},
        {"9223372036854775807 + 1 < p.right", "addition overflow"},
        {"0 < p.right", "p.right"},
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

BOOST_AUTO_TEST_CASE(rejects_malformed_comparisons_during_loading)
{
    for (const auto* expression : {"1 = 2", "1 ! 2", "1 < = 2", "1 === 2", "1 <=", "≠ 2", "1 == 1 2"}) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_THROW(
                Expr::Calculator(std::map<std::string, std::string>{{"syntax", expression}}), Expr::LoadError);
        }
    }
}
