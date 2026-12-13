#pragma once

#include <cstddef>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace Expr::detail {

enum class TokenKind {
    Digits, Double, String, Plus, Minus, Less, LessEqual, Greater, GreaterEqual, Equal, NotEqual, Comma,
    LeftParen, RightParen, Not, And, Or, Question, Colon, Identifier, End
};

struct Token {
    TokenKind kind;
    std::string_view text;
    std::size_t offset;
};

class LexError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// Token text borrows from source. Offsets are zero-based bytes, with End at source.size().
std::vector<Token> tokenize(std::string_view source);

} // namespace Expr::detail
