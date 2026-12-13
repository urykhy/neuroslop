#pragma once

#include "utc.hpp"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace Expr::detail {

// A leaf AST node whose result type is signed 64-bit integer.
struct IntegerLiteral {
    std::int64_t value;
};

enum class ValueKind { Integer, Double, String };

// Only call for numeric operands.
constexpr ValueKind promoteNumeric(ValueKind left, ValueKind right)
{
    return left == ValueKind::Double || right == ValueKind::Double ? ValueKind::Double : ValueKind::Integer;
}

// For operands already validated by the parser.
constexpr ValueKind arithmeticResultKind(ValueKind left, ValueKind right)
{
    if (left == ValueKind::String || right == ValueKind::String) {
        return left == right ? ValueKind::Integer : ValueKind::String;
    }
    return promoteNumeric(left, right);
}

struct DoubleLiteral {
    double value;
    static constexpr auto kind = ValueKind::Double;
};

struct StringLiteral {
    std::string value;
    static constexpr auto kind = ValueKind::String;
};

struct Parameter {
    std::string_view name;
    ValueKind kind = ValueKind::Integer;
};

struct Group;
using GroupedExpression = std::unique_ptr<Group>;
struct BuiltinCall;
using CallExpression = std::unique_ptr<BuiltinCall>;
using PrimaryExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression>;

enum class ArithmeticOperator { Add, Subtract };

struct ArithmeticStep {
    ArithmeticOperator operation;
    PrimaryExpression right;
};

// Fold the steps into the first operand in source order.
struct Arithmetic {
    PrimaryExpression first;
    std::vector<ArithmeticStep> steps;
    ValueKind kind;
};

enum class ComparisonOperator { Less, LessEqual, Greater, GreaterEqual, Equal, NotEqual };

// Each tier folds left over operands from the stronger tier.
template <class Operand>
struct IntegerComparison {
    struct Step {
        ComparisonOperator operation;
        Operand right;
        std::optional<std::size_t> cacheSlot = std::nullopt;
    };

    Operand first;
    std::vector<Step> steps;
};

using ArithmeticExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic>;
using IntegerRelational = IntegerComparison<ArithmeticExpression>;
using RelationalExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic, IntegerRelational>;
using IntegerEquality = IntegerComparison<RelationalExpression>;
using EqualityExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic, IntegerRelational, IntegerEquality>;

struct IntegerNegation {
    EqualityExpression operand;
    bool odd;
};

using NegationExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic, IntegerRelational, IntegerEquality, IntegerNegation>;

enum class LogicalOperator { And, Or };

// Keep chains flat, with right operands from the next stronger tier.
template <LogicalOperator, class Operand>
struct IntegerLogical {
    Operand first;
    std::vector<Operand> rest;
};

using IntegerConjunction = IntegerLogical<LogicalOperator::And, NegationExpression>;
using ConjunctionExpression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic, IntegerRelational, IntegerEquality, IntegerNegation, IntegerConjunction>;
using IntegerDisjunction = IntegerLogical<LogicalOperator::Or, ConjunctionExpression>;
struct Conditional;
using ConditionalExpression = std::unique_ptr<Conditional>;
using Expression = std::variant<IntegerLiteral, DoubleLiteral, StringLiteral, Parameter, GroupedExpression,
    CallExpression, Arithmetic, IntegerRelational, IntegerEquality, IntegerNegation, IntegerConjunction,
    IntegerDisjunction, ConditionalExpression>;

enum class Builtin { Length, Substr, Like, DatetimeDiff, Now };
using BuiltinOperation = std::variant<Builtin, UtcField>;

struct BuiltinCall {
    BuiltinOperation operation;
    std::vector<Expression> arguments;
    ValueKind kind;
    std::optional<std::size_t> cacheSlot = std::nullopt;
};

struct Conditional {
    Expression condition;
    Expression whenTrue;
    Expression whenFalse;
    ValueKind kind;
};

struct Group {
    Expression expression;
};

template <class Operand>
ValueKind valueKind(const Operand& operand)
{
    if (const auto* group = std::get_if<GroupedExpression>(&operand)) {
        return valueKind((*group)->expression);
    }
    return std::visit([](const auto& node) {
        if constexpr (requires { node.kind; }) {
            return node.kind;
        } else if constexpr (requires { node->kind; }) {
            return node->kind;
        } else {
            return ValueKind::Integer;
        }
    }, operand);
}

class ParseError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// Parameter names borrow from source until C emission.
Expression parse(std::string_view source);

} // namespace Expr::detail
