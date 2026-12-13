#pragma once

#include "calculator.hpp"
#include "tcc_program.hpp"

#include <array>
#include <cstddef>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace Expr::detail {

// Link anchor for the bootstrap smoke test; not part of the calculator API.
void engineBuildAnchor();

enum class ValueKind;
class OperationRegistry;

class TypedLayout {
public:
    std::size_t intern(std::string_view name, ValueKind kind);
    std::array<std::size_t, 3> sizes() const noexcept;

private:
    std::array<std::map<std::string, std::size_t, std::less<>>, 3> slots;
};

TccProgram compileExpression(std::string_view expression);
TccProgram compileExpression(std::string_view expression, TypedLayout& layout, bool countTypedReads = false);

struct ExecutionControls {
    bool cacheTypedReads = true;
    bool cacheOperations = true;
    bool countTypedReads = false;
};

struct EmissionOptions {
    ExecutionControls controls;
    std::optional<std::string_view> tracedRule;
};

TccProgram compileExpression(std::string_view expression, TypedLayout& layout, OperationRegistry& operations,
    EmissionOptions options = {});

// Emit a standalone rule as it would be loaded in a one-rule calculator; do not invoke libtcc.
std::string generateSource(std::string_view expression);

struct CalculatorAccess {
    static Calculator load(const std::map<std::string, std::string>& rules, ExecutionControls controls,
        CalculatorOptions options = {});
    static Calculator loadWithTypedReadCounters(const std::map<std::string, std::string>& rules);
    static void prepare(const Calculator& calculator, EvaluationContext& context);
    // Internal warm evaluator. Prepare first, and never change the input or ruleset between sweeps.
    static std::vector<std::string_view> evaluatePrepared(const Calculator& calculator, const UserParams& params,
        EvaluationContext& context);
};

} // namespace Expr::detail
