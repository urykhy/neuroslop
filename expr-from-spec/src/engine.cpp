#include "engine.hpp"

#include "cache_plan.hpp"
#include "parser.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <format>
#include <initializer_list>
#include <iterator>
#include <limits>
#include <span>
#include <string>
#include <utility>

namespace Expr::detail {
namespace {

// Each TccProgram has its own symbol table, so one internal name suffices.
constexpr char entryName[] = "expr_entry";

std::string emit(IntegerLiteral literal)
{
    if (literal.value == std::numeric_limits<std::int64_t>::min()) {
        return "INT64_MIN";
    }
    if (literal.value < 0) {
        return std::format("-INT64_C({})", -literal.value);
    }
    return std::format("INT64_C({})", literal.value);
}

std::string emit(DoubleLiteral literal)
{
    // Hex formatting preserves the binary64 value and uses a locale-independent radix point.
    return std::format("{}0x{:a}", std::signbit(literal.value) ? "-" : "", std::abs(literal.value));
}

std::string emitString(std::string_view bytes)
{
    std::string source = "\"";
    // Fixed-width octal escapes isolate every byte from C syntax and adjacent digits.
    for (const unsigned char byte : bytes) {
        std::format_to(std::back_inserter(source), "\\{:03o}", byte);
    }
    source += '"';
    return source;
}

std::string_view readHelper(ValueKind kind)
{
    switch (kind) {
    case ValueKind::Integer: return "expr_read_integer";
    case ValueKind::Double: return "expr_read_double";
    case ValueKind::String: return "expr_read_string";
    }
    std::unreachable();
}

const char* cType(ValueKind kind)
{
    switch (kind) {
    case ValueKind::Integer: return "int64_t";
    case ValueKind::Double: return "double";
    case ValueKind::String: return "const char*";
    }
    std::unreachable();
}

ValueKind operationKind(ArithmeticOperator, ValueKind left, ValueKind right)
{
    return arithmeticResultKind(left, right);
}

ValueKind operationKind(ComparisonOperator, ValueKind, ValueKind)
{
    return ValueKind::Integer;
}

std::string emitOperation(ArithmeticOperator operation, ValueKind leftKind, ValueKind rightKind,
    std::string_view left, std::string_view right, bool traced = false)
{
    if (leftKind == ValueKind::String || rightKind == ValueKind::String) {
        const auto suffix = traced ? "_traced" : "";
        if (leftKind == rightKind) {
            return std::format("expr_datetime_diff{}(context, {}, {})", suffix, left, right);
        }
        const auto* helper = operation == ArithmeticOperator::Add ? "expr_datetime_add" : "expr_datetime_subtract";
        return leftKind == ValueKind::String ? std::format("{}{}(context, {}, {})", helper, suffix, left, right)
                                            : std::format("{}{}(context, {}, {})", helper, suffix, right, left);
    }
    if (promoteNumeric(leftKind, rightKind) == ValueKind::Double) {
        return std::format("{} {} {}", left, operation == ArithmeticOperator::Add ? '+' : '-', right);
    }
    const auto* helper = operation == ArithmeticOperator::Add ? "expr_add_integer" : "expr_subtract_integer";
    return std::format("{}(context, {}, {})", helper, left, right);
}

std::string_view comparisonSpelling(ComparisonOperator operation)
{
    switch (operation) {
    case ComparisonOperator::Less: return "<";
    case ComparisonOperator::LessEqual: return "<=";
    case ComparisonOperator::Greater: return ">";
    case ComparisonOperator::GreaterEqual: return ">=";
    case ComparisonOperator::Equal: return "==";
    case ComparisonOperator::NotEqual: return "!=";
    }
    std::unreachable();
}

std::string emitOperation(ComparisonOperator operation, ValueKind leftKind, ValueKind,
    std::string_view left, std::string_view right, bool = false)
{
    const auto comparison = comparisonSpelling(operation);
    if (leftKind == ValueKind::String) {
        return std::format("expr_compare_strings({}, {}) {} 0", left, right, comparison);
    }
    // C promotes mixed numeric operands and produces an integer 0 or 1.
    return std::format("{} {} {}", left, comparison, right);
}

std::string_view operationLabel(ArithmeticOperator operation)
{
    return operation == ArithmeticOperator::Add ? "+" : "-";
}

std::string_view operationLabel(ComparisonOperator operation) { return comparisonSpelling(operation); }

class BodyEmitter {
public:
    BodyEmitter(TypedLayout* layout, EmissionOptions options)
        : m_layout(layout), m_cacheTypedReads(options.controls.cacheTypedReads),
          m_countTypedReads(options.controls.countTypedReads), m_traced(options.tracedRule.has_value()) {}

