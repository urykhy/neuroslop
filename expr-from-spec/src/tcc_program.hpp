#pragma once

#include "evaluation.hpp"

#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string_view>

struct TCCState;

namespace Expr {
class Calculator;
}

namespace Expr::detail {

// Includes the C types used by the registered helper prototypes.
const char* runtimeDeclarations() noexcept;
const char* traceDeclarations() noexcept;

class TccLoadError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class TccProgram {
public:
    // Source must be trusted C, and the named entry must have signature int64_t(void*).
    TccProgram(const char* source, const char* entryName, bool includeTraceHelpers = false);
    ~TccProgram();

    // Parameters are borrowed only while the native entry runs.
    std::int64_t operator()(EvaluationContext& context, std::string_view ruleName,
        const UserParams* params = nullptr) const;

private:
    friend class Expr::Calculator;
    using Entry = std::int64_t (*)(void*);
    struct StateDeleter {
        void operator()(TCCState* state) const noexcept;
    };

    std::unique_ptr<TCCState, StateDeleter> state;
    Entry entry = nullptr;
};

} // namespace Expr::detail
