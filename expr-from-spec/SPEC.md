# Expression calculator — standalone implementation specification

## How to execute this plan

Start with an empty repository containing only `ADR.md` and this file. The paths and old fixtures mentioned in the ADR are historical references, **not inputs to the build**. This file supplies the language contract, API, and regression cases needed to recreate the calculator; do not wait for or claim to have run the original fixtures. Create new source, tests, and fuzz seeds as specified below.

Implement one numbered task at a time, in order. Add its acceptance checks in the same change and run them plus all previously enabled checks. An intermediate version only needs to support features that have landed. Suggested layout: `src/` for the engine, `include/expr/` for public headers, `tests/`, `fuzz/`, `bench/`, and `tools/`. Exact internal file organization is flexible.

## Public contract

Use C++23, Meson, Boost.Test, and `libtcc` (Tiny C Compiler). Use Glaze `glz::generic_i64` for values; do not convert all JSON numbers to double. Resolve dependencies from system packages or pinned Meson dependencies, and document versions and build commands from a clean checkout. `fmt` is useful for source formatting; `tsl::hopscotch_map` with xxHash ≥ 0.8 (`XXH3_64bits`) is an optional optimization, not a source-tree prerequisite. Test, benchmark, and fuzz dependencies are not part of the execution path.

- `Expr::UserParams` maps source names to Glaze values. A source used by an expression must be an object; `p.name` reads key `name` in source `p`. Split at the **first** dot and use the remaining text as a single key, not a nested object path. For a name without a dot the key is empty. Inputs are immutable for the duration of evaluation.
- Expose `Expr::Calculator` constructible from `std::map<std::string, std::string>` (rule name → expression) with a load-time tracing option defaulting off. After successful construction, all rules are compiled and the calculator is read-only during evaluation. A failure to parse, type-check, or compile any rule fails construction. Expose a load error distinct from evaluation errors (e.g. `LoadError` and `EvaluationError`), with the rule name and diagnostic.
- Expose `process(params)` and `process(params, context)` as const lvalue methods returning `std::vector<std::string_view>`. Evaluate in lexicographic rule-name order. A rule matches if its final `int64_t` result is nonzero. Stop on the first evaluation error, throw instead of returning partial matches, and leave diagnostics, trace, and counters in the caller's context. Views borrow from the calculator; don't allow calls on temporaries. The caller must keep the calculator alive and not move from or assign to it while using the views.
- A reusable `EvaluationContext` exposes the last diagnostic, trace lines, and operation-cache hit/miss counts. Prepare it once per batch, even for empty rulesets. Reusing allocations is allowed; no runtime result survives preparation. Separate contexts can evaluate one calculator concurrently. No reference to a prior input or ruleset is needed to reset a context. For verification, provide internal load-time controls to bypass each cache independently and collect typed-read hit/miss counts. Typed-read counters are opt-in, not required overhead on the default path. The warm benchmark defined below uses an internal prepared-batch path, not a change to `process` semantics.

## Language contract

**Lexical rules.** Ignore ASCII whitespace outside strings. Identifiers start with an ASCII letter or `_`, followed by letters, digits, `_`, `.`, or `-` (longest match; write `p.x - 1` for subtraction). Words and built-ins are case-sensitive except the `like` function name. `and`, `or`, and `not` are reserved whole tokens. Support base-10 integers, decimal doubles (`.5`, `1.`, `1.5`), and scientific doubles (`1e-3`, `1.2E+3`). A leading `-` is permitted on a numeric literal, not as a general unary operator; a leading `+` is not supported. Integers must fit signed 64 bits, doubles must parse as finite binary64. Double-quoted string literals support C-style escapes (at minimum escaped quote, backslash, tab, carriage return, and newline); decode/validate them and re-encode for C emission. Reject unsupported escape forms rather than forwarding raw source. String helpers use NUL-terminated byte strings; bytes after NUL are not part of a runtime string.

