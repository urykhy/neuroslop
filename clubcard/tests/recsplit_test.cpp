#include "recsplit_bitmap.hpp"

#include <iostream>

int main()
{
    using namespace demo;
    try {
        const Clubcard::Dataset empty;
        RecSplitBitmap empty_index(empty, std::pmr::get_default_resource());
        if (empty_index.contains_known("unknown")) throw std::logic_error("empty index returned a hit");

        for (const unsigned n : {1u, 2u, 7u, 8u, 9u, 63u, 64u, 65u, 257u, 4096u}) {
            std::vector<std::string> keys;
            for (unsigned i = 0; i < n; ++i) keys.push_back(std::string("key\0", 4) + std::to_string(i));
            // Repeat with one bitmap per bit of an input ordinal. Across
            // these builds every key has a distinct label vector, so an
            // unnoticed collision between same-label keys cannot pass.
            for (int bit = 0; bit < std::bit_width(n); ++bit) {
                Clubcard::Dataset dataset;
                for (unsigned i = 0; i < n; ++i)
                    dataset[i % Clubcard::blocks].push_back({keys[i], bool(i & (1u << bit)), false});
                RecSplitBitmap index(dataset, std::pmr::get_default_resource());
                for (const auto& block : dataset)
                    for (const auto& sample : block)
                        if (index.contains_known(sample.key) != sample.member)
                            throw std::logic_error("RecSplit failed at size " + std::to_string(n));
            }
        }

        Clubcard::Dataset duplicate;
        duplicate[0] = {{"key", false, false}, {"key", true, false}};
        try {
            RecSplitBitmap index(duplicate, std::pmr::get_default_resource());
        } catch (const std::runtime_error&) {
            return 0;
        }
        throw std::logic_error("duplicate keys were accepted");
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
