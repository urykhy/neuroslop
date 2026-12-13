#pragma once

#include "calculator.hpp"

#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace Expr::bench {

inline std::map<std::string, std::string> fixtureRules()
{
    return {
        {"expr1", "user.age >= 18 and user.active == 1"},
        {"expr2", R"(user.role == "admin")"},
        {"expr3", "length(user.name) > 3"},
        {"expr4", R"(substr(user.email, 0, 5) == "admin")"},
        {"expr5", R"(event.time > "2023-01-01 00:00:00")"},
        {"expr6", R"(event.time + 3600 >= "2023-10-01 13:00:00")"},
        {"expr7", "year(event.time) == 2023 and month(event.time) == 10"},
        {"expr8", "datetimeDiff(event.end_time, event.start_time) > 60"},
        {"expr9", R"(user.role == "super" or user.role == "admin")"},
        {"expr10", R"(not (user.status == "banned") and user.score > 50)"},
        {"expr11", R"((user.role == "admin" or user.score > 90) and year(event.time) == 2023 and length(user.name) < 20)"},
        {"expr12", R"(user.tier != "free")"},
    };
}

inline UserParams fixtureParams()
{
    return {
        {"user", {{"age", 25}, {"active", 1}, {"role", "admin"}, {"name", "Alice"}, {"email", "admin@example.com"},
                     {"status", "active"}, {"score", 85}, {"tier", "premium"}}},
        {"event", {{"time", "2023-10-01 12:00:00"}, {"start_time", "2023-10-01 10:00:00"},
                      {"end_time", "2023-10-01 12:30:00"}}},
    };
}

inline const std::vector<std::string_view> fixtureMatches{
    "expr1", "expr10", "expr11", "expr12", "expr2", "expr3", "expr4", "expr5", "expr6", "expr7", "expr8", "expr9",
};

} // namespace Expr::bench