**Precedence** (strongest to weakest): primaries (literals, parameters, function calls, parentheses); `+ -`; `< <= > >=`; `== != ≠`; prefix `not`/`!` (negates an entire comparison, e.g. `not 2 == 1` is `not (2 == 1)`); `and`/`&&`; `or`/`||`; `?:`. Binary tiers fold left, ternary associates right, and prefix negation can repeat. For negation on an operand within a comparison, use parentheses. Consume all input; unknown calls, wrong arity, malformed syntax, incompatible types, and string-valued final expressions are load errors. There is no multiplication, assignment, or general C syntax.

**Types and truth.** Node result kinds are integer, double, and string. Infer each parameter occurrence from syntax: default integer, string in a string-required position, double via `double(parameter)` or a directly paired double operand in comparison or arithmetic. Two bare parameters in a comparison default to integers. Operations use normal binary64 promotion when mixing numeric kinds; precision loss on that path is expected. Zero is false; other numeric values are true. For compatibility with C-string truth in logical operators, a reached valid string operand is true even if empty; `!"x"` is `0`. A ternary condition must be numeric; its branches must both be numeric or both string after contextual typing. String context can propagate through a conditional to bare branches. Numeric conditionals with a double branch have a double result and infer a double read for a bare peer branch. Only the chosen branch runs. `and` and `or` evaluate left-to-right and never evaluate an unnecessary right operand. Comparisons and logical operators return `0` or `1`.

**Parameter conversions.** Integer reads accept exact int64, booleans (`0`/`1`), or finite doubles truncated toward zero with range checking. Double reads accept finite numbers and booleans. String reads accept strings, booleans (`"true"`/`"false"`), or numbers formatted with six fractional digits, preserving the full integer part for int64 input (e.g. `9007199254740993.000000`). Missing sources/keys, non-object sources, nulls, and unsupported types produce diagnostics on reached reads. Check int64 addition/subtraction for overflow. At the final entry point truncate a double result toward zero and reject a non-finite result or a truncated value outside `[-2^63, 2^63)`. Do not cast before checking.

**Strings.** All six comparisons are lexicographic byte comparisons on two string operands; infer a bare parameter as string when paired with a string operand. `length(text)` returns bytes. `substr(text, start, length)` takes two nonnegative signed-range integer **literals**, with zero-based byte offset; clamp at the end of the string, so a start past the end gives `""`. `like(value, pattern[, escape])` matches the entire string, case-sensitively: `%` matches zero or more UTF-8 code points, `_` one code point, malformed UTF-8 bytes count individually. Missing or empty escape disables escaping; otherwise require one code point. Validate the whole pattern: escape may precede only `%`, `_`, or itself and may not dangle. SQL `NULL` semantics do not apply.

**Datetime.** Represent UTC timestamps as strings with exact format `YYYY-MM-DD HH:MM:SS`. Extraction and arithmetic validate separators, digits, day/month bounds, Gregorian leap years, and `00:00:00`–`23:59:59`; years are `0000` through `9999`. Ordinary comparisons remain byte comparisons without date validation. `year`, `month`, `day`, `hour`, `minute`, `second` take one string argument; include aliases `day_of_month`, `hours`, `minutes`, `seconds`. `now()` and `current_datetime()` (also accepted without parentheses) return current UTC text. `timestamp + integer`, `integer + timestamp`, and `timestamp - integer` shift by signed seconds and return text. `timestamp - timestamp` and `datetimeDiff(left, right)` return signed seconds. A bare parameter in `+` or `-` directly paired with an integer literal or a string literal is inferred as timestamp text; two bare parameters in `-` are inferred as timestamps. Other operations follow the resolved types. Reject adding two timestamps, subtracting a timestamp from a number, and floating timestamp offsets. Reject an out-of-range shift at runtime, including huge offsets without intermediate overflow. Epoch zero is valid and not an error sentinel.

## A. Make a constant-rule calculator