    std::string emitBody(const Expression& expression, std::string_view source, std::optional<std::string_view> tracedRule)
    {
        auto result = emitOperand(expression);
        if (valueKind(expression) == ValueKind::Double) {
            result = std::format("expr_double_to_int64(context, {})", result);
        }
        if (tracedRule) {
            m_body += std::format("int64_t rule_result = {};\nexpr_trace_rule(context, {}, {}, {}, {}, rule_result);\n",
                result, emitString(*tracedRule), tracedRule->size(), emitString(source), source.size());
            result = "rule_result";
        }
        m_body += std::format("return {};\n", result);
        return std::move(m_body);
    }

private:
    struct TraceArgument {
        std::string value;
        ValueKind kind = ValueKind::Integer;
        std::string available;
    };

    std::string markTrace()
    {
        if (!m_traced) {
            return {};
        }
        const auto mark = std::format("mark{}", m_nextTemporary++);
        m_body += std::format("uint64_t {} = expr_trace_mark(context);\n", mark);
        return mark;
    }

    TraceArgument capture(std::string value, ValueKind kind)
    {
        TraceArgument argument{std::move(value), kind, {}};
        if (m_traced) {
            const auto snapshot = std::format("trace_arg{}", m_nextTemporary++);
            m_body += std::format("{} {} = {};\n", cType(kind), snapshot, argument.value);
            argument.value = snapshot;
            argument.available = std::format("available{}", m_nextTemporary++);
            m_body += std::format("int64_t {} = expr_trace_available(context);\n", argument.available);
        }
        return argument;
    }

    static std::string traceInitializer(const TraceArgument& value)
    {
        if (value.value.empty()) {
            return "{-2, 0, 0, 0}";
        }
        const auto kind = std::to_underlying(value.kind);
        return std::format("{{{} ? {} : -1, {}, {}, {}}}", value.available, kind,
            value.kind == ValueKind::Integer ? value.value : "0",
            value.kind == ValueKind::Double ? value.value : "0",
            value.kind == ValueKind::String ? value.value : "0");
    }

    void traceOperation(std::string_view label, std::string_view mark, std::span<const TraceArgument> args,
        const std::string& result, ValueKind kind, bool skipped = false)
    {
        if (!m_traced) {
            return;
        }
        m_body += std::format("{{\nconst struct TraceValue trace_result = {};\n",
            traceInitializer({result, kind, "expr_trace_available(context)"}));
        const auto argCount = skipped ? -1 : static_cast<std::int64_t>(args.size());
        if (!args.empty()) {
            m_body += "const struct TraceValue trace_args[] = {";
            for (const auto& arg : args) {
                m_body += traceInitializer(arg) + ",";
            }
            m_body += "};\n";
        }
        m_body += std::format("expr_trace_operation(context, {}, {}, {}, {}, &trace_result);\n}}\n", emitString(label),
            mark, args.empty() ? "0" : "trace_args", argCount);
    }

    void traceOperation(std::string_view label, std::string_view mark, std::initializer_list<TraceArgument> args,
        const std::string& result, ValueKind kind, bool skipped = false)
    {
        traceOperation(label, mark, std::span(args.begin(), args.size()), result, kind, skipped);
    }

    template <class Operand>
    std::string emitOperand(const Operand& operand)
    {
        return std::visit([this](const auto& node) { return this->emitNode(node); }, operand);
    }

