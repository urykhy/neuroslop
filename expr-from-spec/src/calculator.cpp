#include "calculator.hpp"

#include "cache_plan.hpp"
#include "engine.hpp"

#include <format>

namespace Expr {
namespace {

std::string formatRuleError(std::string_view ruleName, std::string_view diagnostic)
{
    auto message = std::format("rule '{}': {}", ruleName, diagnostic);
    if (!message.contains('\0')) {
        return message;
    }

    // what() is NUL-terminated; keep the original bytes in the error fields.
    std::string escaped;
    escaped.reserve(message.size());
    for (const char byte : message) {
        if (byte == '\0') {
            escaped += "\\0";
        } else {
            escaped += byte;
        }
    }
    return escaped;
}

} // namespace

LoadError::LoadError(std::string_view ruleName, std::string_view diagnostic)
    : std::runtime_error(formatRuleError(ruleName, diagnostic)),
      failingRuleName(ruleName), loadDiagnostic(diagnostic)
{
}

EvaluationError::EvaluationError(std::string_view ruleName, std::string_view diagnostic)
    : std::runtime_error(formatRuleError(ruleName, diagnostic)),
      failingRuleName(ruleName), evaluationDiagnostic(diagnostic)
{
}

struct Calculator::Rule {
    Rule(const std::string& name, std::string_view expression, detail::TypedLayout& layout,
        detail::OperationRegistry& operations, CalculatorOptions options, const detail::ExecutionControls& controls)
        : name(name), program(detail::compileExpression(expression, layout, operations,
              {.controls = controls, .tracedRule = options.trace ? std::optional<std::string_view>(name) : std::nullopt}))
    {
    }

    std::string name;
    detail::TccProgram program;
};

Calculator::Calculator(const std::map<std::string, std::string>& definitions, CalculatorOptions options)
    : Calculator(definitions, options, {})
{
}

Calculator::Calculator(const std::map<std::string, std::string>& definitions, CalculatorOptions options,
    const detail::ExecutionControls& controls)
    : traceBudget(options.trace ? options.traceBudget : 0)
{
    detail::TypedLayout layout;
    detail::OperationRegistry operations;
    // Map iteration supplies lexicographic order. If a rule fails, unwinding
    // destroys any programs already loaded and no calculator is published.
    for (const auto& [name, expression] : definitions) {
        try {
            rules.emplace_back(name, expression, layout, operations, options, controls);
        } catch (const std::runtime_error& error) {
            throw LoadError(name, error.what());
        }
    }
    if (controls.cacheTypedReads) {
        typedSlotCounts = layout.sizes();
    }
    operationSlots = operations.size();
}

Calculator::~Calculator() = default;
Calculator::Calculator(Calculator&&) noexcept = default;
Calculator& Calculator::operator=(Calculator&&) noexcept = default;

std::vector<std::string_view> Calculator::process(const UserParams& params) const &
{
    EvaluationContext context;
    return process(params, context);
}

std::vector<std::string_view> Calculator::process(const UserParams& params, EvaluationContext& context) const &
{
    prepare(context);
    return evaluatePrepared(params, context);
}

void Calculator::prepare(EvaluationContext& context) const
{
    context.prepareBatch(typedSlotCounts, operationSlots, traceBudget);
}

std::vector<std::string_view> Calculator::evaluatePrepared(const UserParams& params, EvaluationContext& context) const
{
    std::vector<std::string_view> matches;
    matches.reserve(rules.size());

    // All entries in this sweep borrow the same inputs. A failure stops the
    // sweep, so successful entries never have a diagnostic to clear between them.
    struct BatchBinding {
        const UserParams*& borrowed;
        ~BatchBinding() { borrowed = nullptr; }
    };
    context.currentDiagnostic.reset();
    const BatchBinding binding{context.currentParams};
    binding.borrowed = &params;
    for (const auto& rule : rules) {
        const auto result = rule.program.entry(&context);
        if (context.currentDiagnostic) {
            throw EvaluationError(rule.name, context.diagnostic());
        }
        if (result != 0) {
            matches.emplace_back(rule.name);
        }
    }
    return matches;
}

Calculator detail::CalculatorAccess::loadWithTypedReadCounters(const std::map<std::string, std::string>& rules)
{
    return load(rules, {.countTypedReads = true});
}

Calculator detail::CalculatorAccess::load(const std::map<std::string, std::string>& rules, ExecutionControls controls,
    CalculatorOptions options)
{
    return Calculator(rules, options, controls);
}

void detail::CalculatorAccess::prepare(const Calculator& calculator, EvaluationContext& context)
{
    calculator.prepare(context);
}

std::vector<std::string_view> detail::CalculatorAccess::evaluatePrepared(const Calculator& calculator,
    const UserParams& params, EvaluationContext& context)
{
    return calculator.evaluatePrepared(params, context);
}

} // namespace Expr
