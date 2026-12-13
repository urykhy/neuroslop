#include "tcc_program.hpp"

#include "utc.hpp"

#include <libtcc.h>

#include <cassert>
#include <cmath>
#include <cstring>
#include <format>
#include <limits>
#include <string>
#include <type_traits>
#include <utility>

namespace Expr::detail {

struct RuntimeAccess {
    static const UserParams* params(const EvaluationContext& context) noexcept
    {
        return context.currentParams;
    }

    static const char* ownString(EvaluationContext& context, std::string value)
    {
        return context.ownedStrings.emplace_back(std::move(value)).c_str();
    }

    template <class Value>
    static auto& typedSlots(EvaluationContext& context) noexcept
    {
        if constexpr (std::is_same_v<Value, std::int64_t>) {
            return context.integerSlots;
        } else if constexpr (std::is_same_v<Value, double>) {
            return context.doubleSlots;
        } else {
            static_assert(std::is_same_v<Value, const char*>);
            return context.stringSlots;
        }
    }

    static TypedReadCounts& typedReadCounts(EvaluationContext& context) noexcept { return context.typedReadCounts; }
    static OperationCache& operationCache(EvaluationContext& context) noexcept { return context.operationCache; }
    static bool hasDiagnostic(const EvaluationContext& context) noexcept { return context.currentDiagnostic.has_value(); }
    static TraceState& trace(EvaluationContext& context) noexcept { return context.traceState; }

    static std::chrono::sys_seconds readClock(const EvaluationContext& context)
    {
        using namespace std::chrono;
        return context.clock ? context.clock() : floor<seconds>(system_clock::now());
    }

    static bool startClockSample(EvaluationContext& context) noexcept
    {
        return !std::exchange(context.clockSampled, true);
    }

    static std::optional<std::int64_t>& batchEpoch(EvaluationContext& context) noexcept { return context.batchEpoch; }
    static UtcCache& utcCache(EvaluationContext& context) noexcept { return context.utcCache; }
    static auto& substrings(EvaluationContext& context) noexcept { return context.substrings; }

