#define BOOST_TEST_MODULE ExprMixedNumericTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <limits>

namespace {

struct ResultCase {
    std::string_view expression;
    std::int64_t expected;
};

void checkResults(const Expr::UserParams& params, const auto& cases)
{
    Expr::EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.expression) {
            const auto program = Expr::detail::compileExpression(test.expression);
            BOOST_CHECK_EQUAL(program(context, "mixed", &params), test.expected);
        }
    }
}

} // namespace

BOOST_AUTO_TEST_CASE(infers_double_reads_only_for_directly_paired_parameters)
{
    Expr::UserParams params;
    params["p"]["x"] = 1.75;
    params["p"]["y"] = 1.25;
    params["p"]["flag"] = true;
    params["p"]["a.b"] = 2.5;
    params["p"]["large"] = 0x1p63;
    const ResultCase cases[] = {
        {"p.x == 1", 1},
        {"p.x > 1.5", 1},
        {"double(p.x) > 1", 1},
        {"p.x == p.y", 1},
        {"1.5 < (p.x)", 1},
        {"(p.x + (0 + 0)) > 1.5", 0},
        {"p.x + (1.5)", 3},
        {"3.0 - p.x", 1},
        {"0.0 + p.x + p.y", 3},
        {"p.x + p.y + 0.0", 2},
        {"double(p.flag)", 1},
        {"double(p.a.b) == 2.5", 1},
        {"double(p.large) > 9223372036854774784", 1},
    };
    checkResults(params, cases);
}

BOOST_AUTO_TEST_CASE(promotes_mixed_pairs_at_the_binary64_precision_boundary)
{
    Expr::UserParams params;
    params["p"]["n"] = std::int64_t{9007199254740993};
    const ResultCase cases[] = {
        {"p.n != 9007199254740992", 1},
        {"p.n == 9007199254740992.0", 1},
        {"9007199254740993 == 9007199254740992.0", 1},
        {"9007199254740992.0 < 9007199254740993", 0},
        {"9007199254740994 == 9007199254740992.0", 0},
        {"9007199254740993 + 0.0 == 9007199254740992", 1},
        {"9007199254740993 + 0 == 9007199254740992", 0},
        {"double(p.n)", 9007199254740992LL},
        {"2.5 > 2 > 0.5", 1},
        {"2.5 > 2 > 1.5", 0},
    };
    checkResults(params, cases);
}

BOOST_AUTO_TEST_CASE(mixed_conditionals_promote_only_the_selected_branch_and_use_numeric_truth)
{
    Expr::UserParams params;
    params["p"]["x"] = 1.75;
    const ResultCase cases[] = {
        {"(0.5 ? p.x : 2.0) > 1.5", 1},
        {"(0.0 ? 2.0 : p.x) > 1.5", 1},
        {"(1 ? 2 : double(p.missing)) - .5", 1},
        {"(0 ? p.missing : 2.5) == 2.5", 1},
        {"(1 ? 9007199254740993 : .5) == 9007199254740992.0", 1},
        {"not -0.0", 1},
        {"not 5e-324", 0},
        {"0 or .5", 1},
        {"0.0 and double(p.missing)", 0},
        {"-0.5 or double(p.missing)", 1},
    };
    checkResults(params, cases);
}

BOOST_AUTO_TEST_CASE(rejects_non_finite_explicit_reads_at_evaluation)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{{"read", "double(p.x) > 0"}});
    Expr::EvaluationContext context;
    Expr::UserParams params;
    using Limits = std::numeric_limits<double>;
    for (const auto value : {Limits::quiet_NaN(), Limits::infinity(), -Limits::infinity()}) {
        BOOST_TEST_CONTEXT(value) {
            params["p"]["x"] = value;
            BOOST_CHECK_EXCEPTION(calculator.process(params, context), Expr::EvaluationError,
                [](const Expr::EvaluationError& error) {
                    return error.ruleName() == "read" && error.diagnostic().contains("p.x") &&
                        error.diagnostic().contains("non-finite number");
                });
            BOOST_CHECK(context.diagnostic().contains("non-finite number"));
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_non_finite_final_arithmetic_at_evaluation)
{
    const Expr::UserParams params{{"p", {{"x", std::numeric_limits<double>::max()}}}};
    Expr::EvaluationContext context;
    for (const auto* expression : {"1e308 + 1e308", "-1e308 - p.x", "(1e308 + 1e308) - (p.x + 1e308)"}) {
        BOOST_TEST_CONTEXT(expression) {
            const Expr::Calculator calculator(std::map<std::string, std::string>{{"final", expression}});
            BOOST_CHECK_EXCEPTION(calculator.process(params, context), Expr::EvaluationError,
                [](const Expr::EvaluationError& error) {
                    return error.ruleName() == "final" && error.diagnostic() == "non-finite number";
                });
            BOOST_CHECK_EQUAL(context.diagnostic(), "non-finite number");
        }
    }
}

BOOST_AUTO_TEST_CASE(later_double_operands_do_not_change_earlier_integer_operations_or_failures)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{
        {"ordered", "9223372036854775807 + 1 + double(p.missing)"},
    });
    BOOST_CHECK_EXCEPTION(calculator.process({}), Expr::EvaluationError, [](const Expr::EvaluationError& error) {
        return error.ruleName() == "ordered" && error.diagnostic() == "integer addition overflow";
    });
}

BOOST_AUTO_TEST_CASE(rejects_unknown_calls_and_non_parameter_double_arguments_at_load)
{
    for (const auto* expression : {"double()", "double(1)", "double(p.x + 1)", "double(p.x, p.y)", "Double(p.x)"}) {
        BOOST_TEST_CONTEXT(expression) {
            BOOST_CHECK_EXCEPTION(
                Expr::Calculator(std::map<std::string, std::string>{{"call", expression}}), Expr::LoadError,
                [](const Expr::LoadError& error) { return error.ruleName() == "call"; });
        }
    }
}
