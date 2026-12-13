#define BOOST_TEST_MODULE ExprParserTest
#include <boost/test/unit_test.hpp>

#include "parser.hpp"

#include <limits>

namespace {

using Expr::detail::parse;
using Expr::detail::ParseError;

struct Rejection {
    std::string_view label;
    std::string_view source;
    std::string_view diagnostic;
};

void checkRejection(const Rejection& test)
{
    BOOST_TEST_CONTEXT(test.label) {
        BOOST_CHECK_EXCEPTION(parse(test.source), ParseError, [&](const ParseError& error) {
            return std::string_view(error.what()).find(test.diagnostic) != std::string_view::npos;
        });
    }
}

} // namespace

BOOST_AUTO_TEST_CASE(parses_exact_signed_integer_values)
{
    struct Case {
        std::string_view source;
        std::int64_t value;
    };
    const Case cases[] = {
        {"-9223372036854775808", std::numeric_limits<std::int64_t>::min()},
        {"9223372036854775807", std::numeric_limits<std::int64_t>::max()},
        {"9007199254740993", 9007199254740993LL},
        {"  -42 ", -42},
        {"0008", 8},
        {"-0", 0},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT("literal: " << test.source) {
            const auto expression = parse(test.source);
            const auto* literal = std::get_if<Expr::detail::IntegerLiteral>(&expression);
            BOOST_REQUIRE(literal);
            BOOST_CHECK_EQUAL(literal->value, test.value);
        }
    }
}

BOOST_AUTO_TEST_CASE(parses_an_identifier_as_an_integer_parameter)
{
    const auto expression = parse("  _P.a-b2 ");
    const auto* parameter = std::get_if<Expr::detail::Parameter>(&expression);
    BOOST_REQUIRE(parameter);
    BOOST_CHECK_EQUAL(parameter->name, "_P.a-b2");
    BOOST_CHECK(parameter->kind == Expr::detail::ValueKind::Integer);
}

BOOST_AUTO_TEST_CASE(rejects_integer_overflow)
{
    const Rejection cases[] = {
        {"above signed maximum", "9223372036854775808", "out of range at byte 0"},
        {"below signed minimum", " -9223372036854775809", "out of range at byte 1"},
        {"above unsigned maximum", "18446744073709551616", "out of range at byte 0"},
    };
    for (const auto& test : cases) {
        checkRejection(test);
    }
}

BOOST_AUTO_TEST_CASE(requires_digits_and_end_of_input)
{
    const Rejection cases[] = {
        {"trailing token", "1 2", "expected end of input at byte 2"},
        {"empty input", "", "expected integer digits at byte 0"},
        {"whitespace only", " \t", "expected integer digits at byte 2"},
        {"missing digits after sign", "-", "expected integer digits at byte 1"},
        {"repeated sign", "--1", "expected integer digits at byte 1"},
        {"sign before identifier", "-p.n", "at byte 1"},
        {"trailing token after identifier", "p.n 1", "expected end of input at byte 4"},
        {"binary operator without a left operand", "and", "at byte 0"},
    };
    for (const auto& test : cases) {
        checkRejection(test);
    }
}