    std::string emitNode(IntegerLiteral literal) { return emit(literal); }
    std::string emitNode(DoubleLiteral literal) { return emit(literal); }
    std::string emitNode(const StringLiteral& literal) { return emitString(literal.value); }
    std::string emitNode(Parameter parameter)
    {
        // Identifier bytes cannot contain a quote, backslash, or newline.
        const auto helper = readHelper(parameter.kind);
        if (m_layout && m_cacheTypedReads) {
            const auto slot = m_layout->intern(parameter.name, parameter.kind);
            if (m_traced) {
                return std::format("{}_slot_traced(context, {}, \"{}\", {})", helper, slot, parameter.name,
                    static_cast<int>(m_countTypedReads));
            }
            return std::format("{}_slot{}(context, {}, \"{}\")", helper, m_countTypedReads ? "_counted" : "",
                slot, parameter.name);
        }
        return std::format("{}{}(context, \"{}\")", helper, m_countTypedReads ? "_counted" : "", parameter.name);
    }
    std::string emitNode(const GroupedExpression& group) { return emitOperand(group->expression); }
    std::string emitNode(const Arithmetic& arithmetic) { return emitFold(arithmetic); }

    std::string emitNode(const CallExpression& call)
    {
        if (!call->cacheSlot) {
            return m_traced ? emitTracedCall(*call, {}) : emitCall(*call);
        }
        const auto mark = markTrace();
        const auto result = std::format("result{}", m_nextTemporary++);
        m_body += std::format("int64_t {} = expr_probe_operation{}(context, {});\nif ({} < 0) {{\n", result,
            m_traced ? "_traced" : "", *call->cacheSlot, result);
        const auto value = m_traced ? emitTracedCall(*call, mark) : emitCall(*call);
        m_body += std::format("{} = {};\nexpr_store_operation(context, {}, {});\n", result, value, *call->cacheSlot,
            result);
        if (m_traced) {
            m_body += "} else {\n";
            traceOperation("like", mark, {}, result, call->kind, true /* skipped */);
        }
        m_body += "}\n";
        return result;
    }

    std::optional<std::string> emitDirectSubstring(const BuiltinCall& call)
    {
        if (!m_layout) {
            return std::nullopt;
        }
        const auto* source = &call.arguments[0];
        while (const auto* group = std::get_if<GroupedExpression>(source)) {
            source = &(*group)->expression;
        }
        if (const auto* parameter = std::get_if<Parameter>(source)) {
            const auto slot = m_layout->intern(parameter->name, parameter->kind);
            const auto start = emit(std::get<IntegerLiteral>(call.arguments[1]));
            const auto length = emit(std::get<IntegerLiteral>(call.arguments[2]));
            // String slot IDs still namespace the slice cache even when typed reads bypass it.
            const auto* helper = m_cacheTypedReads ? "expr_substr_slot" : "expr_substr_direct";
            if (m_traced) {
                return std::format("{}_traced(context, {}, \"{}\", {}, {}, {})", helper, slot,
                    parameter->name, start, length, static_cast<int>(m_countTypedReads));
            }
            return std::format("{}{}(context, {}, \"{}\", {}, {})", helper,
                m_countTypedReads ? "_counted" : "", slot, parameter->name, start, length);
        }
        return std::nullopt;
    }

    std::string emitTracedCall(const BuiltinCall& call, std::string mark)
    {
        const auto* builtin = std::get_if<Builtin>(&call.operation);
        if (builtin && *builtin == Builtin::Substr) {
            if (const auto direct = emitDirectSubstring(call)) {
                return *direct; // Its traced helper captures the slice operands and the result.
            }
        }
        if (mark.empty()) {
            mark = markTrace();
        }
        std::vector<TraceArgument> args;
        for (const auto& argument : call.arguments) {
            const auto kind = valueKind(argument);
            const auto value = emitOperand(argument);
            const auto name = std::format("arg{}", m_nextTemporary++);
            m_body += std::format("{} {} = {};\n", cType(kind), name, value);
            args.push_back(capture(name, kind));
        }
        std::string code;
        std::string_view label;
        if (!builtin) {
            const auto field = std::get<UtcField>(call.operation);
            constexpr std::string_view labels[]{"year", "month", "day", "hour", "minute", "second"};
            label = labels[std::to_underlying(field)];
            code = std::format("expr_utc_field_traced(context, {}, {})", args[0].value, std::to_underlying(field));
        } else {
            switch (*builtin) {
            case Builtin::Now:
                label = "now";
                code = "expr_now_traced(context)";
                break;
            case Builtin::Length:
                label = "length";
                code = std::format("expr_length(context, {})", args[0].value);
                break;
            case Builtin::Substr:
                label = "substr";
                code = std::format("expr_substr(context, {}, {}, {})", args[0].value, args[1].value, args[2].value);
                break;
            case Builtin::Like:
                label = "like";
                code = std::format("expr_like(context, {}, {}, {})", args[0].value, args[1].value,
                    args.size() == 3 ? args[2].value : "\"\"");
                break;
            case Builtin::DatetimeDiff:
                label = "datetimeDiff";
                code = std::format("expr_datetime_diff_traced(context, {}, {})", args[0].value, args[1].value);
                break;
            }
        }
        const auto result = std::format("result{}", m_nextTemporary++);
        m_body += std::format("{} {} = {};\n", cType(call.kind), result, code);
        traceOperation(label, mark, std::span<const TraceArgument>(args), result, call.kind);
        return result;
    }