    static void recordDiagnostic(EvaluationContext& context, std::string_view diagnostic) noexcept
    {
        auto& current = context.currentDiagnostic;
        if (current) {
            return;
        }
        current.emplace();
        try {
            current->assign(diagnostic);
        } catch (...) {
            // An engaged, empty diagnostic still signals failure, even without allocation.
        }
    }
};

TraceLine& TraceLine::value(const TraceValue& value)
{
    switch (value.kind) {
    case 0: return add(std::format("{}", value.integer));
    case 1: return add(std::format("{}", value.real));
    case 2:
        add("\"");
        // Stop walking a large input as soon as the remaining budget is exceeded.
        for (auto cursor = value.text; *cursor; ++cursor) {
            escape(static_cast<unsigned char>(*cursor));
        }
        return add("\"");
    case -2: return add("<skipped>");
    default: return add("<unavailable>");
    }
}

namespace {

using std::int64_t;
using std::uint64_t;

#define EXPR_RUNTIME_SYMBOL(result, name, args) extern "C" result name args noexcept;
#include "runtime_symbols.inc"
#include "trace_symbols.inc"
#undef EXPR_RUNTIME_SYMBOL

extern "C" int64_t expr_fail(void* context, const char* diagnostic) noexcept
{
    RuntimeAccess::recordDiagnostic(*static_cast<EvaluationContext*>(context), diagnostic);
    return 0;
}

extern "C" uint64_t expr_trace_mark(void* opaque) noexcept
{
    return RuntimeAccess::trace(*static_cast<EvaluationContext*>(opaque)).events.size();
}

extern "C" int64_t expr_trace_available(void* opaque) noexcept
{
    return !RuntimeAccess::hasDiagnostic(*static_cast<EvaluationContext*>(opaque));
}

extern "C" void expr_trace_operation(void* opaque, const char* expression, uint64_t firstEvent,
    const TraceValue* args, int64_t argCount, const TraceValue* result) noexcept
{
    auto& trace = RuntimeAccess::trace(*static_cast<EvaluationContext*>(opaque));
    if (trace.truncated) {
        return;
    }
    try {
        TraceLine line(trace.remaining);
        line.add("expression=").quote(expression).add(" | args=");
        if (argCount < 0) {
            line.add("<skipped>");
        } else {
            line.add("[");
            for (int64_t index = 0; index < argCount; ++index) {
                if (index != 0) {
                    line.add(", ");
                }
                line.value(args[index]);
            }
            line.add("]");
        }
        line.add(" | result=").value(*result).caches(trace, firstEvent);
        trace.append(std::move(line).take());
    } catch (...) {
        trace.truncated = true;
    }
}

extern "C" void expr_trace_rule(void* opaque, const char* name, uint64_t nameSize,
    const char* expression, uint64_t expressionSize, int64_t result) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto& trace = RuntimeAccess::trace(context);
    if (!trace.truncated) {
        try {
            TraceLine line(trace.remaining);
            line.add("rule=").quote(std::string_view(name, nameSize))
                .add(" | expression=").quote(std::string_view(expression, expressionSize));
            if (RuntimeAccess::hasDiagnostic(context)) {
                line.add(" | error=").quote(context.diagnostic());
            } else {
                line.add(" | result=").value({0, result, 0, nullptr});
            }
            line.caches(trace, 0);
            trace.append(std::move(line).take());
        } catch (...) {
            trace.truncated = true;
        }
    }
    trace.endRule();
}

// Return a diagnostic on failure and leave the output untouched.
const char* truncateToInt64(double number, int64_t& result) noexcept
{
    if (!std::isfinite(number)) {
        return "non-finite number";
    }
    const auto truncated = std::trunc(number);
    // The upper bound is exclusive: INT64_MAX rounds to 2^63 as a double.
    if (truncated < -0x1p63 || truncated >= 0x1p63) {
        return "number out of int64 range";
    }
    result = static_cast<int64_t>(truncated);
    return nullptr;
}

extern "C" int64_t expr_double_to_int64(void* context, double number) noexcept
{
    int64_t result = 0;
    if (const auto* diagnostic = truncateToInt64(number, result)) {
        return expr_fail(context, diagnostic);
    }
    return result;
}

template <class Result, class Convert>
Result readParameter(EvaluationContext& context, const char* name, Result fallback,
    std::string_view exceptionDiagnostic, Convert convert) noexcept
{
    const auto fail = [&](std::string_view reason) {
        RuntimeAccess::recordDiagnostic(context, std::format("parameter '{}': {}", name, reason));
        return fallback;
    };

    try {
        const auto* params = RuntimeAccess::params(context);
        if (!params) {
            return fail("no parameters bound");
        }
        const std::string_view parameter(name);
        const auto dot = parameter.find('.');
        const auto source = params->find(std::string(parameter.substr(0, dot)));
        if (source == params->end()) {
            return fail("missing source");
        }
        const auto* object = source->second.get_if<glz::generic_i64::object_t>();
        if (!object) {
            return fail("source is not an object");
        }
        const auto key = parameter.substr(dot == std::string_view::npos ? parameter.size() : dot + 1);
        const auto field = object->find(key);
        if (field == object->end()) {
            return fail("missing key");
        }
        return convert(field->second, fail);
    } catch (...) {
        RuntimeAccess::recordDiagnostic(context, exceptionDiagnostic);
        return fallback;
    }
}

template <class Number>
Number readNumber(void* opaque, const char* name) noexcept
{
    constexpr bool integerRead = std::is_same_v<Number, int64_t>;
    auto& context = *static_cast<EvaluationContext*>(opaque);
    return readParameter(context, name, Number{0},
        integerRead ? "could not read integer parameter" : "could not read double parameter",
        [](const glz::generic_i64& value, const auto& fail) -> Number {
            if (const auto* integer = value.get_if<int64_t>()) {
                return static_cast<Number>(*integer);
            }
            if (const auto* boolean = value.get_if<bool>()) {
                return static_cast<Number>(*boolean);
            }
            if (const auto* number = value.get_if<double>()) {
                if constexpr (integerRead) {
                    int64_t result = 0;
                    if (const auto* diagnostic = truncateToInt64(*number, result)) {
                        return fail(diagnostic);
                    }
                    return result;
                } else {
                    return std::isfinite(*number) ? *number : fail("non-finite number");
                }
            }
            return fail("expected an integer, boolean, or double");
        });
}

extern "C" int64_t expr_read_integer(void* context, const char* name) noexcept
{
    return readNumber<int64_t>(context, name);
}

extern "C" double expr_read_double(void* context, const char* name) noexcept
{
    return readNumber<double>(context, name);
}

extern "C" const char* expr_read_string(void* opaque, const char* name) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    // A failed read still supplies a valid C string until the native call returns.
    return readParameter(context, name, "", "could not read string parameter",
        [&](const glz::generic_i64& value, const auto& fail) -> const char* {
            if (const auto* text = value.get_if<std::string>()) {
                return text->c_str();
            }
            if (const auto* boolean = value.get_if<bool>()) {
                return RuntimeAccess::ownString(context, *boolean ? "true" : "false");
            }
            if (const auto* integer = value.get_if<int64_t>()) {
                return RuntimeAccess::ownString(context, std::format("{}.000000", *integer));
            }
            if (const auto* number = value.get_if<double>()) {
                if (!std::isfinite(*number)) {
                    return fail("non-finite number");
                }
                return RuntimeAccess::ownString(context, std::format("{:.6f}", *number));
            }
            return fail("expected a string, boolean, or number");
        });
}

