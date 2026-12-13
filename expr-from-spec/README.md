# Expression calculator

The C++23 engine library includes an expression lexer. It skips ASCII whitespace and recognizes integer and double tokens, `+`, `-`, comparison operators, identifiers, reserved words, and end of input, with zero-based byte offsets for tokens and invalid input. The parser supports left-associative `+` and `-`. Write `p.n - 1` for subtraction: `p.n-1` is a single identifier. Comparisons return `0` or `1` and use exact signed 64-bit values when both operands are integers. Arithmetic binds more tightly than `<`, `<=`, `>`, and `>=`, which in turn bind more tightly than `==`, `!=`, and `≠` (an alias for `!=`). Each binary tier folds left. Integer arithmetic checks overflow during evaluation and reports it as `Expr::EvaluationError`. An internal libtcc wrapper compiles trusted C in memory and owns the relocated entry point. The internal `compileExpression` function emits C from the typed expression and returns a callable relocated program. The public `Expr::Calculator` in `src/calculator.hpp` compiles all named rules at construction, or throws `Expr::LoadError` with the name and diagnostic of the failing rule. `process(params)` returns views of matching rule names in lexicographic order, borrowing from the calculator. Keep the calculator alive and do not move from or assign to it while using the views. Parameter reads borrow `Expr::UserParams` for evaluation only. `p.a.b` looks up the literal key `a.b` in object source `p`; a name without a dot uses the empty key. Integer reads accept exact int64 values, booleans, and finite doubles truncated toward zero within the int64 range. Invalid reads throw `Expr::EvaluationError` with the rule name and diagnostic. Native execution is not a sandbox.

`process(params, context)` lets the caller reuse an `Expr::EvaluationContext`. Each batch clears the previous diagnostic, even if the ruleset is empty. On failure, evaluation stops at the first failing rule without returning partial matches, and `context.diagnostic()` remains available until the next evaluation or context mutation. `process(params)` uses a local context. Concurrent calls on one loaded calculator must use separate contexts and keep their inputs immutable during evaluation.

Parentheses group expressions to override precedence. A rule may nest at most 64 groups; a 65th nested opening parenthesis is rejected during loading with `Expr::LoadError` at that byte. Prefix `not` and `!` bind less tightly than comparisons, so `not 2 == 1` is `1`, whereas `(not 2) == 1` is `0`. Negation can repeat and always returns `0` or `1`. Conjunction (`and` or `&&`) binds less tightly than negation but more tightly than disjunction (`or` or `||`). Both return `0` or `1` and evaluate left to right, skipping the right operand of a false conjunction or a true disjunction.

The conditional `condition ? when_true : when_false` binds less tightly than disjunction and associates to the right. It evaluates the numeric condition once and only the selected branch. Both branches must be numeric or both must be strings. A string branch or a surrounding string comparison can infer string reads for bare parameters in the branches, including through nested conditionals. Groups and conditional branches share the same nesting budget of 64.

Double literals may use decimals or exponents, such as `.5`, `1.`, and `1.2E+3`. They are parsed as binary64 independently of locale and emitted as hexadecimal C literals. Parameters default to integer reads; `double(p.n)` or a bare parameter directly paired with a double operand in arithmetic, comparison, or a conditional branch uses a double read instead. Double reads accept finite numbers and booleans. Mixed operands are promoted to binary64, which can round large integers; integer-only operations remain exact. Numeric zero is false in logical operators and conditional tests. A final double result is truncated toward zero; non-finite results and truncated values outside `[-2^63, 2^63)` fail during evaluation. Malformed or out-of-range literals fail during loading.

Double-quoted strings support escaped quote, backslash, tab, carriage return, and newline. Comparisons between strings use lexicographic byte order up to the first NUL. A bare parameter paired with a string in a comparison is read as a string; other mixed string/numeric comparisons and string-valued rule results fail during loading. String reads borrow input strings for evaluation only, or convert booleans to `true`/`false` and finite numbers to text with six fractional digits. Exact integers retain all digits. Converted text is owned by the context for the batch. A reached valid string is true in logical operators even if it is empty, so `!""` is `0`.

`length(text)` counts bytes up to the first NUL. `substr(text, start, length)` uses a zero-based byte offset, clamps at the end, and returns an empty string when the offset is at or past the end. Both bounds must be nonnegative int64 literals. Substring results are owned by the evaluation context for the batch. Function arguments, groups, and conditional branches share the nesting budget.