### 01 — Bootstrap the project
Create the Meson project, engine target, and Boost.Test executable. Document dependency setup and `meson setup build`, `meson compile -C build`, `meson test -C build --print-errorlogs`.

**Accept:** The commands work from a clean checkout and run a smoke test.

### 02 — Lex integer expressions
Tokenize unsigned digit runs, `-`, and end of input; skip whitespace. Keep token positions for load diagnostics.

**Accept:** Tokenize `  -42 `; reject `@` at its position.

### 03 — Parse typed constants
Build a typed AST for an integer literal with optional `-`; require end of input. Parse magnitude without an intermediate double or signed overflow.

**Accept:** `-9223372036854775808` and `9223372036854775807` parse exactly; reject `9223372036854775808`, `1 2`, and empty input.

### 04 — Own relocated TCC code
Wrap `libtcc` in RAII. Compile C, relocate into memory, and resolve an `int64_t(void*)` function. Keep relocated code alive with the wrapper. Report compile, relocation, and symbol lookup failures as load failures. Don't require concurrent compilation support.

**Accept:** Call a handwritten C function returning `42` twice with the same wrapper; invalid C and a missing entry symbol fail to load.

### 05 — Emit and run integer constants
Connect lexer → parser → typed AST → C emitter → TCC. Use `INT64_MIN` and `INT64_C` or equivalent, not overflowing C literals. Generate internal C symbol names instead of treating user rule names as C identifiers.

**Accept:** Compile and execute both signed limits, `0`, and `-1`, returning exact results.

### 06 — Load and evaluate named rules
Implement the public calculator contract for constants. Publish only after all rules load. Preserve rule names as data and return ordered borrowed views. Own programs for repeated use.

**Accept:** `{ "z": "1", "a": "-1", "m": "0" }` returns `a, z` in that order; an empty map returns no matches; a mixed valid/invalid map fails load. A rule name containing spaces works. Repeated calls do not recompile.

## B. Context and numeric expressions

### 07 — Add the helper ABI and error boundary
Pass `EvaluationContext*` through the opaque entry parameter. Use a single typed symbol table (e.g. an X-macro include) for both emitted declarations and host registration. Runtime domain failures set a diagnostic in the context and return a safe fallback to C; retain the first diagnostic and throw only after native code returns. Clear the current diagnostic before each native call. Evaluate operands that can fail in left-to-right order in both tracing modes (do not rely on C function-argument evaluation order).

**Accept:** A handwritten rule invokes a registered helper that fails; the caller gets an evaluation error, not the fallback. A subsequent rule can use the same context.

### 08 — Read integer parameters
Add identifiers, `UserParams`, first-dot lookup, and the integer conversion rules. Associate each compiled read with its name (or a slot descriptor). Bind inputs only for the call. Do not specialize a loaded rule using sample input values.

**Accept:** `p.n` reads `9007199254740993` exactly and then reads a different value on the next call. `p.a.b` finds literal key `a.b`. Test boolean conversion, `-1.9 → -1`, missing key/source, non-object source, and wrong value type.

### 09 — Implement batch preparation and failures
Add caller-owned context evaluation; let the convenience overload use a local context. Prepare once before the rule loop, stop on the first failing rule, and keep diagnostics inspectable. Keep all evaluation state out of the compiled ruleset.

**Accept:** With rules `a=1`, `b=p.missing`, and `c=q.missing`, the batch throws for `b` and `c` never runs. A repaired input succeeds with the same context. Two threads evaluating one loaded ruleset with separate contexts and different inputs get independent results.

### 10 — Add checked integer arithmetic
Parse left-associative `+` and `-`. Route integer operations through overflow-checked helpers. Protect the full signed range without evaluating an overflowing C expression.

**Accept:** `7 - 2 - 1 → 4`; `9223372036854775807 + 1` and `-9223372036854775808 - 1` fail at evaluation.