    std::string emitCall(const BuiltinCall& call)
    {
        if (const auto* field = std::get_if<UtcField>(&call.operation)) {
            return std::format("expr_utc_field(context, {}, {})", emitOperand(call.arguments[0]),
                std::to_underlying(*field));
        }
        switch (std::get<Builtin>(call.operation)) {
        case Builtin::Now: return "expr_now(context)";
        case Builtin::Length:
            return std::format("expr_length(context, {})", emitOperand(call.arguments[0]));
        case Builtin::Substr: {
            if (const auto direct = emitDirectSubstring(call)) {
                return *direct;
            }
            // Both bounds are literals, so their evaluation cannot affect diagnostics or ordering.
            const auto start = emit(std::get<IntegerLiteral>(call.arguments[1]));
            const auto length = emit(std::get<IntegerLiteral>(call.arguments[2]));
            return std::format("expr_substr(context, {}, {}, {})", emitOperand(call.arguments[0]), start, length);
        }
        case Builtin::DatetimeDiff:
        case Builtin::Like: {
            std::array<std::string, 3> arguments{"", "", "\"\""};
            for (std::size_t i = 0; i < call.arguments.size(); ++i) {
                const auto value = emitOperand(call.arguments[i]);
                arguments[i] = std::format("arg{}", m_nextTemporary++);
                m_body += std::format("const char* {} = {};\n", arguments[i], value);
            }
            if (std::get<Builtin>(call.operation) == Builtin::DatetimeDiff) {
                return std::format("expr_datetime_diff(context, {}, {})", arguments[0], arguments[1]);
            }
            return std::format("expr_like(context, {}, {}, {})", arguments[0], arguments[1], arguments[2]);
        }
        }
        std::unreachable();
    }

    std::string emitNode(const IntegerNegation& negation)
    {
        // Even nonzero counts of negation still normalize to 0 or 1.
        const auto mark = markTrace();
        const auto value = emitOperand(negation.operand);
        const auto label = negation.odd ? "!" : "!!";
        if (!m_traced) {
            return std::format("{}({})", label, value);
        }
        const auto operand = capture(value, valueKind(negation.operand));
        const auto result = std::format("result{}", m_nextTemporary++);
        m_body += std::format("int64_t {} = {}({});\n", result, label, operand.value);
        traceOperation(label, mark, {operand}, result, ValueKind::Integer);
        return result;
    }