`like(value, pattern[, escape])` matches the entire value case-sensitively. `%` matches zero or more UTF-8 code points and `_` matches one; malformed UTF-8 bytes count individually. The function name is case-insensitive. An omitted or empty escape disables escaping. A nonempty escape must be one code point and may precede only `%`, `_`, or itself. Invalid escapes anywhere in a reached pattern cause an evaluation error.

`year`, `month`, `day`, `hour`, `minute`, and `second` each accept one string. Aliases are `day_of_month`, `hours`, `minutes`, and `seconds`. These functions require valid Gregorian UTC text in the exact form `YYYY-MM-DD HH:MM:SS`, with years `0000` to `9999` and seconds `00` to `59`. Ordinary string comparisons do not validate or interpret timestamps.

Add signed integer seconds to a timestamp in either order, or subtract signed integer seconds from a timestamp. These operations return context-owned timestamp text. Subtract two timestamps, or call `datetimeDiff(left, right)`, to get their difference in seconds. A bare parameter directly paired with an integer or string literal in arithmetic is read as timestamp text. So are both bare parameters in subtraction. For numeric arithmetic with a parameter and a constant, use a computed numeric operand (such as `p.n + (0 + 1)`) to avoid timestamp inference.

`now()` and `current_datetime()` (parentheses optional) sample the UTC clock at the first reached clock expression. Later clock expressions in the same `process` batch return that same time; a new batch samples again only if it reaches a clock expression. By default the context uses the system clock. Pass a callable returning `std::chrono::sys_seconds` to `Expr::EvaluationContext` to inject a clock.

Within one batch, successful parameter reads are reused across rules by name and read type. Short-circuited reads do not populate the cache, and each `process` call clears previous values before using the new input.

Successful string and datetime comparisons, comparisons of values derived from them, and `like` predicates can also reuse boolean results across rules in a batch. A hit skips the operands, including parameter reads. `context.operationCacheCounts()` reports hits and misses for the latest batch; skipped predicates do not count as probes.

Pass `Expr::CalculatorOptions{.trace = true}` when loading rules to collect operation details and a summary for each attempted rule in `context.trace()`. Operation lines include evaluated arguments, results, and ordered cache events; a predicate cache hit marks its arguments as skipped. On failure the trace includes the failing rule, and the next `process` call clears it. The default budget is 64 KiB of trace text per batch; set `CalculatorOptions::traceBudget` to change it. If the budget is exhausted, `context.traceTruncated()` is true and evaluation continues unchanged. Tracing is off by default and does not write to logs. Trace contents can expose rule text or input values; redact them before export.

## Build and test

On Debian 13 (trixie), install the build dependencies:

```sh
sudo apt-get install g++ meson ninja-build pkgconf python3 libboost-test-dev libtcc-dev tcc
sudo apt-get install -t trixie-backports libglaze-dev
```

Meson looks for Glaze via `dependency('glaze')` first and checks that `glaze/json/generic.hpp` is reachable using the package's include paths or the compiler's defaults. On Debian 13, `libglaze-dev` is available from `trixie-backports`; the clean unit gate used version `9.1.0-1~bpo13+1`.

Validated on x86-64 Debian 13 with GCC and libstdc++ 14.2.0 (Debian package `14.2.0-19`), Meson 1.7.0, Ninja 1.12.1, pkgconf 1.8.1, Python 3.13.5, and Boost.Test 1.83.0 (Debian `libboost-test1.83-dev` package `1.83.0-4.2`). These are tested versions, not minimum version requirements. Meson finds the system Boost `unit_test_framework`; only the test executables link it. The engine uses system libtcc and its runtime support files (`libtcc-dev` and `tcc`, tested at `0.9.27+git20200814.62c30a4a-2`). Python runs the CLI integration test.

From the root of a clean checkout:

```sh
meson setup build
meson compile -C build
meson test -C build --print-errorlogs
```

The test run should report sixteen passing targets, including `expr-to-c`, `double_literal`, `mixed_numeric`, and `string`. No optional `hopscotch-map` tree or historical fixtures are required.

For host undefined-behavior checks, configure a separate build with `meson setup build-ubsan -Db_sanitize=undefined`, then compile and test that directory. This instruments the C++ engine, not the C emitted and relocated by TCC. Native relocation, concurrent evaluation, the CLI, and linker wrapping in the regression suite were tested on Linux x86-64 with GNU ld. Other architectures, operating systems, and linkers were not verified.