### 11 — Add comparisons
Implement the relational and equality tiers and the `≠` alias. Keep integer comparisons exact and return normalized booleans.

**Accept:** `1 + 2 == 3 → 1`; `9007199254740993 ≠ 9007199254740992 → 1`; `1 < 2 == 1 → 1`.

### 12 — Add grouping and logical negation
Add parentheses, `not`, and `!` at the specified precedence. Handle nested negation.

**Accept:** `not 2 == 1 → 1`; `(not 2) == 1 → 0`; unbalanced grouping fails at load.

### 13 — Add lazy conjunction and disjunction
Emit `and`/`&&` and `or`/`||` without eagerly computing right operands. Preserve grouping and precedence.

**Accept:** `0 and p.missing → 0`, `1 or p.missing → 1`, `1 and p.missing` fails, and `1 or 0 and 0 → 1` while `(1 or 0) and 0 → 0`.

### 14 — Add lazy integer conditionals
Parse `?:` below logical operators and associate to the right. Evaluate the condition once and only the selected branch. Extend branch types in later tasks.

**Accept:** `1 ? 0 : 1 ? 2 : 3 → 0`; `1 ? 7 : p.missing → 7`; `0 ? 7 : p.missing` fails.

### 15 — Parse doubles and check final conversion
Recognize decimals and exponents; parse in a locale-independent way. Emit a lossless C representation of the parsed binary64 (e.g. hexadecimal float). Add final conversion to int64. Start with literal results.

**Accept:** `-1.9 → -1`, `1e-3 → 0`, `-9223372036854775808.0` succeeds, and `9223372036854775808.0` fails at evaluation. `1e+` and `1e999` fail at load.

### 16 — Add double reads and mixed numeric operators
Implement `double(parameter)`, contextual reads, mixed arithmetic/comparisons, and mixed conditional branches. Ordinary integer-only expressions keep exact integer semantics.

**Accept:** For `p.x=1.75`, `p.x == 1 → 1`, `p.x > 1.5 → 1`, and `double(p.x) > 1 → 1`. Test mixed comparison rounding at `2^53`, a mixed conditional, non-finite explicit reads, and non-finite final arithmetic results.

## C. Strings and UTC datetime

### 17 — Add string literals, reads, and comparisons
Implement string lexing, safe C emission, runtime conversions, and lexical comparisons. Reject mixed kinds in string comparisons and standalone string results. Borrow native input strings only while inputs are valid; put conversions in stable context-owned storage.

**Accept:** `p.role == "admin"` matches, `"a" < "b" → 1`, `"a" == 1` and a bare `"a"` fail to load, and an empty valid string still gives `!"" → 0`. A large integer read as string retains all digits.

### 18 — Add string conditionals
Propagate string demand to compatible bare branches. Require numeric conditions and reject mixed branch kinds after inference. Do not read the unselected branch.

**Accept:** `(1 ? "yes" : p.missing) == "yes" → 1`; `(1 ? "yes" : 0) == "yes"` fails at load.

### 19 — Add `length` and `substr`
Implement byte length and clamped substring slicing. Own substring outputs for the batch in stable storage. Reject negative, fractional, or nonliteral indices at load.

**Accept:** `length("a\"b") → 3`, `length("é") → 2`, `substr("hello",1,9223372036854775807) == "ello" → 1`, and an offset past the end yields an empty string. Test nested substrings and `substr("x",0.5,1)` rejection.

### 20 — Add `like`
Implement case-sensitive whole-string matching and validation of escapes. Use an iterative matcher (e.g. keep a retry point for the most recent `%`) rather than recursive exponential backtracking.

**Accept:** `like("é","_") → 1`, `like("ab","a%") → 1`, `like("Ab","a%") → 0`, `like("a%b","a!%b","!") → 1`, and `like("no","x!q","!")` fails even though the first character does not match.

### 21 — Validate UTC text and extract fields
Implement strict Gregorian validation and field functions with aliases. Do not require local timezone conversions.

