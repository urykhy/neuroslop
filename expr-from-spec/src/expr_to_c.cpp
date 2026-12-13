#include "engine.hpp"

#include <exception>
#include <iostream>

int main(int argc, char** argv)
{
    if (argc != 2) {
        std::cerr << "Usage: expr-to-c EXPRESSION\n";
        return 2;
    }
    try {
        std::cout << Expr::detail::generateSource(argv[1]);
        return std::cout ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "expr-to-c: " << error.what() << '\n';
        return 1;
    }
}