    template <class Operand>
    std::string emitNode(const IntegerComparison<Operand>& comparison)
    {
        if (!std::ranges::any_of(comparison.steps, [](const auto& step) { return step.cacheSlot.has_value(); })) {
            return emitFold(comparison);
        }

        const auto result = std::format("result{}", m_nextTemporary++);
        m_body += std::format("int64_t {};\n", result);
        std::vector<std::string> marks(m_traced ? comparison.steps.size() : 0);
        // A left fold's outermost comparison is the last step. Probe from the outside in;
        // on a hit, jump over the whole matching prefix, including all of its operands.
        // Flat labels keep even a long chain from nesting generated C blocks.
        for (auto index = comparison.steps.size(); index > 0; --index) {
            if (const auto slot = comparison.steps[index - 1].cacheSlot) {
                if (m_traced) {
                    auto& mark = marks[index - 1];
                    mark = markTrace();
                    m_body += std::format("{} = expr_probe_operation_traced(context, {});\nif ({} >= 0) {{\n",
                        result, *slot, result);
                    traceOperation(operationLabel(comparison.steps[index - 1].operation), mark, {}, result,
                        ValueKind::Integer, true /* skipped */);
                    m_body += std::format("goto {}_step{};\n}}\n", result, index - 1);
                } else {
                    m_body += std::format("{} = expr_probe_operation(context, {});\nif ({} >= 0) goto {}_step{};\n",
                        result, *slot, result, result, index - 1);
                }
            }
        }

        const auto baseMark = markTrace();
        auto kind = valueKind(comparison.first);
        auto left = std::format("left{}", m_nextTemporary++);
        const auto first = emitOperand(comparison.first);
        m_body += std::format("{} {} = {};\n", cType(kind), left, first);
        for (std::size_t index = 0; index < comparison.steps.size(); ++index) {
            const auto& step = comparison.steps[index];
            const auto rightKind = valueKind(step.right);
            const auto right = std::format("right{}", m_nextTemporary++);
            const auto leftArg = capture(left, kind);
            const auto value = emitOperand(step.right);
            m_body += std::format("{} {} = {};\n", cType(rightKind), right, value);
            const auto rightArg = capture(right, rightKind);
            m_body += std::format("{} = {};\n", result, emitOperation(step.operation, kind, rightKind, left, right));
            if (m_traced) {
                traceOperation(operationLabel(step.operation), step.cacheSlot ? marks[index] : baseMark,
                    {leftArg, rightArg}, result, ValueKind::Integer);
            }
            if (step.cacheSlot) {
                m_body += std::format("expr_store_operation(context, {}, {});\n{}_step{}: ;\n", *step.cacheSlot,
                    result, result, index);
            }
            left = result;
            kind = ValueKind::Integer;
        }
        return result;
    }

    template <LogicalOperator operation, class Operand>
    std::string emitNode(const IntegerLogical<operation, Operand>& logical)
    {
        if (m_traced) {
            return emitTracedLogical(logical);
        }
        const auto result = std::format("result{}", m_nextTemporary++);
        const auto first = emitOperand(logical.first);
        m_body += std::format("int64_t {} = !!({});\n", result, first);
        for (const auto& operand : logical.rest) {
            m_body += std::format("if ({}{}) {{\n", operation == LogicalOperator::And ? "" : "!", result);
            // Emit any statements for the operand inside the short-circuit guard.
            const auto value = emitOperand(operand);
            m_body += std::format("{} = !!({});\n}}\n", result, value);
        }
        return result;
    }

    template <LogicalOperator operation, class Operand>
    std::string emitTracedLogical(const IntegerLogical<operation, Operand>& logical)
    {
        const auto mark = markTrace();
        const auto first = emitOperand(logical.first);
        auto left = capture(first, valueKind(logical.first));
        const auto result = std::format("result{}", m_nextTemporary++);
        m_body += std::format("int64_t {} = !!({});\n", result, left.value);
        constexpr auto label = operation == LogicalOperator::And ? "and" : "or";
        for (auto operand = logical.rest.begin(); operand != logical.rest.end(); ++operand) {
            m_body += std::format("if ({}{}) {{\n", operation == LogicalOperator::And ? "" : "!", result);
            const auto right = capture(emitOperand(*operand), valueKind(*operand));
            m_body += std::format("{} = !!({});\n", result, right.value);
            traceOperation(label, mark, {left, right}, result, ValueKind::Integer);
            m_body += "} else {\n";
            traceOperation(label, mark, {left, TraceArgument{}}, result, ValueKind::Integer);
            m_body += "}\n";
            if (std::next(operand) != logical.rest.end()) {
                left = capture(result, ValueKind::Integer);
            }
        }
        return result;
    }

    std::string emitNode(const ConditionalExpression& conditional)
    {
        const auto mark = markTrace();
        const auto result = std::format("result{}", m_nextTemporary++);
        const auto condition = emitOperand(conditional->condition);
        const auto conditionArg = capture(condition, valueKind(conditional->condition));
        m_body += std::format("{} {};\nif ({}) {{\n", cType(conditional->kind), result, conditionArg.value);
        // Emit each branch's statements within its own block.
        const auto whenTrue = emitOperand(conditional->whenTrue);
        const auto trueArg = capture(whenTrue, valueKind(conditional->whenTrue));
        m_body += std::format("{} = {};\n", result, trueArg.value);
        traceOperation("?:", mark, {conditionArg, trueArg, TraceArgument{}}, result, conditional->kind);
        m_body += "} else {\n";
        const auto whenFalse = emitOperand(conditional->whenFalse);
        const auto falseArg = capture(whenFalse, valueKind(conditional->whenFalse));
        m_body += std::format("{} = {};\n", result, falseArg.value);
        traceOperation("?:", mark, {conditionArg, TraceArgument{}, falseArg}, result, conditional->kind);
        m_body += "}\n";
        return result;
    }