**Accept:** `day_of_month("2024-02-29 12:34:56") → 29`; a 1900 leap day, hour 24, or wrong separator fails in extraction but remains usable in ordinary string comparisons.

### 22 — Add UTC arithmetic
Implement shift and difference forms and datetime inference. Keep UTC conversion arithmetic checked and independent of local time. Return context-owned text for shifts.

**Accept:** `datetimeDiff("1970-01-01 00:00:00","1970-01-01 00:00:00") → 0`; `"1970-01-01 00:00:00" + 1 == "1970-01-01 00:00:01" → 1`. Test `p.time + 60`, reversed addition, two bare parameters in subtraction, year bounds, and the minimum int64 offset.

### 23 — Add UTC clock expressions
Add `now` and `current_datetime` forms, using the real UTC clock by default. Read the clock lazily at the first reached clock operation, then freeze that instant for the remainder of the batch. Reset it at the next batch. Inject a clock for tests. This is a deliberate batch-consistency decision, not a promise to sample wall time at every call; it lets clock-dependent predicates be safely memoized.

**Accept:** With the clock fixed to `2024-02-29 12:34:56` UTC, `substr(now(),5,5) == "02-29"` and `current_datetime == now()` both return `1`. With a counting clock that advances on every read, confirm one read across reached clock calls in a batch, zero when all are skipped, and a fresh read in the next batch.

## D. Reuse work within a batch

**Why two caches:** The typed parameter-value cache skips source/key lookup and conversion, even when rules do unrelated work with the same parameter. For example, `length(user.name) > 3` and `user.name == "Alice"` share a string read but not a predicate. The operation-result cache goes further: two occurrences of `length(user.name) > 3` can reuse the boolean result and skip the entire second evaluation, including the parameter read. A fast parameter slot cannot eliminate repeated substring, pattern, or datetime work; a predicate cache cannot eliminate reads across different predicates. Measure each independently: neither cache is a guaranteed win on cheap, low-reuse workloads. Both are scoped to one batch and never cache a failed result.

### 24 — Build a shared typed layout
Intern `(parameter name, read kind)` into dense, independent integer, double, and string slot spaces shared across all rules. Finish assignment before the first batch. Emit slot IDs as constants.

**Accept:** All same-kind reads of one name share a slot across rules; the same name can occupy distinct integer and double/string slots.

### 25 — Cache successful typed reads
Size slots at batch preparation, fill on first reached read, and cache only successes. Keep input-borrowed strings and context-owned strings distinct; invalidate pointers before releasing backing storage. Retain capacity where practical.

**Accept:** With test-only typed-read counters (one hit for a filled slot, one miss for a reached empty slot), two distinct predicates reading the same parameter and kind incur one underlying lookup and one slot hit. A skipped read has no events. A failed lookup leaves the slot empty; verify retry in a lower-level test since public batches stop on failure. Changed input and a reused context start with a miss.

### 26 — Add boolean cache storage
Introduce a context-local operation cache with miss/false/true states and probe counts. Consider a two-bit representation. Ignore stores on runtime errors. Reset the entries and counters each batch; never retain a failed result.

**Accept:** Direct tests distinguish cached false from a miss, count each probe once, and verify failed stores leave an entry unchanged and reset removes it.

### 27 — Emit lazy cached comparisons
Build one registry of structurally identical typed operations per ruleset. Keys include operation and ordered child structure, resolved read/result kinds, and literal values; hash collisions must not alias different keys. Cache string/datetime comparisons, comparisons of their derived numeric results (e.g. `length(p.name) > 3`), and `like` predicates. Leave plain numeric comparisons, logical operators, and non-boolean results uncached. Probe only when reached; hits skip all operands and successful misses store the boolean.

