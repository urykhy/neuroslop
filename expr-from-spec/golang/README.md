# Go expression calculator

This is the Go port of [`SPEC.md`](../SPEC.md), built one numbered task at a time. The observable language and calculator contracts come from the spec. Go uses its own build and test tools rather than Meson, Boost.Test, or Glaze, and compiles rules to Go callables rather than using libtcc.

## Build and test

Use Go 1.24 or newer (verified with Go 1.27.4 on Linux x86-64). The engine and CLI use only the Go standard library and build with `CGO_ENABLED=0`. From a clean checkout:

```sh
cd golang
go build ./...
go test ./...
go vet ./...
```

Run `go test -race ./...` where the Go race detector is supported; on Linux x86-64 the race build also needs cgo and a host C compiler. Other operating systems and architectures were not verified.

## Use the calculator

```go
calculator, err := expr.NewCalculator(map[string]string{
    "admin": `user.role == "admin"`,
})
if err != nil {
    return err
}
context := new(expr.EvaluationContext)
matches, err := calculator.ProcessWithContext(expr.UserParams{
    "user": map[string]any{"role": "admin", "age": int64(25)},
}, context)
```

Use `int64` for exact integers, `float64` for doubles, `bool` or `string` for those values, and `map[string]any` for source objects. Ordinary JSON decoding into `any` converts numbers to `float64`; use `Decoder.UseNumber` and convert each number deliberately if exact `int64` values matter. Inputs must remain immutable during the call. Rule names in the returned slice are immutable Go strings; the caller owns the slice. The ruleset is safe for concurrent calls with separate contexts. `Process` creates its own context; `ProcessWithContext` resets the supplied context once per batch and does not keep the input map bound after the call. Results cached within the context are invalidated at the next batch.

`*expr.LoadError` identifies the rule that prevented construction. `*expr.EvaluationError` identifies the first failing rule; evaluation never returns partial matches. `Diagnostic` and `OperationCacheCounts` report the last batch. `NewCalculatorWithOptions` with `Trace: true` enables traces, bounded to 64 KiB by default. Pull trace lines and the truncation flag from the context; traces can contain input values and are never logged automatically. `NewEvaluationContext` optionally takes a deterministic clock; nil uses `time.Now`.

Inspect the typed Go plan without executing the expression:

```sh
go run ./cmd/expr-plan 'length(user.name) > 3'
```

## Fuzz tests

`go test ./...` replays the checked-in seed inputs. Use the native Go fuzzer for bounded mutation runs, for example `go test -run='^$' -fuzz='^FuzzFrontend$' -fuzztime=3s -parallel=2`. Go keeps coverage corpora in its build cache (`GOCACHE`); a newly discovered failure is written to `testdata/fuzz` for review. The frontend target compiles and inspects expressions but does not execute them.

Use the same command with `^FuzzFixedExecution$` or `^FuzzExpressionExecution$` for the execution targets. They compare traced and untraced results, first errors and cache counts on reused contexts with a fixed UTC clock.

## Benchmark comparison

See [benchmark results and reproduction commands](RESULTS.md). Both Go and C++ use the exact 12 rules, inputs, and expected match order in the spec's `BM_Calculator/warm:1` fixture. Both modes time all rule calls and collection into a fresh result with capacity for all 12 matches. Each implementation uses its normal memory management.

- **Warm:** prepare and prime once before timing; keep the cached results between sweeps.
- **Cold:** begin with empty batch caches and clear them after each timed sweep. Include the reset in the timing for both languages. Cache capacity may be reused, but no cached values survive a sweep. This is not cache bypass or a hardware-cache flush.

Rule loading and correctness checks stay outside both timed loops. The separate public-batch benchmarks also measure fresh and reused caller contexts.
