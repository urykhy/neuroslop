#define BOOST_TEST_MODULE ExprLexerTest
#include <boost/test/unit_test.hpp>

#include "lexer.hpp"

namespace {

using Expr::detail::LexError;
using Expr::detail::Token;
using Expr::detail::TokenKind;
using Expr::detail::tokenize;

void checkToken(const Token& token, TokenKind kind, std::string_view text, std::size_t offset)
{
    BOOST_TEST_CONTEXT("expected token at byte " << offset) {
        BOOST_CHECK(token.kind == kind);
        BOOST_CHECK_EQUAL(token.text, text);
        BOOST_CHECK_EQUAL(token.offset, offset);
    }
}

} // namespace

BOOST_AUTO_TEST_CASE(tokenizes_minus_and_unsigned_digits_with_positions)
{
    const auto tokens = tokenize("  -42 ");
    BOOST_REQUIRE_EQUAL(tokens.size(), 3U);
    checkToken(tokens[0], TokenKind::Minus, "-", 2);
    checkToken(tokens[1], TokenKind::Digits, "42", 3);
    checkToken(tokens[2], TokenKind::End, "", 6);
}

BOOST_AUTO_TEST_CASE(tokenizes_decimal_and_exponent_parts_without_consuming_adjacent_operators)
{
    const auto tokens = tokenize("-.5+1.E-3-2");
    BOOST_REQUIRE_EQUAL(tokens.size(), 7U);
    checkToken(tokens[0], TokenKind::Minus, "-", 0);
    checkToken(tokens[1], TokenKind::Double, ".5", 1);
    checkToken(tokens[2], TokenKind::Plus, "+", 3);
    checkToken(tokens[3], TokenKind::Double, "1.E-3", 4);
    checkToken(tokens[4], TokenKind::Minus, "-", 9);
    checkToken(tokens[5], TokenKind::Digits, "2", 10);
    checkToken(tokens[6], TokenKind::End, "", 11);
}

BOOST_AUTO_TEST_CASE(tokenizes_quoted_bytes_without_splitting_escapes_or_operators_inside)
{
    const auto tokens = tokenize(R"( "x\" == y"==p.x)");
    BOOST_REQUIRE_EQUAL(tokens.size(), 4U);
    checkToken(tokens[0], TokenKind::String, R"("x\" == y")", 1);
    checkToken(tokens[1], TokenKind::Equal, "==", 11);
    checkToken(tokens[2], TokenKind::Identifier, "p.x", 13);
    checkToken(tokens[3], TokenKind::End, "", 16);
}

BOOST_AUTO_TEST_CASE(tokenizes_plus_between_operands_without_whitespace)
{
    const auto tokens = tokenize("p.n+1");
    BOOST_REQUIRE_EQUAL(tokens.size(), 4U);
    checkToken(tokens[0], TokenKind::Identifier, "p.n", 0);
    checkToken(tokens[1], TokenKind::Plus, "+", 3);
    checkToken(tokens[2], TokenKind::Digits, "1", 4);
    checkToken(tokens[3], TokenKind::End, "", 5);
}

BOOST_AUTO_TEST_CASE(tokenizes_comparisons_using_longest_match_and_utf8_byte_offsets)
{
    const auto tokens = tokenize("<=< >= > == !=≠1");
    BOOST_REQUIRE_EQUAL(tokens.size(), 9U);
    checkToken(tokens[0], TokenKind::LessEqual, "<=", 0);
    checkToken(tokens[1], TokenKind::Less, "<", 2);
    checkToken(tokens[2], TokenKind::GreaterEqual, ">=", 4);
    checkToken(tokens[3], TokenKind::Greater, ">", 7);
    checkToken(tokens[4], TokenKind::Equal, "==", 9);
    checkToken(tokens[5], TokenKind::NotEqual, "!=", 12);
    checkToken(tokens[6], TokenKind::NotEqual, "≠", 14);
    checkToken(tokens[7], TokenKind::Digits, "1", 17);
    checkToken(tokens[8], TokenKind::End, "", 18);
}