**Accept:** Two rules with `length(p.name) > 3` yield one operation miss and one hit, for both true and false batches. With typed-read counters enabled there is one typed miss and **no** typed hit: the second rule never reads the parameter. A skipped comparison does not probe. Different read kinds or operators do not alias. Reached invalid UTC text or an invalid LIKE pattern does not populate the operation cache. The next batch starts with a miss and produces results for its new inputs.

### 28 — Cache UTC parsing and formatting
Reuse validated timestamps by text and formatted strings by epoch within a context. Keep owned keys, compute an epoch lazily if practical, and clear pointer-bearing entries before freeing their backing storage.

**Accept:** Repeated valid parse/format calls reuse work, epoch zero is cacheable, invalid inputs insert nothing, and reset invalidates both caches.

### 29 — Cache direct-parameter substrings
Cache successful results by `(string slot, start, length)` only for a direct string parameter, not for a computed string.

**Accept:** Repeated direct-parameter slices reuse a result across rules; different ranges do not collide. Computed inputs slice correctly and changed parameters do not reuse prior-batch output.

## E. Observability

### 30 — Expose generated source without execution
Provide `expr-to-c EXPRESSION` or a load-time C source observer. If using the CLI, write generated C to stdout and invalid-expression diagnostics to stderr with a nonzero exit status. Do not require formatting tools to inspect source.

**Accept:** Inspect the emitted entry point for a valid expression without executing it. Invalid input produces a diagnostic and no generated program.

### 31 — Generate opt-in rule summaries
Select traced or untraced emission at load. Record one summary per attempted rule, including rule name, original expression, result or diagnostic. Store lines in the context; reset at batch start. Do not log automatically and document that traces can expose input values.

**Accept:** On failure the trace includes completed and failing rules but no later rules. The next batch clears prior lines. Untraced code produces none.

### 32 — Generate operation and cache details
In traced emission, record evaluated arguments and results, with deterministic left-to-right operand evaluation. Attach ordered cache events from the operation and its operands; the rule summary includes all events for the rule. Escape quoted text. Bound trace data per batch (default budget 64 KiB, configurable at load); once exhausted, mark the trace as truncated and stop recording without changing evaluation or counters. Do not emit traces to logs by default; the caller is responsible for redaction before export. Use `args=<skipped>` on an operation-cache hit and `<unavailable>` rather than a fabricated fallback for failed arguments. A suitable line format is `expression="..." | args=[...] | result=... | caches=[OpCache:miss, Interning.string:miss]`; use `caches=[]` when none ran. No line or cache event should come from an unselected branch.

**Accept:** A traced batch with two identical `length(p.name) > 3` rules records arguments on the first comparison and skipped arguments on the second. Verify string escaping and error traces. Traces preserve branch selection and short-circuiting.

### 33 — Guard traced/untraced parity and hot-path cost
Test both modes for matching outcomes and first-failure behavior using the same inputs and a fixed clock when relevant. Inspect generated C and the registered helper path: untraced execution must not format traces, allocate trace records, or check a trace flag per operation. Both modes retain comparison-cache counters.

**Accept:** Parity tests cover success, failure, skipped branches, and reused results. Untraced generated C has no trace calls; untraced execution leaves trace empty and exposes counters and diagnostics.

## F. Validation and measurement

### 34 — Run the clean build and unit gate
Use the acceptance cases above to build the new regression suite, plus representative split-out cases for every grammar tier and built-in. Document build and test commands, dependency versions, input ownership, and error behavior.

**Accept:** A clean Meson configure/build/test from the documented dependencies passes the new suite; list any platform-dependent checks that could not run.

### 35 — Add bounded frontend fuzzing
Create a Clang libFuzzer target feeding bytes into tokenization, parsing, type resolution, and source emission. Treat documented load errors as expected. Add seeds from integer boundaries, strings, datetime syntax, and nested control flow. Run seed replay and bounded mutations under ASan/UBSan (e.g. three seconds per target).

**Accept:** The new target passes replay and bounded mutation through Meson; writable corpora and artifacts live under the build directory, not the seed directory.

