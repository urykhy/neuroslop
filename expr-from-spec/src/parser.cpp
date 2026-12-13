#include "parser.hpp"

#include "lexer.hpp"

#include <charconv>
#include <cmath>
#include <cstddef>
#include <format>
#include <limits>
#include <optional>
#include <system_error>
#include <type_traits>
#include <utility>

namespace Expr::detail {
namespace {

// Groups, calls, and conditionals share a budget for parsing, emission, and AST destruction.
constexpr std::size_t maxNestingDepth = 64;

Expression parseConditional(std::vector<Token>::const_iterator& token, std::size_t nestingDepth);

template <class Operand>
void inferRead(Operand& operand, ValueKind peerKind)
{
    if (peerKind == ValueKind::Integer) {
        return;
    }
    if (auto* parameter = std::get_if<Parameter>(&operand)) {
        if (parameter->kind == ValueKind::Integer) {
            parameter->kind = peerKind;
        }
    } else if (auto* group = std::get_if<GroupedExpression>(&operand)) {
        inferRead((*group)->expression, peerKind);
    } else if constexpr (std::is_same_v<Operand, Expression>) {
        if (peerKind == ValueKind::String) {
            if (auto* conditional = std::get_if<ConditionalExpression>(&operand);
                conditional && (*conditional)->kind == ValueKind::Integer) {
                auto& node = **conditional;
                // A string demand reaches the branches, never the numeric condition.
                inferRead(node.whenTrue, peerKind);
                inferRead(node.whenFalse, peerKind);
                if (valueKind(node.whenTrue) == peerKind && valueKind(node.whenFalse) == peerKind) {
                    node.kind = peerKind;
                }
            }
        }
    }
}

template <class Operand>
ValueKind pairNumericOperands(Operand& left, Operand& right)
{
    const auto kind = promoteNumeric(valueKind(left), valueKind(right));
    inferRead(left, kind);
    inferRead(right, kind);
    return kind;
}

StringLiteral decodeString(const Token& token)
{
    std::string value;
    const auto text = token.text.substr(1, token.text.size() - 2);
    value.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        char byte = text[i];
        if (byte == '\\') {
            // A complete quoted token cannot end with an unpaired backslash.
            switch (text[++i]) {
            case '"': byte = '"'; break;
            case '\\': byte = '\\'; break;
            case 't': byte = '\t'; break;
            case 'r': byte = '\r'; break;
            case 'n': byte = '\n'; break;
            default: throw ParseError(std::format("unsupported string escape at byte {}", token.offset + i));
            }
        }
        value.push_back(byte);
    }
    return {std::move(value)};
}

void expectToken(std::vector<Token>::const_iterator& token, TokenKind kind, std::string_view spelling)
{
    if (token->kind != kind) {
        throw ParseError(std::format("expected '{}' at byte {}", spelling, token->offset));
    }
    ++token;
}

IntegerLiteral parseSubstringIndex(std::vector<Token>::const_iterator& token, TokenKind terminator)
{
    constexpr std::string_view diagnostic = "substr indices require nonnegative int64 literals";
    if (token->kind != TokenKind::Digits) {
        throw ParseError(std::format("{} at byte {}", diagnostic, token->offset));
    }
    const auto& digits = *token++;
    std::int64_t value = 0;
    const auto parsed = std::from_chars(digits.text.data(), digits.text.data() + digits.text.size(), value);
    if (parsed.ec != std::errc{} || token->kind != terminator) {
        throw ParseError(std::format("{} at byte {}", diagnostic, digits.offset));
    }
    return {value};
}

CallExpression parseStringBuiltin(const Token& identifier, std::vector<Token>::const_iterator& token,
    std::size_t nestingDepth, BuiltinOperation operation)
{
    if (nestingDepth >= maxNestingDepth) {
        throw ParseError(std::format("function nesting limit of {} exceeded at byte {}",
            maxNestingDepth, identifier.offset));
    }
    ++token; // opening parenthesis
    std::vector<Expression> arguments;
    const auto parseTextArgument = [&] {
        auto text = parseConditional(token, nestingDepth + 1);
        inferRead(text, ValueKind::String);
        if (valueKind(text) != ValueKind::String) {
            throw ParseError(std::format("{} requires a string argument at byte {}",
                identifier.text, identifier.offset));
        }
        arguments.push_back(std::move(text));
    };
    parseTextArgument();
    const auto* builtin = std::get_if<Builtin>(&operation);
    if (builtin && *builtin == Builtin::Substr) {
        expectToken(token, TokenKind::Comma, ",");
        arguments.emplace_back(parseSubstringIndex(token, TokenKind::Comma));
        expectToken(token, TokenKind::Comma, ",");
        arguments.emplace_back(parseSubstringIndex(token, TokenKind::RightParen));
    } else if (builtin && (*builtin == Builtin::Like || *builtin == Builtin::DatetimeDiff)) {
        expectToken(token, TokenKind::Comma, ",");
        parseTextArgument();
        if (*builtin == Builtin::Like && token->kind == TokenKind::Comma) {
            ++token;
            parseTextArgument();
        }
    }
    expectToken(token, TokenKind::RightParen, ")");
    return std::make_unique<BuiltinCall>(operation, std::move(arguments),
        builtin && *builtin == Builtin::Substr ? ValueKind::String : ValueKind::Integer);
}

bool isLike(std::string_view name)
{
    return name.size() == 4 && (name[0] == 'l' || name[0] == 'L') && (name[1] == 'i' || name[1] == 'I')
        && (name[2] == 'k' || name[2] == 'K') && (name[3] == 'e' || name[3] == 'E');
}

std::optional<UtcField> utcField(std::string_view name)
{
    constexpr struct FieldName {
        std::string_view name;
        UtcField field;
    } fields[] = {
        {"year", UtcField::Year}, {"month", UtcField::Month},
        {"day", UtcField::Day}, {"day_of_month", UtcField::Day},
        {"hour", UtcField::Hour}, {"hours", UtcField::Hour},
        {"minute", UtcField::Minute}, {"minutes", UtcField::Minute},
        {"second", UtcField::Second}, {"seconds", UtcField::Second},
    };
    for (const auto& entry : fields) {
        if (entry.name == name) {
            return entry.field;
        }
    }
    return std::nullopt;
}

PrimaryExpression parseOperand(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    if (token->kind == TokenKind::LeftParen) {
        if (nestingDepth >= maxNestingDepth) {
            throw ParseError(std::format("grouping nesting limit of {} exceeded at byte {}",
                maxNestingDepth, token->offset));
        }
        ++token;
        auto expression = parseConditional(token, nestingDepth + 1);
        if (token->kind != TokenKind::RightParen) {
            throw ParseError(std::format("expected ')' at byte {}", token->offset));
        }
        ++token;
        return std::make_unique<Group>(std::move(expression));
    }
    if (token->kind == TokenKind::Identifier) {
        const auto& identifier = *token++;
        if (identifier.text == "now" || identifier.text == "current_datetime") {
            if (token->kind == TokenKind::LeftParen) {
                ++token;
                expectToken(token, TokenKind::RightParen, ")");
            }
            return std::make_unique<BuiltinCall>(Builtin::Now, std::vector<Expression>{}, ValueKind::String);
        }
        if (token->kind != TokenKind::LeftParen) {
            return Parameter{identifier.text};
        }
        if (identifier.text == "length") {
            return parseStringBuiltin(identifier, token, nestingDepth, Builtin::Length);
        }
        if (identifier.text == "substr") {
            return parseStringBuiltin(identifier, token, nestingDepth, Builtin::Substr);
        }
        if (isLike(identifier.text)) {
            return parseStringBuiltin(identifier, token, nestingDepth, Builtin::Like);
        }
        if (identifier.text == "datetimeDiff") {
            return parseStringBuiltin(identifier, token, nestingDepth, Builtin::DatetimeDiff);
        }
        if (const auto field = utcField(identifier.text)) {
            return parseStringBuiltin(identifier, token, nestingDepth, *field);
        }
        if (identifier.text != "double") {
            throw ParseError(std::format("unknown function '{}' at byte {}", identifier.text, identifier.offset));
        }
        ++token;
        if (token->kind != TokenKind::Identifier) {
            throw ParseError(std::format("expected parameter in double() at byte {}", token->offset));
        }
        const auto name = (token++)->text;
        if (token->kind != TokenKind::RightParen) {
            throw ParseError(std::format("expected ')' after double parameter at byte {}", token->offset));
        }
        ++token;
        return Parameter{name, ValueKind::Double};
    }
    if (token->kind == TokenKind::String) {
        return decodeString(*token++);
    }

    const auto literalOffset = token->offset;
    const bool negative = token->kind == TokenKind::Minus;
    if (negative) {
        ++token;
    }
    if (token->kind == TokenKind::Double) {
        const auto text = (token++)->text;
        double value = 0;
        const auto* end = text.data() + text.size();
        const auto result = std::from_chars(text.data(), end, value);
        if (result.ec == std::errc::result_out_of_range || !std::isfinite(value)) {
            throw ParseError(std::format("double literal out of range at byte {}", literalOffset));
        }
        if (result.ec != std::errc{} || result.ptr != end) {
            throw ParseError(std::format("invalid double literal at byte {}", literalOffset));
        }
        return DoubleLiteral{negative ? -value : value};
    }
    if (token->kind != TokenKind::Digits) {
        throw ParseError(std::format("expected integer digits at byte {}", token->offset));
    }

    const auto& digits = *token++;
    constexpr auto maxMagnitude = static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max());
    constexpr auto minMagnitude = maxMagnitude + 1;
    std::uint64_t magnitude = 0;
    // The lexer guarantees a nonempty run of decimal digits, so only range can fail.
    const auto result = std::from_chars(digits.text.data(), digits.text.data() + digits.text.size(), magnitude);
    if (result.ec != std::errc{} || magnitude > (negative ? minMagnitude : maxMagnitude)) {
        throw ParseError(std::format("integer literal out of range at byte {}", literalOffset));
    }
    if (negative && magnitude == minMagnitude) {
        return IntegerLiteral{std::numeric_limits<std::int64_t>::min()};
    }
    const auto value = static_cast<std::int64_t>(magnitude);
    return IntegerLiteral{negative ? -value : value};
}