template <bool counted, class Value>
Value readDirect(void* context, const char* name, Value (*read)(void*, const char*) noexcept) noexcept
{
    if constexpr (counted) {
        ++RuntimeAccess::typedReadCounts(*static_cast<EvaluationContext*>(context)).lookups;
    }
    return read(context, name);
}

extern "C" int64_t expr_read_integer_counted(void* context, const char* name) noexcept
{
    return readDirect<true>(context, name, expr_read_integer);
}

extern "C" double expr_read_double_counted(void* context, const char* name) noexcept
{
    return readDirect<true>(context, name, expr_read_double);
}

extern "C" const char* expr_read_string_counted(void* context, const char* name) noexcept
{
    return readDirect<true>(context, name, expr_read_string);
}

template <class Value>
void traceTypedRead(EvaluationContext& context, bool hit) noexcept
{
    auto& trace = RuntimeAccess::trace(context);
    if constexpr (std::is_same_v<Value, int64_t>) {
        trace.event(hit ? "Interning.integer:hit" : "Interning.integer:miss");
    } else if constexpr (std::is_same_v<Value, double>) {
        trace.event(hit ? "Interning.double:hit" : "Interning.double:miss");
    } else {
        trace.event(hit ? "Interning.string:hit" : "Interning.string:miss");
    }
}

template <bool counted, bool traced = false, class Value>
Value readSlot(void* opaque, uint64_t slot, const char* name, Value (*read)(void*, const char*) noexcept) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto& slots = RuntimeAccess::typedSlots<Value>(context);
    // The slot and the prepared slot count come from the same compiled layout.
    assert(slot < slots.size());
    auto& entry = slots[slot];
    if constexpr (traced) {
        traceTypedRead<Value>(context, entry.has_value());
    }
    if (entry) {
        if constexpr (counted) {
            ++RuntimeAccess::typedReadCounts(context).hits;
        }
        return *entry;
    }
    if constexpr (counted) {
        auto& counts = RuntimeAccess::typedReadCounts(context);
        ++counts.misses;
        ++counts.lookups;
    }
    const auto value = read(opaque, name);
    if (!RuntimeAccess::hasDiagnostic(context)) {
        entry = value;
    }
    return value;
}

extern "C" int64_t expr_read_integer_slot(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<false>(context, slot, name, expr_read_integer);
}

extern "C" double expr_read_double_slot(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<false>(context, slot, name, expr_read_double);
}

extern "C" const char* expr_read_string_slot(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<false>(context, slot, name, expr_read_string);
}

extern "C" int64_t expr_read_integer_slot_counted(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<true>(context, slot, name, expr_read_integer);
}

extern "C" double expr_read_double_slot_counted(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<true>(context, slot, name, expr_read_double);
}

extern "C" const char* expr_read_string_slot_counted(void* context, uint64_t slot, const char* name) noexcept
{
    return readSlot<true>(context, slot, name, expr_read_string);
}

