#include "engine.hpp"
#include "lexer.hpp"
#include "parser.hpp"

#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <string_view>

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size)
{
    if (size > 1024) {
        return 0;
    }
    const std::string_view input(reinterpret_cast<const char*>(data), size);
    try {
        // The same load frontend as expr-to-c. Do not compile or execute generated C here.
        const auto generated = Expr::detail::generateSource(input);
        if (!generated.contains("int64_t expr_entry(void* context)")) {
            std::abort();
        }
    } catch (const Expr::detail::LexError&) {
        // Input can be arbitrary bytes rather than a valid expression.
    } catch (const Expr::detail::ParseError&) {
        // Includes documented type and nesting rejections.
    }
    return 0;
}
