#pragma once

#include "parser.hpp"

#include <cstddef>
#include <string>
#include <unordered_map>

namespace Expr::detail {

// Shares typed structural identities (and the slots of eligible predicates) across a ruleset.
class OperationRegistry {
public:
    void plan(Expression& expression);
    std::size_t size() const noexcept { return slots.size(); }

private:
    friend class CachePlanner;
    std::unordered_map<std::string, std::size_t> nodes;
    std::unordered_map<std::size_t, std::size_t> slots;
};

} // namespace Expr::detail