extern "C" int64_t expr_read_integer_slot_traced(void* context, uint64_t slot, const char* name, int counted) noexcept
{
    return counted ? readSlot<true, true>(context, slot, name, expr_read_integer)
                   : readSlot<false, true>(context, slot, name, expr_read_integer);
}

extern "C" double expr_read_double_slot_traced(void* context, uint64_t slot, const char* name, int counted) noexcept
{
    return counted ? readSlot<true, true>(context, slot, name, expr_read_double)
                   : readSlot<false, true>(context, slot, name, expr_read_double);
}

extern "C" const char* expr_read_string_slot_traced(void* context, uint64_t slot, const char* name, int counted) noexcept
{
    return counted ? readSlot<true, true>(context, slot, name, expr_read_string)
                   : readSlot<false, true>(context, slot, name, expr_read_string);
}

extern "C" int64_t expr_probe_operation(void* opaque, uint64_t slot) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    return static_cast<int64_t>(RuntimeAccess::operationCache(context).probe(slot));
}

extern "C" int64_t expr_probe_operation_traced(void* opaque, uint64_t slot) noexcept
{
    const auto value = expr_probe_operation(opaque, slot);
    RuntimeAccess::trace(*static_cast<EvaluationContext*>(opaque)).event(value < 0 ? "OpCache:miss" : "OpCache:hit");
    return value;
}

extern "C" void expr_store_operation(void* opaque, uint64_t slot, int64_t value) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    if (!RuntimeAccess::hasDiagnostic(context)) {
        RuntimeAccess::operationCache(context).store(slot, value != 0);
    }
}

extern "C" int64_t expr_compare_strings(const char* left, const char* right) noexcept
{
    return std::strcmp(left, right);
}

extern "C" int64_t expr_length(void* context, const char* text) noexcept
{
    const auto length = std::strlen(text);
    if (!std::in_range<int64_t>(length)) {
        return expr_fail(context, "string length out of int64 range");
    }
    return static_cast<int64_t>(length);
}

std::string_view substring(std::string_view source, int64_t start, int64_t length) noexcept
{
    if (start < 0 || length <= 0 || std::cmp_greater_equal(start, source.size())) {
        return {};
    }
    // The parser emits nonnegative bounds. Clamp before converting to the host size type.
    const auto offset = static_cast<std::size_t>(start);
    const auto remaining = source.size() - offset;
    const auto count = std::cmp_less(length, remaining) ? static_cast<std::size_t>(length) : remaining;
    return source.substr(offset, count);
}

extern "C" const char* expr_substr(void* opaque, const char* text, int64_t start, int64_t length) noexcept
{
    const auto slice = substring(text, start, length);
    if (slice.empty()) {
        return "";
    }
    auto& context = *static_cast<EvaluationContext*>(opaque);
    try {
        return RuntimeAccess::ownString(context, std::string(slice));
    } catch (...) {
        RuntimeAccess::recordDiagnostic(context, "could not store substring");
        return "";
    }
}

template <bool counted, bool traced = false, bool cacheTypedReads = true>
const char* readSubstringSlot(void* opaque, uint64_t slot, const char* name, int64_t start, int64_t length) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto& cache = RuntimeAccess::substrings(context);
    const SubstringKey key{slot, start, length};
    const auto next = cache.lower_bound(key);
    const bool hit = next != cache.end() && next->first == key;
    uint64_t mark = 0;
    if constexpr (traced) {
        mark = expr_trace_mark(opaque);
        RuntimeAccess::trace(context).event(hit ? "Substring:hit" : "Substring:miss");
    }
    if (hit) {
        if constexpr (traced) {
            const TraceValue result{expr_trace_available(opaque) ? 2 : -1, 0, 0, next->second.c_str()};
            expr_trace_operation(opaque, "substr", mark, nullptr, -1, &result);
        }
        return next->second.c_str();
    }
    const auto* text = [&] {
        if constexpr (cacheTypedReads) {
            return readSlot<counted, traced>(opaque, slot, name, expr_read_string);
        } else {
            return readDirect<counted>(opaque, name, expr_read_string);
        }
    }();
    const bool available = !RuntimeAccess::hasDiagnostic(context);
    const char* output = "";
    if (available) {
        try {
            output = cache.try_emplace(next, key, substring(text, start, length))->second.c_str();
        } catch (...) {
            RuntimeAccess::recordDiagnostic(context, "could not store substring");
        }
    }
    if constexpr (traced) {
        const TraceValue args[]{{available ? 2 : -1, 0, 0, text}, {0, start, 0, nullptr}, {0, length, 0, nullptr}};
        const TraceValue result{expr_trace_available(opaque) ? 2 : -1, 0, 0, output};
        expr_trace_operation(opaque, "substr", mark, args, 3, &result);
    }
    return output;
}

