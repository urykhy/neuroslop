#pragma once

#include "evaluation.hpp"

#include <array>
#include <cstddef>
#include <list>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace Expr {

namespace detail {
struct CalculatorAccess;
struct ExecutionControls;
}

class LoadError : public std::runtime_error {
public:
    LoadError(std::string_view ruleName, std::string_view diagnostic);

    std::string_view ruleName() const noexcept { return failingRuleName; }
    std::string_view diagnostic() const noexcept { return loadDiagnostic; }

private:
    std::string failingRuleName;
    std::string loadDiagnostic;
};

struct CalculatorOptions {
    bool trace = false;
    std::size_t traceBudget = detail::defaultTraceBudget;
};

class Calculator {
public:
    explicit Calculator(const std::map<std::string, std::string>& rules, CalculatorOptions options = {});
    ~Calculator();

    Calculator(const Calculator&) = delete;
    Calculator& operator=(const Calculator&) = delete;
    Calculator(Calculator&&) noexcept;
    Calculator& operator=(Calculator&&) noexcept;

    // Views borrow rule names from this calculator. Keep it alive and do not
    // move from or assign to it while using the views.
    std::vector<std::string_view> process(const UserParams& params) const &;
    std::vector<std::string_view> process(const UserParams& params) const && = delete;

    // Reuse the context across batches, but use separate contexts for concurrent calls.
    std::vector<std::string_view> process(const UserParams& params, EvaluationContext& context) const &;
    std::vector<std::string_view> process(const UserParams& params, EvaluationContext& context) const && = delete;

private:
    friend struct detail::CalculatorAccess;
    Calculator(const std::map<std::string, std::string>& rules, CalculatorOptions options,
        const detail::ExecutionControls& controls);
    void prepare(EvaluationContext& context) const;
    std::vector<std::string_view> evaluatePrepared(const UserParams& params, EvaluationContext& context) const;
    struct Rule;
    std::list<Rule> rules;
    std::array<std::size_t, 3> typedSlotCounts{};
    std::size_t operationSlots = 0;
    std::size_t traceBudget = 0;
};

} // namespace Expr
