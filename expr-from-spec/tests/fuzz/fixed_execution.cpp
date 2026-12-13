#include "execution_input.hpp"

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size)
{
    if (size > Expr::fuzz::maxInputSize) {
        return 0;
    }
    static const std::map<std::string, std::string> rules{
        {"a", R"(p.flag == 0 or p.n + (0 + 1) != 0)"},
        {"b", R"(p.flag == 0 or double(p.x) > .5)"},
        {"c", R"(p.flag == 0 or like(p.text,p.pattern,p.escape))"},
        {"d", R"(p.flag == 0 or year(p.time) == year(now()))"},
        {"e", R"(p.flag == 0 or substr(p.text,0,2) == "ab")"},
        {"f", R"(p.flag == 0 or like(p.text,p.pattern,p.escape))"},
    };
    static const Expr::Calculator untraced(rules);
    static const Expr::Calculator traced(rules, {.trace = true, .traceBudget = 4096});
    const std::string_view input(reinterpret_cast<const char*>(data), size);
    Expr::fuzz::checkParity(untraced, traced, Expr::fuzz::decodeParams(input));
    return 0;
}