extern "C" const char* expr_substr_slot(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length) noexcept
{
    return readSubstringSlot<false>(context, slot, name, start, length);
}

extern "C" const char* expr_substr_slot_counted(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length) noexcept
{
    return readSubstringSlot<true>(context, slot, name, start, length);
}

extern "C" const char* expr_substr_slot_traced(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length, int counted) noexcept
{
    return counted ? readSubstringSlot<true, true>(context, slot, name, start, length)
                   : readSubstringSlot<false, true>(context, slot, name, start, length);
}

extern "C" const char* expr_substr_direct(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length) noexcept
{
    return readSubstringSlot<false, false, false>(context, slot, name, start, length);
}

extern "C" const char* expr_substr_direct_counted(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length) noexcept
{
    return readSubstringSlot<true, false, false>(context, slot, name, start, length);
}

extern "C" const char* expr_substr_direct_traced(void* context, uint64_t slot, const char* name, int64_t start,
    int64_t length, int counted) noexcept
{
    return counted ? readSubstringSlot<true, true, false>(context, slot, name, start, length)
                   : readSubstringSlot<false, true, false>(context, slot, name, start, length);
}

// Invalid UTF-8 bytes are each one unit, rather than consuming the rest of a malformed sequence.
std::string_view firstUtf8Unit(std::string_view text) noexcept
{
    if (text.empty()) {
        return {};
    }
    const auto lead = static_cast<unsigned char>(text.front());
    std::size_t width = 1;
    if (lead >= 0xC2 && lead <= 0xDF) {
        width = 2;
    } else if (lead >= 0xE0 && lead <= 0xEF) {
        width = 3;
    } else if (lead >= 0xF0 && lead <= 0xF4) {
        width = 4;
    }
    if (width > text.size()) {
        return text.substr(0, 1);
    }
    for (std::size_t i = 1; i < width; ++i) {
        const auto byte = static_cast<unsigned char>(text[i]);
        if (byte < 0x80 || byte > 0xBF) {
            return text.substr(0, 1);
        }
    }
    if (width >= 3) {
        const auto next = static_cast<unsigned char>(text[1]);
        if ((lead == 0xE0 && next < 0xA0) || (lead == 0xED && next > 0x9F)
            || (lead == 0xF0 && next < 0x90) || (lead == 0xF4 && next > 0x8F)) {
            return text.substr(0, 1);
        }
    }
    return text.substr(0, width);
}

enum class LikeAtom { End, Invalid, Literal, One, Many };

LikeAtom nextLikeAtom(std::string_view& pattern, std::string_view escape, std::string_view& literal) noexcept
{
    if (pattern.empty()) {
        return LikeAtom::End;
    }
    literal = firstUtf8Unit(pattern);
    pattern.remove_prefix(literal.size());
    if (literal == escape) {
        literal = firstUtf8Unit(pattern);
        if (literal != "%" && literal != "_" && literal != escape) {
            return LikeAtom::Invalid;
        }
        pattern.remove_prefix(literal.size());
        return LikeAtom::Literal;
    }
    if (literal == "%") {
        return LikeAtom::Many;
    }
    if (literal == "_") {
        return LikeAtom::One;
    }
    return LikeAtom::Literal;
}

