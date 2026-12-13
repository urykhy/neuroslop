# Go vs. C++: exact `BM_Calculator` fixture

Median wall time over seven separately launched samples per row, in **ns per complete 12-rule sweep**. Standard deviations are sample standard deviations across those seven measurements.

| Batch cache | Go wall median (SD) | C++ wall median (SD) | Go / C++ wall time |
| --- | ---: | ---: | ---: |
| Warm: keep primed caches | 239.5 (1.51) | 99.00 (0.56) | 2.42× |
| Cold: clear caches after every sweep | 2,111 (16.2) | 1,455.86 (40.7) | 1.45× |

C++ median CPU times were 98.65 ns warm and 1,452.70 ns cold. Go's `testing.B` reports elapsed time, so the ratios use **wall time in both columns**. Go did not reach 100 ns for the warm row. These timings compare this Go closure backend with this C++/TCC implementation, not the languages in general.

## Timing boundary and validation

Both implementations use the [spec's exact rules, inputs and lexicographic match order](../SPEC.md#exact-bm_calculatorwarm1-fixture), with tracing off. Rule loading is outside timing. A sweep calls all 12 compiled entries, builds a fresh result reserved for all 12 matches, and makes that result observable. C++ destroys it within the iteration; Go drops it without forcing GC and runs with normal GC enabled. Warm prepares and primes the context once. Cold starts empty, includes cache reset **after each sweep** in both timed loops, and reuses capacity but not values. Cold retains normal reuse *within* a sweep and does not flush hardware caches.

Separate counted runs agree on the following per-sweep values:

| Mode | Operation hits / misses | Typed hits / misses / lookups |
| --- | ---: | ---: |
| Warm | 15 / 0 | 3 / 0 / 0 |
| Cold | 3 / 12 | 5 / 11 / 11 |

Go reported 1 allocation / 192 B warm and 2 / 216 B cold in `testing.B`. The separate C++ GNU ld wrapper counted 1 ordinary C++ `new` call / 192 B warm and 10 / 707 B cold, with matching free counts. The C++ wrapper covers calls in linked objects, not a process-wide allocator census. Typed-read counters and C++ allocation wrappers are not used in the latency runs.

## Reproduce

Measured on December 8, 2026 on Linux x86-64, Intel Core i5-8400 (6 cores), pinned to logical CPU 4. Host load averages before the paired series were 1.43/0.88/0.66; the host was not fully idle. Go 1.27.4 used the default optimized build, no race instrumentation, `CGO_ENABLED=0`, one Go P, and default GC settings. C++ used Debian GCC/libstdc++ 14.2.0, Meson 1.7.0 release with `-O3`, no LTO or sanitizers, Google Benchmark 1.9.1, and the dependencies in the [C++ benchmark report](../benchmarks/RESULTS.md). Google Benchmark warned that its own library was a debug build.

Run from the repository root with Go on `PATH`:

```sh
set -e
out=build/expr-go-bench
mkdir -p "$out"
(cd golang && CGO_ENABLED=0 go test -c -o "../$out/expr.test")
meson setup build/expr-release --buildtype=release -Doptimization=3 \
  -Db_sanitize=none -Dbenchmarks=enabled
meson compile -C build/expr-release benchmark_bin

for i in $(seq 1 7); do
  taskset -c 4 "$out/expr.test" -test.run='^$' -test.bench='^BenchmarkCalculator$' \
    -test.benchtime=300ms -test.count=1 -test.cpu=1 > "$out/go-$i.txt"
  taskset -c 4 build/expr-release/benchmark_bin \
    --benchmark_filter='^BM_Calculator/(warm|cold):1$' --benchmark_min_time=0.3s \
    --benchmark_out="$out/cpp-$i.json" > "$out/cpp-$i.txt" 2>&1
done

g++ -std=c++23 -O3 -D_GLIBCXX_ASSERTIONS=1 -Isrc benchmarks/warm_allocations.cpp \
  build/expr-release/libexpr.a -ltcc -Wl,--wrap=_Znwm,--wrap=_ZdlPvm,--wrap=_ZdlPv \
  -o "$out/cpp-allocations"
"$out/cpp-allocations"
"$out/cpp-allocations" cold
```

Compare Go `ns/op` with C++ JSON `real_time` for each corresponding row; use `cpu_time` for C++-only CPU figures. Adapt the CPU number if CPU 4 is unavailable.

## Tuning and separate Go measurements

The initial pinned warm median was 265.4 ns. A separate Go CPU profile of the same row (`-test.bench='^BenchmarkCalculator$/^warm:1$' -test.benchtime=5s -test.cpuprofile=warm.pprof`, then `go tool pprof -top`) found evaluator and allocation/GC costs, plus about 6.5% flat time in a truth-conversion closure. Writing directly into the fresh full-sized result and returning its matching prefix brought the median to 261.2 ns. Selecting a direct untraced integer-logical path at load then removed the per-operand truth-conversion calls, bringing the final median to 239.5 ns. Both changes preserved the measured workload and allocation count.

These are pre-tuning Go medians from the individual benchmark tasks, not the paired comparison above. Use `BenchmarkRuleLoad`, `BenchmarkPublicBatch`, `BenchmarkTypedCache`, `BenchmarkOperationCache`, `BenchmarkOperationCacheWarm`, and `BenchmarkTraceBatch` in place of `BenchmarkCalculator` to reproduce them on the current build.

| Go workload | Median elapsed time |
| --- | ---: |
| Load 12 / 120 rules | 42.3 / 306.8 µs |
| Public fixture, fresh / reused | 2,650 / 2,140 ns |
| Typed cache high reuse, enabled / bypassed | 159.7 / 169.5 ns |
| Typed cache low reuse, enabled / bypassed | 196.9 / 166.7 ns |
| Operation cache high reuse, enabled / bypassed | 669.8 / 867.8 ns |
| Operation cache low reuse, enabled / bypassed | 899.3 / 864.4 ns |
| Operation cache warm fixture, enabled / bypassed | 265.6 / 587.9 ns |
| Public fixture tracing off / on | 2,158 / 31,559 ns |
