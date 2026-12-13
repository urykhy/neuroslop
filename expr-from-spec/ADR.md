# ADR-001: High-performance, observable expression calculator

**Status:** Proposed architecture. The behavioral specification is the next deliverable.

## Context and priorities

The calculator loads a named set of expressions and evaluates it repeatedly against new parameter inputs. A single evaluation batch may run many rules over the same input. Rules commonly share parameter reads and expensive predicates, even when their final decisions differ. Operators need to know why a rule matched, why evaluation failed, and whether caching is helping.

- **Performance:** Optimize steady-state batch latency and throughput. Measure loading separately; do not hide compile cost in an evaluation benchmark. Reuse compiled rules across batches and reusable work within a batch.
- **Observability:** Make failures diagnosable and cache effectiveness measurable in normal operation. Offer a detailed, opt-in evaluation trace without putting trace formatting or per-operation trace checks on the default path.
- **Correctness:** Cached and uncached execution must agree for the same inputs and evaluation environment. Do not trade away type precision, short-circuiting, or error reporting. Use the existing engine and [test fixtures](tests/) as references; this ADR does not define a new language.

## Decision 1: Separate rule loading from evaluation

Follow the existing pipeline in [`Generator.hpp`](stuff/Generator.hpp): tokenize and parse into an AST, resolve types, assign shared cache IDs, and generate C. Use Tiny C Compiler (`libtcc`) to compile and relocate the C in memory. Generated code handles control flow and calls shared runtime helpers for parameter access, checked arithmetic, strings, and datetimes. Use [`RuntimeSymbols.inc`](stuff/RuntimeSymbols.inc) as a model for keeping generated declarations and host symbol registration in sync.

A loaded ruleset owns the compiled entry points and their shared, immutable layout. Publish it only after the entire load succeeds; report load failures separately from evaluation failures. Each batch borrows immutable inputs and uses its own mutable evaluation context. It can reuse an existing context's allocations, but must start with empty logical cache state. Concurrent batches share the ruleset, not the context. See [`Calculator.hpp`](stuff/Calculator.hpp) and [`Expr.hpp`](stuff/Expr.hpp) for this split.

**Why:** Native execution moves parsing, type inference, and cache-key construction out of the hot path. Compared with an AST interpreter, it buys a shorter execution path at the cost of higher load latency, a native dependency, and platform constraints. Keep one backend unless measurements or deployment requirements justify another. In-process native execution is not a sandbox; hostile-input isolation is a separate deployment decision.

## Decision 2: Keep two distinct batch-local caches

| Cache | What it reuses | Why it matters |
|---|---|---|
| **Typed parameter-value cache** | At load, intern each parameter name into a dense slot per required type. At evaluation, the first reached read looks up and converts the input; later reads of that name and type use the slot. | Different rules often read the same field without sharing any predicates. Slots avoid repeating name lookup, type checks, and conversion. Separate integer, double, and string slots preserve type-specific behavior rather than forcing all values through one representation. |
| **Operation-result cache** | At load, assign one ID to each equivalent, eligible predicate across the ruleset. At evaluation, memoize its successful boolean result. A hit skips the operation **and its operands**. | Parameter slots cannot avoid repeated pattern matching, string comparison, or datetime processing. A shared operation result avoids that work even across different rules. For cheap numeric comparisons or workloads with little reuse, probing and resetting the cache can cost more than recomputing. Cache selectively. |

These caches are complementary, not interchangeable. For example, `year(event.time) == 2024` and `length(event.time) > 10` can share the string slot for `event.time`; two rules with the same `year(event.time) == 2024` predicate can also share its boolean result. Compiled rules survive across batches; **neither kind of cached value does**. This avoids stale results when inputs change and avoids cross-thread cache coordination.

Populate both caches only when execution reaches the read or predicate. Never evaluate a skipped branch to warm a cache or explain a hit, and never store an error fallback. Operation keys must represent typed semantics, not just similar-looking text. Cache a result only if its dependencies are stable for the batch; the specification must define how clock-dependent operations such as `now()` meet that condition or bypass memoization.

**Existing techniques to consider:** [`Interning.hpp`](stuff/Interning.hpp) and [`Expr.hpp`](stuff/Expr.hpp) demonstrate dense typed slots. [`AST.hpp`](stuff/AST.hpp) and `OpCache` in [`Expr.hpp`](stuff/Expr.hpp) demonstrate a ruleset-wide key registry, a single hit/miss probe, and two bits per boolean result (present and value). Specialized helper caches for parsed UTC text, formatted UTC text, and parameter substrings are additional optimizations, not replacements for either cache: they can reuse work across *different* predicates. Adopt them where measurements justify the cost and ownership complexity.

## Decision 3: Make observability part of execution design

- **Always on:** Surface the failing rule and its diagnostic, distinguish load from evaluation failures, and retain batch-local operation-cache hit/miss counts. Use the existing caller-owned context to retain diagnostics after a failed batch. Avoid global counters or synchronous logging in the inner loop. Decide in the specification how to measure parameter-cache reuse cheaply; do not treat operation-cache counts as a proxy for it.
- **Opt-in trace:** Select traced or untraced code generation at load, as the current engine does. A trace should explain a rule's outcome, the reached operations and their results, and which caches were hit or missed. Mark skipped operands rather than evaluating them for logging. With the same inputs and evaluation environment, tracing must not change results, failures, or which branches are taken.
- **Inspection and privacy:** Keep a way to inspect generated C outside evaluation, following the source observer and [`expr-to-c`](stuff/expr-to-c.cpp). Trace arguments can contain sensitive input; return traces to the caller rather than emitting them automatically. Leave trace format, bounds, redaction, and export policy to the specification.

## Reference choices and validation

| Existing choice | Recommendation |
|---|---|
| Glaze `generic_i64` for input values | Preserve full signed 64-bit integers. Do not normalize inputs to double. |
| Bundled `tsl::hopscotch_map` and xxHash (`XXH3_64bits`) | Consider them for the first name lookup and helper caches that still need string keys. Heterogeneous `string_view` lookup avoids constructing temporary key strings; dense slots avoid repeated hashing altogether. |
| C++23, Meson, and `fmt` | Use the existing toolchain as the baseline. Keep source generation and diagnostic formatting off the untraced success path wherever possible. |
| Boost.Test, Google Benchmark, and Clang libFuzzer with ASan/UBSan | Use fixture-based semantic tests, reproducible performance measurements, and defensive input robustness checks. |

Measure rule-load latency separately from batch latency and throughput. Vary ruleset size, parameter reuse, expensive-predicate reuse, and context reuse. Compare **each cache independently** against a baseline that bypasses it (an empty cache is not disabled), and report hit/miss counts and allocation behavior alongside timings. Include a mostly numeric, low-reuse workload to expose probe overhead and measure traced overhead separately. Set numeric budgets after collecting a representative baseline.

## Next: Behavioral specification

Define the public load and evaluation contracts, language and type semantics, result order and ownership, failure behavior, cache eligibility and invalidation rules, clock semantics, and observability interfaces. Turn the decisions above into testable acceptance criteria, including cache invalidation across changed batches, short-circuit behavior with missing inputs, and parity between traced, untraced, and cache-bypassed runs. Persistent compiled-code caches, new language features, alternate backends, and production telemetry exporters are outside this ADR.