extern "C" int64_t expr_like(void* context, const char* value, const char* patternText, const char* escapeText) noexcept
{
    std::string_view input(value);
    std::string_view pattern(patternText);
    const std::string_view escape(escapeText);
    if (firstUtf8Unit(escape) != escape) {
        return expr_fail(context, "LIKE escape must be empty or one code point");
    }
    // Validate even portions of the pattern the matcher will not reach.
    std::string_view literal;
    for (auto rest = pattern; !rest.empty();) {
        if (nextLikeAtom(rest, escape, literal) == LikeAtom::Invalid) {
            return expr_fail(context, "invalid LIKE pattern escape");
        }
    }

    std::string_view retryInput;
    std::string_view retryPattern;
    bool canRetry = false;
    while (true) {
        const auto atom = nextLikeAtom(pattern, escape, literal);
        if (atom == LikeAtom::Many) {
            retryInput = input;
            retryPattern = pattern;
            canRetry = true;
        } else if (atom == LikeAtom::End && input.empty()) {
            return 1;
        } else if (const auto unit = firstUtf8Unit(input); !unit.empty()
            && (atom == LikeAtom::One || (atom == LikeAtom::Literal && unit == literal))) {
            input.remove_prefix(unit.size());
        } else if (canRetry && !retryInput.empty()) {
            // Let the most recent '%' consume one more unit and retry its suffix.
            retryInput.remove_prefix(firstUtf8Unit(retryInput).size());
            input = retryInput;
            pattern = retryPattern;
        } else {
            return 0;
        }
    }
}

constexpr std::string_view invalidUtc = "invalid UTC timestamp (expected YYYY-MM-DD HH:MM:SS)";

template <bool traced>
ParsedUtc* validatedUtc(EvaluationContext& context, const char* text) noexcept
{
    try {
        if (auto* parsed = RuntimeAccess::utcCache(context).parse(text, [&](bool hit) {
                if constexpr (traced) {
                    RuntimeAccess::trace(context).event(hit ? "UTC.parse:hit" : "UTC.parse:miss");
                }
            })) {
            return parsed;
        }
        RuntimeAccess::recordDiagnostic(context, invalidUtc);
    } catch (...) {
        RuntimeAccess::recordDiagnostic(context, "could not cache UTC timestamp");
    }
    return nullptr;
}

template <bool traced>
int64_t utcField(void* opaque, const char* text, int field) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    const auto* parsed = validatedUtc<traced>(context, text);
    if (!parsed) {
        return 0;
    }
    const auto& fields = parsed->fields;
    switch (static_cast<UtcField>(field)) {
    case UtcField::Year: return static_cast<int>(fields.date.year());
    case UtcField::Month: return static_cast<unsigned>(fields.date.month());
    case UtcField::Day: return static_cast<unsigned>(fields.date.day());
    case UtcField::Hour: return fields.hour;
    case UtcField::Minute: return fields.minute;
    case UtcField::Second: return fields.second;
    }
    return expr_fail(opaque, "unknown UTC field");
}

template <bool traced>
int64_t utcDifference(void* opaque, const char* left, const char* right) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto* leftFields = validatedUtc<traced>(context, left);
    if (!leftFields) {
        return 0;
    }
    auto* rightFields = validatedUtc<traced>(context, right);
    if (!rightFields) {
        return 0;
    }
    // Both epochs are limited to years 0000 through 9999, so the difference fits int64.
    const auto leftEpoch = leftFields->epochSeconds();
    return leftEpoch - rightFields->epochSeconds();
}

constexpr auto firstUtcEpoch = utcEpochSeconds({std::chrono::year(0) / 1 / 1, 0, 0, 0});
constexpr auto lastUtcEpoch = utcEpochSeconds({std::chrono::year(9999) / 12 / 31, 23, 59, 59});

std::string formatUtcText(int64_t epoch)
{
    using namespace std::chrono;
    const sys_seconds instant{seconds(epoch)};
    const auto midnight = floor<days>(instant);
    const year_month_day date{midnight};
    const hh_mm_ss time{instant - midnight};
    return std::format("{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
        static_cast<int>(date.year()), static_cast<unsigned>(date.month()), static_cast<unsigned>(date.day()),
        time.hours().count(), time.minutes().count(), time.seconds().count());
}

