#include "execution_input.hpp"
#include "lexer.hpp"
#include "parser.hpp"

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size)
{
    if (size > Expr::fuzz::maxInputSize) {
        return 0;
    }
    std::string_view input(reinterpret_cast<const char*>(data), size);
    const auto expression = Expr::fuzz::takeLine(input);
    try {
        Expr::detail::parse(expression);
    } catch (const Expr::detail::LexError&) {
        return 0;
    } catch (const Expr::detail::ParseError&) {
        return 0;
    }
    // A validated expression must load in both modes. Do not mask TCC failures.
    const std::map<std::string, std::string> rules{{"a", std::string(expression)}, {"b", std::string(expression)}};
    const Expr::Calculator untraced(rules);
    const Expr::Calculator traced(rules, {.trace = true, .traceBudget = 4096});
    Expr::fuzz::checkParity(untraced, traced, Expr::fuzz::decodeParams(input));
    return 0;
}