    template <class Fold>
    std::string emitFold(const Fold& fold)
    {
        const auto mark = markTrace();
        auto kind = valueKind(fold.first);
        auto result = std::format("result{}", m_nextTemporary++);
        const auto first = emitOperand(fold.first);
        m_body += std::format("{} {} = {};\n", cType(kind), result, first);
        std::array<std::string, 3> rightTemporaries;
        for (const auto& step : fold.steps) {
            const auto rightKind = valueKind(step.right);
            auto& right = rightTemporaries[std::to_underlying(rightKind)];
            if (right.empty()) {
                right = std::format("right{}", m_nextTemporary++);
                m_body += std::format("{} {};\n", cType(rightKind), right);
            }
            const auto nextKind = operationKind(step.operation, kind, rightKind);
            auto destination = result;
            if (nextKind != kind) {
                destination = std::format("result{}", m_nextTemporary++);
                m_body += std::format("{} {};\n", cType(nextKind), destination);
            }
            // Materialize operands in source order before using them in C operators or helpers.
            const auto leftArg = capture(result, kind);
            const auto value = emitOperand(step.right);
            m_body += std::format("{} = {};\n", right, value);
            const auto rightArg = capture(right, rightKind);
            m_body += std::format("{} = {};\n", destination,
                emitOperation(step.operation, kind, rightKind, result, right, m_traced));
            traceOperation(operationLabel(step.operation), mark, {leftArg, rightArg}, destination, nextKind);
            result = std::move(destination);
            kind = nextKind;
        }
        return result;
    }

    TypedLayout* m_layout;
    bool m_cacheTypedReads;
    bool m_countTypedReads;
    bool m_traced;
    std::string m_body;
    std::size_t m_nextTemporary = 0;
};

std::string generateSourceImpl(std::string_view expression, TypedLayout* layout, OperationRegistry* operations,
    EmissionOptions options)
{
    auto parsed = parse(expression);
    if (operations && options.controls.cacheOperations) {
        operations->plan(parsed);
    }
    const auto body = BodyEmitter(layout, options).emitBody(parsed, expression, options.tracedRule);
    return std::format("{}{}int64_t {}(void* context) {{\n{}}}\n", runtimeDeclarations(),
        options.tracedRule ? traceDeclarations() : "", entryName, body);
}

TccProgram compileExpressionImpl(std::string_view expression, TypedLayout* layout, OperationRegistry* operations,
    EmissionOptions options)
{
    const auto source = generateSourceImpl(expression, layout, operations, options);
    return TccProgram(source.c_str(), entryName, options.tracedRule.has_value());
}

} // namespace

void engineBuildAnchor()
{
}

std::size_t TypedLayout::intern(std::string_view name, ValueKind kind)
{
    auto& typedSlots = slots[std::to_underlying(kind)];
    if (const auto found = typedSlots.find(name); found != typedSlots.end()) {
        return found->second;
    }
    return typedSlots.emplace(std::string(name), typedSlots.size()).first->second;
}

std::array<std::size_t, 3> TypedLayout::sizes() const noexcept
{
    return {slots[0].size(), slots[1].size(), slots[2].size()};
}

TccProgram compileExpression(std::string_view expression)
{
    return compileExpressionImpl(expression, nullptr, nullptr, {});
}

TccProgram compileExpression(std::string_view expression, TypedLayout& layout, bool countTypedReads)
{
    return compileExpressionImpl(expression, &layout, nullptr, {.controls = {.countTypedReads = countTypedReads}});
}

TccProgram compileExpression(std::string_view expression, TypedLayout& layout, OperationRegistry& operations,
    EmissionOptions options)
{
    return compileExpressionImpl(expression, &layout, &operations, options);
}

std::string generateSource(std::string_view expression)
{
    TypedLayout layout;
    OperationRegistry operations;
    return generateSourceImpl(expression, &layout, &operations, {});
}

} // namespace Expr::detail