template <bool traced>
const char* formatUtc(EvaluationContext& context, int64_t epoch) noexcept
{
    try {
        return RuntimeAccess::utcCache(context).format(epoch, formatUtcText, [&](bool hit) {
            if constexpr (traced) {
                RuntimeAccess::trace(context).event(hit ? "UTC.format:hit" : "UTC.format:miss");
            }
        });
    } catch (...) {
        RuntimeAccess::recordDiagnostic(context, "could not format UTC timestamp");
        return "";
    }
}

template <bool traced>
const char* readUtcClock(void* opaque) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto& batchEpoch = RuntimeAccess::batchEpoch(context);
    if (RuntimeAccess::startClockSample(context)) {
        try {
            const auto time = RuntimeAccess::readClock(context);
            const auto epoch = time.time_since_epoch().count();
            if (epoch < firstUtcEpoch || epoch > lastUtcEpoch) {
                RuntimeAccess::recordDiagnostic(context, "UTC clock out of supported year range");
            } else {
                batchEpoch = epoch;
            }
        } catch (...) {
            RuntimeAccess::recordDiagnostic(context, "could not read or format UTC clock");
        }
    }
    return batchEpoch ? formatUtc<traced>(context, *batchEpoch) : "";
}

template <bool subtract, bool traced = false>
const char* shiftUtc(void* opaque, const char* text, int64_t offset) noexcept
{
    auto& context = *static_cast<EvaluationContext*>(opaque);
    auto* fields = validatedUtc<traced>(context, text);
    if (!fields) {
        return "";
    }
    const auto epoch = fields->epochSeconds();
    // Compare the offset to the distance to each supported limit before applying it.
    // Never negate offset, which may be INT64_MIN.
    const auto minOffset = subtract ? epoch - lastUtcEpoch : firstUtcEpoch - epoch;
    const auto maxOffset = subtract ? epoch - firstUtcEpoch : lastUtcEpoch - epoch;
    if (offset < minOffset || offset > maxOffset) {
        RuntimeAccess::recordDiagnostic(context, "UTC shift out of supported year range");
        return "";
    }
    return formatUtc<traced>(context, subtract ? epoch - offset : epoch + offset);
}

extern "C" int64_t expr_utc_field(void* context, const char* text, int field) noexcept
{
    return utcField<false>(context, text, field);
}

extern "C" int64_t expr_utc_field_traced(void* context, const char* text, int field) noexcept
{
    return utcField<true>(context, text, field);
}

extern "C" int64_t expr_datetime_diff(void* context, const char* left, const char* right) noexcept
{
    return utcDifference<false>(context, left, right);
}

extern "C" int64_t expr_datetime_diff_traced(void* context, const char* left, const char* right) noexcept
{
    return utcDifference<true>(context, left, right);
}

extern "C" const char* expr_now(void* context) noexcept
{
    return readUtcClock<false>(context);
}

extern "C" const char* expr_now_traced(void* context) noexcept
{
    return readUtcClock<true>(context);
}

extern "C" const char* expr_datetime_add(void* context, const char* timestamp, int64_t seconds) noexcept
{
    return shiftUtc<false>(context, timestamp, seconds);
}

extern "C" const char* expr_datetime_subtract(void* context, const char* timestamp, int64_t seconds) noexcept
{
    return shiftUtc<true>(context, timestamp, seconds);
}

extern "C" const char* expr_datetime_add_traced(void* context, const char* timestamp, int64_t seconds) noexcept
{
    return shiftUtc<false, true>(context, timestamp, seconds);
}

extern "C" const char* expr_datetime_subtract_traced(void* context, const char* timestamp, int64_t seconds) noexcept
{
    return shiftUtc<true, true>(context, timestamp, seconds);
}

extern "C" int64_t expr_add_integer(void* context, int64_t left, int64_t right) noexcept
{
    constexpr auto min = std::numeric_limits<int64_t>::min();
    constexpr auto max = std::numeric_limits<int64_t>::max();
    if ((right > 0 && left > max - right) || (right < 0 && left < min - right)) {
        return expr_fail(context, "integer addition overflow");
    }
    return left + right;
}

extern "C" int64_t expr_subtract_integer(void* context, int64_t left, int64_t right) noexcept
{
    constexpr auto min = std::numeric_limits<int64_t>::min();
    constexpr auto max = std::numeric_limits<int64_t>::max();
    // Check directly rather than negating right, which may itself be INT64_MIN.
    if ((right > 0 && left < min + right) || (right < 0 && left > max + right)) {
        return expr_fail(context, "integer subtraction overflow");
    }
    return left - right;
}

