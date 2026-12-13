#define BOOST_TEST_MODULE ExprGroupingTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <cstddef>
#include <string>

namespace {

// Publicly documented limit; keep the inputs small and deterministic.
constexpr std::size_t groupingLimit = 64;

} // namespace

BOOST_AUTO_TEST_CASE(grouping_overrides_precedence_and_associativity)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"7 - (2 - 1)", 6},
        {"((1 < 2) + 3) == (4)", 1},
        {"(7)", 7},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "grouped"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(accepts_balanced_grouping_at_the_nesting_limit)
{
    const auto expression = std::string(groupingLimit, '(') + "1" + std::string(groupingLimit, ')');
    const Expr::Calculator calculator(std::map<std::string, std::string>{{"grouped", expression}});
    const auto matches = calculator.process({});
    BOOST_REQUIRE_EQUAL(matches.size(), 1U);
    BOOST_CHECK_EQUAL(matches.front(), "grouped");
}

BOOST_AUTO_TEST_CASE(rejects_deeply_unbalanced_grouping_during_loading)
{
    const auto expression = std::string(groupingLimit + 1, '(') + "1";
    BOOST_CHECK_EXCEPTION(
        Expr::Calculator(std::map<std::string, std::string>{{"too deeply grouped", expression}}), Expr::LoadError,
        [](const Expr::LoadError& error) {
            return error.ruleName() == "too deeply grouped"
                && error.diagnostic().contains("grouping nesting limit of 64 exceeded at byte 64");
        });
}

BOOST_AUTO_TEST_CASE(negation_binds_below_comparisons_and_normalizes_numbers)
{
    const struct Case {
        std::string_view expression;
        std::int64_t expected;
    } cases[] = {
        {"not 2 == 1", 1},
        {"(not 2) == 1", 0},
        {"!2 != 1", 0},
        {"!2 > 1", 0},
        {"!2 - 2", 1},
        {"!!-7", 1},
        {"not !0", 0},
        {"not (!not 0)", 1},
    };
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "negated"), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(negation_evaluates_its_grouped_operand_in_source_order)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{{"ordered", "!!(p.left + p.right)"}});
    Expr::UserParams params;
    BOOST_CHECK_EXCEPTION(calculator.process(params), Expr::EvaluationError,
        [](const Expr::EvaluationError& error) {
            return error.ruleName() == "ordered" && error.diagnostic().contains("p.left");
        });
    params["p"]["left"] = -3;
    params["p"]["right"] = 2;
    const auto matches = calculator.process(params);
    BOOST_REQUIRE_EQUAL(matches.size(), 1U);
    BOOST_CHECK_EQUAL(matches.front(), "ordered");
}

BOOST_AUTO_TEST_CASE(rejects_malformed_grouping_and_negation_during_loading)
{
    const struct Case {
        const char* expression;
        std::string_view diagnostic;
    } cases[] = {
        {"(1", "expected ')' at byte 2"},
        {"1)", "expected end of input at byte 1"},
        {"()", "at byte 1"},
        {"1 == !0", "at byte 5"},
        {"not", "at byte 3"},
        {"-(1)", "at byte 1"},
        {"(1) 2", "expected end of input at byte 4"},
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
