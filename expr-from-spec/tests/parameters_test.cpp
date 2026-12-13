#define BOOST_TEST_MODULE ExprParametersTest
#include <boost/test/unit_test.hpp>

#include "calculator.hpp"
#include "engine.hpp"

#include <limits>
#include <utility>

using Expr::EvaluationContext;
using Expr::EvaluationError;
using Expr::UserParams;
using Expr::detail::compileExpression;

BOOST_AUTO_TEST_CASE(reuses_the_compiled_read_with_different_inputs)
{
    std::string expression = "p.n";
    const auto program = compileExpression(expression);
    expression = "q.n";
    EvaluationContext context;

    UserParams first;
    first["p"]["n"] = 9007199254740993LL;
    BOOST_CHECK_EQUAL(program(context, "rule", &first), 9007199254740993LL);

    UserParams second;
    second["p"]["n"] = -27;
    BOOST_CHECK_EQUAL(program(context, "rule", &second), -27);
    BOOST_CHECK_EXCEPTION(program(context, "rule"), EvaluationError, [](const EvaluationError& error) {
        return error.diagnostic().contains("no parameters bound");
    });
}

BOOST_AUTO_TEST_CASE(splits_only_at_the_first_dot_and_uses_an_empty_key_without_a_dot)
{
    EvaluationContext context;
    UserParams params;
    params["p"]["a.b"] = 42;
    params["p"]["a"]["b"] = 99;
    params["p"][""] = 16;
    params["p.a"]["b"] = 88;

    BOOST_CHECK_EQUAL(compileExpression("p.a.b")(context, "rule", &params), 42);
    BOOST_CHECK_EQUAL(compileExpression("p")(context, "rule", &params), 16);
    BOOST_CHECK_EQUAL(compileExpression("p.")(context, "rule", &params), 16);
}

BOOST_AUTO_TEST_CASE(converts_supported_values_to_int64)
{
    constexpr auto min = std::numeric_limits<std::int64_t>::min();
    constexpr auto max = std::numeric_limits<std::int64_t>::max();
    const struct Case {
        std::string_view label;
        glz::generic_i64 input;
        std::int64_t expected;
    } cases[] = {
        {"boolean true", true, 1},
        {"boolean false", false, 0},
        {"negative fractional double", -1.9, -1},
        {"positive fractional double", 1.9, 1},
        {"signed minimum integer", min, min},
        {"signed maximum integer", max, max},
        {"double at the inclusive lower limit", -0x1p63, min},
        {"double immediately below the upper limit", 0x1.fffffffffffffp62, max - 1023},
    };
    const auto program = compileExpression("p.n");
    EvaluationContext context;
    UserParams params;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.label) {
            params["p"]["n"] = test.input;
            BOOST_CHECK_EQUAL(program(context, "rule", &params), test.expected);
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_bad_reads_during_native_evaluation)
{
    const auto input = [](glz::generic_i64 value) {
        UserParams params;
        params["p"]["n"] = std::move(value);
        return params;
    };
    const struct Case {
        std::string_view label;
        UserParams params;
        std::string_view reason;
    } cases[] = {
        {"missing source", {}, "missing source"},
        {"missing key", {{"p", glz::generic_i64::object_t{}}}, "missing key"},
        {"non-object source", {{"p", 1}}, "source is not an object"},
        {"numeric string", input("42"), "expected an integer, boolean, or double"},
        {"null", input(nullptr), "expected an integer, boolean, or double"},
        {"array", input(glz::generic_i64::array_t{}), "expected an integer, boolean, or double"},
        {"object", input(glz::generic_i64::object_t{}), "expected an integer, boolean, or double"},
        {"NaN", input(std::numeric_limits<double>::quiet_NaN()), "non-finite number"},
        {"infinity", input(std::numeric_limits<double>::infinity()), "non-finite number"},
        {"double at the exclusive upper limit", input(0x1p63), "out of int64 range"},
        {"double immediately below the lower limit", input(-0x1.0000000000001p63), "out of int64 range"},
    };
    const auto program = compileExpression("p.n");
    EvaluationContext context;
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.label) {
            BOOST_CHECK_EXCEPTION(program(context, "read rule", &test.params), EvaluationError,
                [&](const EvaluationError& error) {
                    return error.ruleName() == "read rule" && error.diagnostic().contains("p.n") &&
                        error.diagnostic().contains(test.reason);
                });
            BOOST_CHECK(context.diagnostic().contains(test.reason));
        }
    }
}

BOOST_AUTO_TEST_CASE(calculator_uses_the_inputs_of_each_public_call)
{
    const Expr::Calculator calculator(std::map<std::string, std::string>{{"read rule", "p.n"}});
    UserParams matching;
    matching["p"]["n"] = 9007199254740993LL;
    const auto matches = calculator.process(matching);
    BOOST_REQUIRE_EQUAL(matches.size(), 1U);
    BOOST_CHECK_EQUAL(matches[0], "read rule");

    UserParams zero;
    zero["p"]["n"] = 0;
    BOOST_CHECK(calculator.process(zero).empty());
    BOOST_CHECK_EXCEPTION(calculator.process({}), EvaluationError, [](const EvaluationError& error) {
        return error.ruleName() == "read rule" && error.diagnostic().contains("missing source");
    });
}