To inspect generated C without compiling or executing it, run `./build/expr-to-c 'length(p.name) > 3'`. Valid input writes C to stdout. Invalid input writes a load diagnostic to stderr and exits nonzero without emitting a program.

### Defensive fuzz tests

The optional suite requires Clang and its compiler-rt libFuzzer, ASan and UBSan runtimes (Debian: `clang-19` and `libclang-rt-19-dev`). Build and run seed replay separately from bounded mutations:

```sh
CXX=clang++-19 meson setup build-fuzz -Dfuzz=true
meson compile -C build-fuzz
meson test -C build-fuzz --print-errorlogs fuzz-frontend-replay
meson test -C build-fuzz --print-errorlogs fuzz-frontend-mutate
```

The frontend target emits source but does not compile or execute it. Inputs are capped at 1024 bytes. Each mutation test runs for about three seconds; writable corpora and failure artifacts go under `build-fuzz/tests/fuzz/work/`, never into the checked-in seed directories.

Run all three targets (frontend, fixed rules with varying parameters, and varying expressions and parameters) with `meson test -C build-fuzz --suite fuzz --print-errorlogs`. The execution targets compare traced and untraced results, diagnostics, and cache counts using a clock fixed at `2024-02-29 12:34:56` UTC. ASan and UBSan instrument the host engine compiled by Clang, **not** the native code generated by TCC.

Execution seeds are LF-separated. The varying-expression target reads the expression from the first line; after that, both targets read the source mode (`object`, `missing`, or `scalar`) and the fields `flag`, `n`, `x`, `text`, `time`, `pattern`, and `escape` in that order. Field forms are `i:<int64>`, `d:<double>` (including `inf` and `nan`), `s:<raw bytes>`, `true`, `false`, `null`, `array`, or `object`. Empty, unrecognized, or absent field lines omit the field; `s:` is an empty string.

### Benchmarks

Install Google Benchmark (`libbenchmark-dev` on Debian; tested with 1.9.1) and use an optimized build without sanitizers:

```sh
meson setup build-release --buildtype=release -Doptimization=3 -Dbenchmarks=enabled
meson compile -C build-release benchmark_bin
./build-release/benchmark_bin --benchmark_filter='^BM_RuleLoad/' \
  --benchmark_min_time=0.1s --benchmark_repetitions=5 --benchmark_report_aggregates_only=true
```

`BM_RuleLoad` measures construction and teardown of a calculator from a prepared 12- or 120-rule map. It includes parsing, source generation, TCC compilation and relocation, and release of the compiled rules. Fixture construction and validation are outside the timed interval. The timed loop performs no expression evaluation.

`BM_Calculator/warm:1` evaluates the exact 12-rule fixture in `SPEC.md` using one already prepared, primed context and unchanged inputs. Each timed iteration calls all rule entry points, allocates a new match vector with room for all 12 rules, and destroys it. This is not a measurement of public `process` or of reuse after inputs change. Run the row with:

```sh
./build-release/benchmark_bin --benchmark_filter='^BM_Calculator/warm:1$' \
  --benchmark_min_time=0.2s --benchmark_repetitions=5 --benchmark_report_aggregates_only=true
```

`BM_PublicBatch/*` instead measures a full `process` call, including reset, rule evaluation, match collection, and output destruction. The 12-rule fixture has separate fresh-context and reused-context rows; the latter reuses capacity, not cached values. Additional rows use six cheap numeric rules with distinct parameters and nine string/UTC rules with repeated reached predicates. The rows report time per batch and rules processed per second.

`BM_TypedCache/*` compares real load-time typed-read bypass with typed caching enabled, with operation caching disabled in both. The high-reuse rows use two distinct reached predicates reading one string parameter; the low-reuse rows read two different parameters. The timed rows use public `process` with reused capacity and no typed-read instrumentation; a separate validation run checks slot probes and underlying lookups.

`BM_OperationCache/*` holds typed and helper caching fixed and compares operation caching with a load-time bypass, using repeated or distinct reached predicates. `BM_OperationCacheWarm/*` makes the same comparison on the exact prepared warm fixture. To measure trace overhead, compare `BM_PublicBatch/fixture_traced` with `BM_PublicBatch/fixture_reused`; both measure public `process`, not the warm sweep.