void inferDatetimeOperands(PrimaryExpression& left, PrimaryExpression& right, ArithmeticOperator operation)
{
    const auto bareParameter = [](const PrimaryExpression& operand) {
        const auto* parameter = std::get_if<Parameter>(&operand);
        return parameter && parameter->kind == ValueKind::Integer;
    };
    const auto timestampPeer = [](const PrimaryExpression& operand) {
        return std::holds_alternative<IntegerLiteral>(operand) || std::holds_alternative<StringLiteral>(operand);
    };
    if (operation == ArithmeticOperator::Subtract && bareParameter(left) && bareParameter(right)) {
        inferRead(left, ValueKind::String);
        inferRead(right, ValueKind::String);
    } else if (bareParameter(left) && timestampPeer(right)) {
        inferRead(left, ValueKind::String);
    } else if (bareParameter(right) && timestampPeer(left)) {
        inferRead(right, ValueKind::String);
    }
}

ArithmeticExpression parseArithmetic(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    auto first = parseOperand(token, nestingDepth);
    std::vector<ArithmeticStep> steps;
    auto kind = valueKind(first);
    while (token->kind == TokenKind::Plus || token->kind == TokenKind::Minus) {
        const auto& operatorToken = *token++;
        const auto operation = operatorToken.kind == TokenKind::Plus ? ArithmeticOperator::Add
                                                                     : ArithmeticOperator::Subtract;
        auto right = parseOperand(token, nestingDepth);
        if (steps.empty()) {
            inferDatetimeOperands(first, right, operation);
            kind = valueKind(first);
        }
        const auto rightKind = valueKind(right);
        if (kind == ValueKind::String || rightKind == ValueKind::String) {
            if (operation == ArithmeticOperator::Subtract && kind == ValueKind::String && rightKind == kind) {
                kind = ValueKind::Integer;
            } else if ((kind == ValueKind::String && rightKind == ValueKind::Integer)
                || (operation == ArithmeticOperator::Add && kind == ValueKind::Integer && rightKind == ValueKind::String)) {
                kind = ValueKind::String;
            } else {
                throw ParseError(std::format("incompatible UTC arithmetic operands at byte {}", operatorToken.offset));
            }
        } else if (steps.empty()) {
            kind = pairNumericOperands(first, right);
        } else {
            // The left operand is now a computed result, not a parameter occurrence.
            inferRead(right, kind);
            kind = promoteNumeric(kind, rightKind);
        }
        steps.push_back({operation, std::move(right)});
    }
    if (steps.empty()) {
        return std::visit([](auto&& operand) -> ArithmeticExpression { return std::move(operand); }, std::move(first));
    }
    return Arithmetic{std::move(first), std::move(steps), kind};
}