### 36 — Add bounded execution fuzzing
Create a target for a fixed compiled ruleset with varying typed values, and a target varying both expression and parameters. Bound input size and keep runs deterministic (fixed clock). Treat only documented load/evaluation errors as expected. Instrument the host engine with ASan/UBSan; do not claim that this instruments C generated by TCC.

**Accept:** Replay and bounded mutation pass for both targets. Seed missing sources, integer boundaries, non-finite doubles, escape handling, timestamps, and skipped reads.

### 37 — Benchmark rule loading
Add a Google Benchmark target that measures construction from a prepared rule map, independent of evaluation. Keep workload creation out of timing and document whether teardown is included.

**Accept:** An optimized build reports load latency for at least two explicit ruleset sizes.

### 38 — Implement the legacy-compatible warm benchmark (primary performance gate)
Register `BM_Calculator/warm:1` with Google Benchmark. One iteration evaluates **all 12 rules** from the fixture below and returns a newly allocated `std::vector<std::string_view>` of matches. The legacy timed loop reserved capacity for 12 views, called each compiled entry point through its runtime wrapper, appended matching rule names, passed the vector to `benchmark::DoNotOptimize`, and destroyed it. Use the same timing boundary. Do not substitute a constant match list, cache the whole batch, reuse the output vector, or count each rule as a separate iteration.

Outside timing: build the input, compile once with tracing off, prepare one context, and execute the same evaluator once to prime it. Inside timing: repeatedly evaluate that **already prepared batch**, with the same inputs and context and no reset. Share the production rule-walking code; an internal prepared-batch evaluator is enough. Preserve the normal per-rule error boundary. Do not hoist or skip any rule call. Counts by default remain enabled as in production; do not enable extra parameter instrumentation in the timed path. Check output and expected cache activity outside timing. The benchmark measures warmed execution and result collection, **not** public `process` latency or safe reuse across changing inputs.

**Accept:** Before timing, check all 12 matches in lexicographic order. A validation sweep after priming has zero operation misses and 15 operation hits (the `user.role == "super"` predicate is reached and cached as false). A separate validation run with typed-read counters sees three typed hits per warm sweep for `user.age`, `user.active`, and `user.score`; other reads are skipped by operation hits. This row targets **100 ns or less median CPU time per complete iteration** on hardware comparable to the reference below. Report median wall time and variability too; enforce this as a benchmark target, not a unit-test timeout.

### 39 — Add a separate public-batch benchmark
Time `process`, including preparation/reset, evaluation, and match collection. Use the 12-rule fixture with a fresh context and a reused context in separate rows. Add a cheap numeric, low-reuse case and a high-reuse string/datetime case with explicit inputs and expected matches. Reused capacity is not warmed cache contents.

**Accept:** The rows report time per batch and rules processed; outside timing, a reused context with changed input returns the changed results. Keep the warm target of Task 38 separate.

### 40 — Isolate the typed parameter cache
Add an internal load-time bypass that emits direct typed parameter reads with the same lookup and conversion semantics and no typed slot probe or fill. Compare on two distinct reached predicates reading the same parameter, such as `length(user.name) > 3` and `user.name == "Alice"`, and on distinct parameter reads with low reuse. In this comparison hold operation caching off so its hits cannot hide reads. Collect typed-read and underlying lookup counts in a separate validation pass.

**Accept:** Matches and failures agree. For two reads of one name and kind in one fresh batch, the enabled case does one lookup and the bypass does two with zero typed slot probes. Measure both; do not call a cleared cache bypassed.

### 41 — Isolate the operation cache and measure tracing
Add an internal load-time bypass emitting no operation-cache probes or stores. Hold typed caching on for the operation-cache comparison. Use repeated reached predicates for a high-reuse case and distinct predicates for a low-reuse case; also measure the warm fixture. Keep the helper-cache policy fixed inside comparisons. Run a traced row separately using the public-batch boundary.

