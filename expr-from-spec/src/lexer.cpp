#include "lexer.hpp"

#include <format>
#include <optional>

namespace Expr::detail {
namespace {

bool isAsciiWhitespace(char byte)
{
    return byte == ' ' || (byte >= '\t' && byte <= '\r');
}

bool isAsciiDigit(char byte)
{
    return byte >= '0' && byte <= '9';
}

void scanDigits(std::string_view source, std::size_t& offset)
{
    while (offset < source.size() && isAsciiDigit(source[offset])) {
        ++offset;
    }
}

Token scanNumber(std::string_view source, std::size_t& offset)
{
    const auto start = offset;
    auto kind = TokenKind::Digits;
    scanDigits(source, offset);
    if (offset < source.size() && source[offset] == '.') {
        kind = TokenKind::Double;
        ++offset;
        scanDigits(source, offset);
    }
    if (offset < source.size() && (source[offset] == 'e' || source[offset] == 'E')) {
        kind = TokenKind::Double;
        ++offset;
        if (offset < source.size() && (source[offset] == '+' || source[offset] == '-')) {
            ++offset;
        }
        const auto exponentStart = offset;
        scanDigits(source, offset);
        if (offset == exponentStart) {
            throw LexError(std::format("expected exponent digits at byte {}", offset));
        }
    }
    return {kind, source.substr(start, offset - start), start};
}

Token scanString(std::string_view source, std::size_t& offset)
{
    const auto start = offset++;
    while (offset < source.size()) {
        const char byte = source[offset++];
        if (byte == '"') {
            return {TokenKind::String, source.substr(start, offset - start), start};
        }
        if (byte == '\\' && offset < source.size()) {
            // The parser decodes escapes from the complete token.
            ++offset;
        }
    }
    throw LexError(std::format("unterminated string literal at byte {}", start));
}

bool isIdentifierStart(char byte)
{
    return (byte >= 'A' && byte <= 'Z') || (byte >= 'a' && byte <= 'z') || byte == '_';
}

bool isIdentifierContinuation(char byte)
{
    return isIdentifierStart(byte) || isAsciiDigit(byte) || byte == '.' || byte == '-';
}

std::optional<Token> symbolicOperator(std::string_view source, std::size_t offset)
{
    constexpr struct Spelling {
        std::string_view text;
        TokenKind kind;
    } spellings[] = {
        {"<=", TokenKind::LessEqual},
        {">=", TokenKind::GreaterEqual},
        {"==", TokenKind::Equal},
        {"!=", TokenKind::NotEqual},
        {"&&", TokenKind::And},
        {"||", TokenKind::Or},
        {"\xE2\x89\xA0", TokenKind::NotEqual}, // U+2260 in UTF-8
        {"<", TokenKind::Less},
        {">", TokenKind::Greater},
        {"?", TokenKind::Question},
        {":", TokenKind::Colon},
        {",", TokenKind::Comma},
    };
    const auto remaining = source.substr(offset);
    for (const auto& spelling : spellings) {
        if (remaining.starts_with(spelling.text)) {
            return Token{spelling.kind, remaining.substr(0, spelling.text.size()), offset};
        }
    }
    return std::nullopt;
}

} // namespace

std::vector<Token> tokenize(std::string_view source)
{
    std::vector<Token> tokens;
    std::size_t offset = 0;
    while (offset < source.size()) {
        const char byte = source[offset];
        if (isAsciiWhitespace(byte)) {
            ++offset;
        } else if (byte == '+' || byte == '-') {
            tokens.push_back({byte == '+' ? TokenKind::Plus : TokenKind::Minus, source.substr(offset, 1), offset});
            ++offset;
        } else if (isAsciiDigit(byte)
            || (byte == '.' && offset + 1 < source.size() && isAsciiDigit(source[offset + 1]))) {
            tokens.push_back(scanNumber(source, offset));
        } else if (byte == '"') {
            tokens.push_back(scanString(source, offset));
        } else if (isIdentifierStart(byte)) {
            const auto start = offset;
            do {
                ++offset;
            } while (offset < source.size() && isIdentifierContinuation(source[offset]));
            const auto text = source.substr(start, offset - start);
            auto kind = TokenKind::Identifier;
            if (text == "not") {
                kind = TokenKind::Not;
            } else if (text == "and") {
                kind = TokenKind::And;
            } else if (text == "or") {
                kind = TokenKind::Or;
            }
            tokens.push_back({kind, text, start});
        } else if (const auto symbol = symbolicOperator(source, offset)) {
            tokens.push_back(*symbol);
            offset += symbol->text.size();
        } else if (byte == '(' || byte == ')' || byte == '!') {
            auto kind = TokenKind::Not;
            if (byte == '(') {
                kind = TokenKind::LeftParen;
            } else if (byte == ')') {
                kind = TokenKind::RightParen;
            }
            tokens.push_back({kind, source.substr(offset, 1), offset});
            ++offset;
        } else {
            throw LexError(std::format("unexpected byte 0x{:02X} at byte {}",
                static_cast<unsigned char>(byte), offset));
        }
    }
    tokens.push_back({TokenKind::End, {}, offset});
    return tokens;
}

} // namespace Expr::detail
