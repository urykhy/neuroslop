#include "cache_plan.hpp"

#include <bit>
#include <format>
#include <iterator>
#include <utility>

namespace Expr::detail {

class CachePlanner {
public:
    explicit CachePlanner(OperationRegistry& registry) : m_registry(registry) {}

    struct Identity {
        std::size_t id;
        ValueKind kind;
        bool textDerived;
    };

    template <class Operand>
    Identity describe(Operand& operand)
    {
        return std::visit([this](auto& node) { return this->describeNode(node); }, operand);
    }

private:
    Identity intern(ValueKind kind, bool textDerived, std::string key)
    {
        // Full tagged keys are compared for equality, not just their hashes. Child IDs
        // keep keys bounded per binary step, even for long flat chains.
        const auto id = m_registry.nodes.try_emplace(std::move(key), m_registry.nodes.size()).first->second;
        return {id, kind, textDerived};
    }

    std::size_t slot(Identity identity)
    {
        return m_registry.slots.try_emplace(identity.id, m_registry.slots.size()).first->second;
    }

    Identity describeNode(IntegerLiteral node)
    {
        return intern(ValueKind::Integer, false, std::format("i:{}", node.value));
    }

    Identity describeNode(DoubleLiteral node)
    {
        return intern(ValueKind::Double, false, std::format("d:{}", std::bit_cast<std::uint64_t>(node.value)));
    }

    Identity describeNode(const StringLiteral& node)
    {
        return intern(ValueKind::String, true, "s:" + node.value);
    }

    Identity describeNode(Parameter node)
    {
        return intern(node.kind, node.kind == ValueKind::String,
            std::format("p:{}:{}", std::to_underlying(node.kind), node.name));
    }

    Identity describeNode(GroupedExpression& node) { return describe(node->expression); }

    Identity describeNode(CallExpression& node)
    {
        const auto code = std::visit([](auto op) { return std::to_underlying(op); }, node->operation);
        std::string key = std::format("f:{}:{}:{}", node->operation.index(), code, std::to_underlying(node->kind));
        auto textDerived = node->kind == ValueKind::String;
        for (auto& argument : node->arguments) {
            const auto arg = describe(argument);
            std::format_to(std::back_inserter(key), ":{}", arg.id);
            textDerived |= arg.textDerived;
        }
        const auto identity = intern(node->kind, textDerived, std::move(key));
        if (const auto* builtin = std::get_if<Builtin>(&node->operation); builtin && *builtin == Builtin::Like) {
            node->cacheSlot = slot(identity);
        }
        return identity;
    }

    Identity describeNode(Arithmetic& node)
    {
        auto left = describe(node.first);
        for (auto& step : node.steps) {
            const auto right = describe(step.right);
            const auto kind = arithmeticResultKind(left.kind, right.kind);
            left = intern(kind, left.textDerived || right.textDerived,
                std::format("a:{}:{}:{}:{}", std::to_underlying(step.operation), std::to_underlying(kind), left.id,
                    right.id));
        }
        return left;
    }

    template <class Operand>
    Identity describeNode(IntegerComparison<Operand>& node)
    {
        auto left = describe(node.first);
        for (auto& step : node.steps) {
            const auto right = describe(step.right);
            left = intern(ValueKind::Integer, left.textDerived || right.textDerived,
                std::format("c:{}:{}:{}", std::to_underlying(step.operation), left.id, right.id));
            if (left.textDerived) {
                step.cacheSlot = slot(left);
            }
        }
        return left;
    }

    Identity describeNode(IntegerNegation& node)
    {
        const auto operand = describe(node.operand);
        return intern(ValueKind::Integer, operand.textDerived, std::format("n:{}:{}", node.odd, operand.id));
    }

    template <LogicalOperator operation, class Operand>
    Identity describeNode(IntegerLogical<operation, Operand>& node)
    {
        auto left = describe(node.first);
        for (auto& operand : node.rest) {
            const auto right = describe(operand);
            left = intern(ValueKind::Integer, left.textDerived || right.textDerived,
                std::format("l:{}:{}:{}", std::to_underlying(operation), left.id, right.id));
        }
        return left;
    }

    Identity describeNode(ConditionalExpression& node)
    {
        const auto condition = describe(node->condition);
        const auto whenTrue = describe(node->whenTrue);
        const auto whenFalse = describe(node->whenFalse);
        return intern(node->kind, condition.textDerived || whenTrue.textDerived || whenFalse.textDerived,
            std::format("t:{}:{}:{}:{}", std::to_underlying(node->kind), condition.id, whenTrue.id, whenFalse.id));
    }

    OperationRegistry& m_registry;
};

void OperationRegistry::plan(Expression& expression)
{
    CachePlanner(*this).describe(expression);
}

} // namespace Expr::detail