**Accept:** Test parity of results and first failure across both caches on, each bypassed independently, and both bypassed. Operation bypass has zero operation probes. Report the cost/benefit at low and high reuse and the overhead of tracing separately. Controls add no per-operation mode branches to the default path.

### 42 — Compare, tune, and publish the warm result
Run an optimized build without sanitizers, on an idle machine where possible. Compare the identical fixture and timing boundary with the legacy executable if one is provided later. Otherwise use the recorded historical reference; do not claim a same-host speedup from different hardware or builds. Save hardware, compiler and flags, build type, dependency versions, run commands, timing variability, allocation counts, and both cache counters. Collect extra instrumentation in separate runs. If the warm row misses the target, profile the same row and optimize the largest measured cost (e.g. wrapper dispatch, cache probes, or result collection) in one small change at a time, rerunning semantics and the benchmark. Do not 'fix' the result by shrinking the workload or moving work outside timing.

**Accept:** Report whether the comparable-host median is at or below 100 ns/iteration (or report the measured gap and environment if not reached). A reader can reproduce the new run from this specification alone. On non-comparable hardware, report the actual number without declaring the 100 ns comparison established.

#### Exact `BM_Calculator/warm:1` fixture

| Rule | Expression |
|---|---|
| `expr1` | `user.age >= 18 and user.active == 1` |
| `expr2` | `user.role == "admin"` |
| `expr3` | `length(user.name) > 3` |
| `expr4` | `substr(user.email, 0, 5) == "admin"` |
| `expr5` | `event.time > "2023-01-01 00:00:00"` |
| `expr6` | `event.time + 3600 >= "2023-10-01 13:00:00"` |
| `expr7` | `year(event.time) == 2023 and month(event.time) == 10` |
| `expr8` | `datetimeDiff(event.end_time, event.start_time) > 60` |
| `expr9` | `user.role == "super" or user.role == "admin"` |
| `expr10` | `not (user.status == "banned") and user.score > 50` |
| `expr11` | `(user.role == "admin" or user.score > 90) and year(event.time) == 2023 and length(user.name) < 20` |
| `expr12` | `user.tier != "free"` |

```json
{
  "user": {
    "age": 25, "active": 1, "role": "admin", "name": "Alice",
    "email": "admin@example.com", "status": "active", "score": 85, "tier": "premium"
  },
  "event": {
    "time": "2023-10-01 12:00:00", "start_time": "2023-10-01 10:00:00",
    "end_time": "2023-10-01 12:30:00"
  }
}
```

Expected order: `expr1, expr10, expr11, expr12, expr2, expr3, expr4, expr5, expr6, expr7, expr8, expr9`. `user.score > 50` also runs on every sweep; it adds a third typed slot hit alongside the two reads in `expr1`. The `user.score > 90` branch is skipped.

Example command (name the new executable `benchmark_bin`):

```sh
meson setup build-release --buildtype=release -Doptimization=3
meson compile -C build-release benchmark_bin
./build-release/benchmark_bin --benchmark_filter='^BM_Calculator/warm:1$' \
  --benchmark_min_time=0.2s --benchmark_repetitions=5 --benchmark_report_aggregates_only=true
```

Historical reference captured while writing this spec: old tree at `aa9fcd4`, x86-64 Intel Core i5-8400, GCC 14.2.0, Meson debug build type with `optimization=3` and no sanitizers, five repetitions as above: median CPU and wall time **100 ns**, CPU standard deviation **1.21 ns**. Google Benchmark warned that its library was built in debug mode; retain that caveat when quoting the historical numbers. This is a measured reference, not a measurement of the new implementation.

See [the new implementation's benchmark report](benchmarks/RESULTS.md) for reproduction commands, measurements, and the comparison limits.

## Out of scope

No alternate execution backend, persistent compiled-code cache, new language features, production telemetry exporter, or sandbox. TCC runs in-process; the calculator does not provide isolation for hostile inputs.