std::optional<ComparisonOperator> relationalOperator(TokenKind kind)
{
    switch (kind) {
    case TokenKind::Less: return ComparisonOperator::Less;
    case TokenKind::LessEqual: return ComparisonOperator::LessEqual;
    case TokenKind::Greater: return ComparisonOperator::Greater;
    case TokenKind::GreaterEqual: return ComparisonOperator::GreaterEqual;
    default: return std::nullopt;
    }
}

std::optional<ComparisonOperator> equalityOperator(TokenKind kind)
{
    switch (kind) {
    case TokenKind::Equal: return ComparisonOperator::Equal;
    case TokenKind::NotEqual: return ComparisonOperator::NotEqual;
    default: return std::nullopt;
    }
}

template <class Expression, class ParseStronger, class ParseOperator>
Expression parseComparison(std::vector<Token>::const_iterator& token, std::size_t nestingDepth,
    ParseStronger parseStronger, ParseOperator parseOperator)
{
    auto first = parseStronger(token, nestingDepth);
    using Comparison = IntegerComparison<decltype(first)>;
    std::vector<typename Comparison::Step> steps;
    while (const auto operation = parseOperator(token->kind)) {
        const auto operatorOffset = (token++)->offset;
        auto right = parseStronger(token, nestingDepth);
        // Later comparisons have an integer truth value on the left.
        auto leftKind = steps.empty() ? valueKind(first) : ValueKind::Integer;
        if (leftKind == ValueKind::String || valueKind(right) == ValueKind::String) {
            if (steps.empty() && valueKind(right) == ValueKind::String) {
                inferRead(first, ValueKind::String);
                leftKind = valueKind(first);
            }
            if (leftKind == ValueKind::String) {
                inferRead(right, ValueKind::String);
            }
            if (leftKind != ValueKind::String || valueKind(right) != ValueKind::String) {
                throw ParseError(std::format("string comparison requires two strings at byte {}", operatorOffset));
            }
        } else if (steps.empty()) {
            pairNumericOperands(first, right);
        }
        steps.push_back({*operation, std::move(right)});
    }
    if (steps.empty()) {
        return std::visit([](auto&& operand) -> Expression { return std::move(operand); }, std::move(first));
    }
    return Comparison{std::move(first), std::move(steps)};
}