void appendDiagnostic(void* opaque, const char* message) noexcept
{
    auto& diagnostic = *static_cast<std::string*>(opaque);
    try {
        if (!diagnostic.empty()) {
            diagnostic += '\n';
        }
        diagnostic += message;
    } catch (...) {
        // Never propagate a C++ exception through libtcc's C callback.
    }
}

TccLoadError loadError(std::string_view stage, const std::string& diagnostic)
{
    return TccLoadError(diagnostic.empty() ? std::string(stage) : std::format("{}: {}", stage, diagnostic));
}

} // namespace

const char* runtimeDeclarations() noexcept
{
    return "#include <stdint.h>\n"
#define EXPR_RUNTIME_SYMBOL(result, name, args) "extern " #result " " #name #args ";\n"
#include "runtime_symbols.inc"
#undef EXPR_RUNTIME_SYMBOL
        "";
}

const char* traceDeclarations() noexcept
{
    return "struct TraceValue { int64_t kind; int64_t integer; double real; const char* text; };\n"
#define EXPR_RUNTIME_SYMBOL(result, name, args) "extern " #result " " #name #args ";\n"
#include "trace_symbols.inc"
#undef EXPR_RUNTIME_SYMBOL
        "";
}

void TccProgram::StateDeleter::operator()(TCCState* state) const noexcept
{
    tcc_delete(state);
}

TccProgram::TccProgram(const char* source, const char* entryName, bool includeTraceHelpers)
{
    std::string diagnostic;
    decltype(state) compiler(tcc_new());
    if (!compiler) {
        throw TccLoadError("could not create TCC state");
    }
    tcc_set_error_func(compiler.get(), &diagnostic, appendDiagnostic);
    if (tcc_set_output_type(compiler.get(), TCC_OUTPUT_MEMORY) < 0) {
        throw loadError("TCC memory output setup failed", diagnostic);
    }
    diagnostic.clear();
    if (tcc_compile_string(compiler.get(), source) < 0) {
        throw loadError("TCC compilation failed", diagnostic);
    }
    struct RuntimeSymbol {
        const char* name;
        const void* address;
    };
    const auto registerSymbols = [&](const auto& symbols) {
        for (const auto& symbol : symbols) {
            diagnostic.clear();
            if (tcc_add_symbol(compiler.get(), symbol.name, symbol.address) < 0) {
                throw loadError(std::format("TCC registration of '{}' failed", symbol.name), diagnostic);
            }
        }
    };
#define EXPR_RUNTIME_SYMBOL(result, name, args) {#name, reinterpret_cast<const void*>(&name)},
    const RuntimeSymbol symbols[] = {
#include "runtime_symbols.inc"
    };
    registerSymbols(symbols);
    if (includeTraceHelpers) {
        const RuntimeSymbol traceSymbols[] = {
#include "trace_symbols.inc"
        };
        registerSymbols(traceSymbols);
    }
#undef EXPR_RUNTIME_SYMBOL
    diagnostic.clear();
    if (tcc_relocate(compiler.get(), TCC_RELOCATE_AUTO) < 0) {
        throw loadError("TCC relocation failed", diagnostic);
    }
    entry = reinterpret_cast<Entry>(tcc_get_symbol(compiler.get(), entryName));
    if (!entry) {
        throw TccLoadError(std::format("TCC entry symbol '{}' not found", entryName));
    }

    tcc_set_error_func(compiler.get(), nullptr, nullptr);
    // Automatic relocation ties executable memory to this state.
    state = std::move(compiler);
}

TccProgram::~TccProgram() = default;

std::int64_t TccProgram::operator()(EvaluationContext& context, std::string_view ruleName,
    const UserParams* params) const
{
    context.currentDiagnostic.reset();
    context.currentParams = params;
    const auto result = entry(&context);
    context.currentParams = nullptr;
    if (context.currentDiagnostic) {
        throw EvaluationError(ruleName, context.diagnostic());
    }
    return result;
}

} // namespace Expr::detail
