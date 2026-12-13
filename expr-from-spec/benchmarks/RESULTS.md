# Calculator benchmark results

The exact [`BM_Calculator/warm:1` fixture](../SPEC.md#exact-bm_calculatorwarm1-fixture) measured **98.82 ns median CPU time** and **99.07 ns median wall time** per complete sweep. The five-repetition standard deviations were **0.79 ns CPU** and **0.78 ns wall**. This meets the 100 ns CPU target in this run on the reference CPU model and compiler version. The legacy executable and revision `aa9fcd4` were unavailable locally. Its recorded 100 ns median (CPU and wall, 1.21 ns CPU SD) is historical, not a same-host comparison; the builds also differ (`release` versus `debug`, both `-O3`). Both runs reported the Google Benchmark debug-library warning.

## Environment and commands

Measured on 2026-12-03: Intel Core i5-8400 (6 cores, 1 thread per core, x86-64, approximately 3.80 GHz reported), Debian 13/Linux 6.12.38. The benchmark was pinned to CPU 4; host load averages were 1.39/1.25/0.93, so the machine was not fully idle. GCC/libstdc++ 14.2.0, GNU ld 2.44, Meson 1.7.0, Ninja 1.12.1, Google Benchmark 1.9.1, TCC `0.9.27+git20200814.62c30a4a-2`, Glaze `9.1.0-1~bpo13+1`, and Boost.Test 1.83.0. Meson used C++23, `-O3`, `_GLIBCXX_ASSERTIONS=1`, no extra compiler/linker flags, no LTO and no sanitizers.

```sh
CXX=g++ meson setup build/expr-release --buildtype=release -Doptimization=3 \
  -Db_sanitize=none -Dbenchmarks=enabled
meson compile -C build/expr-release benchmark_bin
taskset -c 4 ./build/expr-release/benchmark_bin --benchmark_filter='^BM_Calculator/warm:1$' \
  --benchmark_min_time=0.2s --benchmark_repetitions=5 --benchmark_report_aggregates_only=true \
  --benchmark_out=build/expr-release/warm-final.json
```

Timing includes all 12 entry calls, construction of a fresh vector with space reserved for all matches, all match insertions, and destruction. The context is prepared and primed outside timing; tracing is off. Untimed checks verify all 12 matches in lexicographic order. The separate diagnostic below wraps ordinary C++ `operator new`/`delete` calls from the linked objects on Linux x86-64; it is not a process-wide C allocator census. It measured **one allocation (192 bytes), one free, 15 operation hits, zero operation misses, three typed hits, zero typed misses and zero underlying lookups** in one post-prime sweep. Neither the allocation wrappers nor the typed-read counters are present in the timed path.

```sh
g++ -std=c++23 -O3 -D_GLIBCXX_ASSERTIONS=1 -Isrc benchmarks/warm_allocations.cpp \
  build/expr-release/libexpr.a -ltcc -Wl,--wrap=_Znwm,--wrap=_ZdlPvm,--wrap=_ZdlPv \
  -o build/expr-release/warm_allocations
./build/expr-release/warm_allocations
```

## Tuning

The same pinned release row initially measured about 127 ns CPU and 128 ns wall. A separate GNU `gprof` run of that row (`-Dcpp_args=-pg -Dcpp_link_args=-pg` in another release build, `--benchmark_min_time=5s`, then `gprof -b ./benchmark_bin gmon.out`) attributed about 29% of mapped flat samples to `TccProgram::operator()`, 24% to the evaluator and 16% to operation probes. The profile perturbs dispatch costs and does not resolve relocated TCC code; it identifies host-side candidates, not an absolute cost breakdown. The evaluator now binds the shared input once per sweep and calls each entry directly, stopping immediately on a diagnostic and releasing the input binding on both normal and exceptional exit. No rule, cache work or match allocation was moved out of the measured sweep. The release suite passed 16/16 and the Clang build passed all 22 targets, including three ASan/UBSan seed replays and three bounded mutations (host instrumentation only).

## Separate measurements

These final-build median CPU times use the same pinned command with `--benchmark_min_time=0.1s` and no filter. Public batches reset cache contents on each call. Typed-cache rows disable operation caching; operation-cache rows keep typed and helper caching on. Trace compares the same public batch with a reused context, not the warm sweep.

| Workload | Median CPU time |
| --- | ---: |
| Load and tear down 12 / 120 rules | 13.62 / 135.03 ms |
| Public fixture, fresh / reused | 1,559 / 1,467 ns |
| Public numeric / string-UTC | 236 / 303 ns |
| Typed cache, high reuse, enabled / bypassed | 77.5 / 95.8 ns |
| Typed cache, low reuse, enabled / bypassed | 104 / 108 ns |
| Operation cache, high reuse, enabled / bypassed | 306 / 450 ns |
| Operation cache, low reuse, enabled / bypassed | 519 / 470 ns |
| Operation cache, warm fixture, enabled / bypassed | 98.9 / 280 ns |
| Public fixture, traced | 18,447 ns |

Typed caching helped when the second read reused the first conversion; the low-reuse difference was small and changed direction across runs. Operation caching saved time with repeated predicates and cost time when all predicates were distinct. Capturing the public-batch trace took about 12.6× the untraced CPU time in this run.