RelationalExpression parseRelational(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    return parseComparison<RelationalExpression>(token, nestingDepth, parseArithmetic, relationalOperator);
}

NegationExpression parseNegation(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    const bool hasNegation = token->kind == TokenKind::Not;
    bool odd = false;
    while (token->kind == TokenKind::Not) {
        odd = !odd;
        ++token;
    }
    auto operand = parseComparison<EqualityExpression>(token, nestingDepth, parseRelational, equalityOperator);
    if (hasNegation) {
        return IntegerNegation{std::move(operand), odd};
    }
    return std::visit([](auto&& node) -> NegationExpression { return std::move(node); }, std::move(operand));
}

template <class Expression, class Logical, class ParseStronger>
Expression parseLogical(std::vector<Token>::const_iterator& token, std::size_t nestingDepth,
    ParseStronger parseStronger, TokenKind operation)
{
    auto first = parseStronger(token, nestingDepth);
    if (token->kind != operation) {
        return std::visit([](auto&& node) -> Expression { return std::move(node); }, std::move(first));
    }
    Logical fold{std::move(first), {}};
    do {
        ++token;
        fold.rest.push_back(parseStronger(token, nestingDepth));
    } while (token->kind == operation);
    return fold;
}

ConjunctionExpression parseConjunction(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    return parseLogical<ConjunctionExpression, IntegerConjunction>(token, nestingDepth, parseNegation, TokenKind::And);
}

Expression parseConditional(std::vector<Token>::const_iterator& token, std::size_t nestingDepth)
{
    auto condition = parseLogical<Expression, IntegerDisjunction>(token, nestingDepth, parseConjunction,
        TokenKind::Or);
    if (token->kind != TokenKind::Question) {
        return condition;
    }
    if (nestingDepth >= maxNestingDepth) {
        throw ParseError(std::format("conditional nesting limit of {} exceeded at byte {}",
            maxNestingDepth, token->offset));
    }
    const auto questionOffset = (token++)->offset;
    if (valueKind(condition) == ValueKind::String) {
        throw ParseError(std::format("conditional condition must be numeric at byte {}", questionOffset));
    }
    auto whenTrue = parseConditional(token, nestingDepth + 1);
    if (token->kind != TokenKind::Colon) {
        throw ParseError(std::format("expected ':' at byte {}", token->offset));
    }
    ++token;
    auto whenFalse = parseConditional(token, nestingDepth + 1);
    auto kind = ValueKind::String;
    if (valueKind(whenTrue) == kind || valueKind(whenFalse) == kind) {
        inferRead(whenTrue, kind);
        inferRead(whenFalse, kind);
        if (valueKind(whenTrue) != kind || valueKind(whenFalse) != kind) {
            throw ParseError(std::format("conditional branches must both be numeric or both strings at byte {}",
                questionOffset));
        }
    } else {
        kind = pairNumericOperands(whenTrue, whenFalse);
    }
    return std::make_unique<Conditional>(std::move(condition), std::move(whenTrue), std::move(whenFalse), kind);
}

} // namespace

Expression parse(std::string_view source)
{
    const auto tokens = tokenize(source);
    auto token = tokens.cbegin();
    auto expression = parseConditional(token, 0);
    if (token->kind != TokenKind::End) {
        throw ParseError(std::format("expected end of input at byte {}", token->offset));
    }
    if (valueKind(expression) == ValueKind::String) {
        throw ParseError("string-valued rule result");
    }
    return expression;
}

} // namespace Expr::detail