BOOST_AUTO_TEST_CASE(scans_whole_digit_runs_without_numeric_conversion)
{
    const auto tokens = tokenize("\t--00018446744073709551616\n\v\f\r9");
    BOOST_REQUIRE_EQUAL(tokens.size(), 5U);
    checkToken(tokens[0], TokenKind::Minus, "-", 1);
    checkToken(tokens[1], TokenKind::Minus, "-", 2);
    checkToken(tokens[2], TokenKind::Digits, "00018446744073709551616", 3);
    checkToken(tokens[3], TokenKind::Digits, "9", 30);
    checkToken(tokens[4], TokenKind::End, "", 31);
}

BOOST_AUTO_TEST_CASE(tokenizes_ascii_identifiers_with_longest_match_and_whole_reserved_words)
{
    const auto tokens = tokenize("_P.a-b2 - 1 and or not and.x or-1 Not");
    BOOST_REQUIRE_EQUAL(tokens.size(), 10U);
    checkToken(tokens[0], TokenKind::Identifier, "_P.a-b2", 0);
    checkToken(tokens[1], TokenKind::Minus, "-", 8);
    checkToken(tokens[2], TokenKind::Digits, "1", 10);
    checkToken(tokens[3], TokenKind::And, "and", 12);
    checkToken(tokens[4], TokenKind::Or, "or", 16);
    checkToken(tokens[5], TokenKind::Not, "not", 19);
    checkToken(tokens[6], TokenKind::Identifier, "and.x", 23);
    checkToken(tokens[7], TokenKind::Identifier, "or-1", 29);
    checkToken(tokens[8], TokenKind::Identifier, "Not", 34);
    checkToken(tokens[9], TokenKind::End, "", 37);
}

BOOST_AUTO_TEST_CASE(tokenizes_grouping_and_negation_without_splitting_identifiers_or_not_equal)
{
    const auto tokens = tokenize("not(!notable!=not.x)");
    BOOST_REQUIRE_EQUAL(tokens.size(), 8U);
    checkToken(tokens[0], TokenKind::Not, "not", 0);
    checkToken(tokens[1], TokenKind::LeftParen, "(", 3);
    checkToken(tokens[2], TokenKind::Not, "!", 4);
    checkToken(tokens[3], TokenKind::Identifier, "notable", 5);
    checkToken(tokens[4], TokenKind::NotEqual, "!=", 12);
    checkToken(tokens[5], TokenKind::Identifier, "not.x", 14);
    checkToken(tokens[6], TokenKind::RightParen, ")", 19);
    checkToken(tokens[7], TokenKind::End, "", 20);
}

BOOST_AUTO_TEST_CASE(empty_and_whitespace_only_inputs_produce_end)
{
    for (const auto source : {std::string_view{}, std::string_view{" \t\r\n"}}) {
        BOOST_TEST_CONTEXT("input length " << source.size()) {
            const auto tokens = tokenize(source);
            BOOST_REQUIRE_EQUAL(tokens.size(), 1U);
            checkToken(tokens[0], TokenKind::End, "", source.size());
        }
    }
}

BOOST_AUTO_TEST_CASE(rejects_unexpected_bytes_at_exact_positions)
{
    struct Case {
        std::string_view label;
        std::string_view source;
        std::string_view diagnostic;
    };
    const Case cases[] = {
        {"at sign at start", "@", "0x40 at byte 0"},
        {"at sign after valid prefix", " \t-42 @", "0x40 at byte 6"},
        {"embedded NUL", std::string_view("1\0", 2), "0x00 at byte 1"},
        {"non-ASCII byte", "\xA0", "0xA0 at byte 0"},
    };
    for (const auto& test : cases) {
        BOOST_TEST_CONTEXT(test.label) {
            BOOST_CHECK_EXCEPTION(tokenize(test.source), LexError, [&](const LexError& error) {
                return std::string_view(error.what()).ends_with(test.diagnostic);
            });
        }
    }
}
