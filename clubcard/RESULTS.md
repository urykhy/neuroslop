# Clubcard benchmark results

Single-threaded Meson release build, GCC 14.2, Intel Core i5-8400, MARISA 0.2.6. Google Benchmark 1.9.1; 3 repetition(s). Figures are medians when using multiple repetitions. The input files are separate known universes with synthetic membership labels; see [methodology](README.md#how-it-works).

**Bold values** mark the lowest number in each timing or memory column. Check the correctness table before comparing exact and approximate lookups.

## In-universe lookup latency

Table units: **CPU ns / lookup**.

| Structure                  | `data.txt` (5,000 keys) | `en_US.dic` (79,013 keys) | `ru_RU.dic` (146,269 keys) |
| :------------------------- | ----------------------: | ------------------------: | -------------------------: |
| Clubcard (known universe)  |                    40.8 |                      45.0 |                       57.6 |
| Clubcard + exact U index   |                   188.9 |                     264.1 |                      377.8 |
| CRLite '17 cascade         |                    62.5 |                      67.9 |                       86.6 |
| CRLite '17 + exact U index |                   215.9 |                     295.3 |                      414.7 |
| RecSplit + bitmap          |                    91.5 |                     100.2 |                      121.8 |
| Bloom (12 bits/member)     |                **23.3** |                  **29.4** |                   **40.7** |
| std::set                   |                   140.7 |                     262.7 |                      385.4 |
| std::unordered_set         |                    60.1 |                      90.9 |                      143.9 |
| tsl::hopscotch_set         |                    27.0 |                      31.5 |                       49.8 |
| Sorted vector              |                   126.5 |                     200.8 |                      331.3 |
| Sparse byte trie           |                   129.4 |                     344.2 |                      432.7 |
| MARISA static trie*        |                   285.3 |                     296.4 |                      555.4 |

![In-universe lookup latency by structure and dataset](charts/lookup-in-universe.png)

## Out-of-universe lookup latency

Table units: **CPU ns / lookup**.

| Structure                  | `data.txt` (5,000 keys) | `en_US.dic` (79,013 keys) | `ru_RU.dic` (146,269 keys) |
| :------------------------- | ----------------------: | ------------------------: | -------------------------: |
| Clubcard (known universe)  |                    40.6 |                      45.8 |                       66.4 |
| Clubcard + exact U index   |                   164.8 |                     259.4 |                      395.9 |
| CRLite '17 cascade         |                    44.6 |                      48.6 |                       70.6 |
| CRLite '17 + exact U index |                   167.0 |                     265.9 |                      399.6 |
| RecSplit + bitmap          |                    89.7 |                     103.3 |                      133.2 |
| Bloom (12 bits/member)     |                **18.6** |                  **22.2** |                   **38.5** |
| std::set                   |                   139.3 |                     268.3 |                      385.6 |
| std::unordered_set         |                    59.2 |                      85.8 |                      143.7 |
| tsl::hopscotch_set         |                    21.8 |                      25.2 |                       42.0 |
| Sorted vector              |                   127.0 |                     204.2 |                      335.1 |
| Sparse byte trie           |                   133.0 |                     357.0 |                      459.3 |
| MARISA static trie*        |                   294.3 |                     312.1 |                      574.1 |

![Out-of-universe lookup latency by structure and dataset](charts/lookup-out-of-universe.png)

## Retained memory

Table units: **KiB**.

| Structure                  | `data.txt` (5,000 keys) | `en_US.dic` (79,013 keys) | `ru_RU.dic` (146,269 keys) |
| :------------------------- | ----------------------: | ------------------------: | -------------------------: |
| Clubcard (known universe)  |                **0.84** |                  **4.22** |                   **7.34** |
| Clubcard + exact U index   |                  244.20 |                  3,102.24 |                   8,440.23 |
| CRLite '17 cascade         |                    1.95 |                     17.73 |                      31.91 |
| CRLite '17 + exact U index |                  245.31 |                  3,115.75 |                   8,464.79 |
| RecSplit + bitmap          |                    3.49 |                     38.04 |                      69.46 |
| Bloom (12 bits/member)     |                    2.06 |                     32.00 |                      58.48 |
| std::set                   |                  110.69 |                  1,537.75 |                   3,546.24 |
| std::unordered_set         |                   89.86 |                  1,201.60 |                   2,939.46 |
| tsl::hopscotch_set         |                  112.08 |                  1,542.09 |                   3,815.40 |
| Sorted vector              |                   67.33 |                    855.69 |                   2,299.21 |
| Sparse byte trie           |                  206.53 |                  1,059.93 |                   4,502.12 |
| MARISA static trie*        |                   22.21 |                     84.44 |                     178.72 |

![Retained memory by structure and dataset](charts/memory.png)

Memory includes owned strings and container allocations, not allocator overhead, RSS, or peak construction memory. The gated Clubcard includes its complete universe index.

\* MARISA is an estimate: `Trie::total_size()` plus the public wrapper and agent objects. It does not include private library objects or unreported capacity.

### Retained memory per member

Each cell is **bytes / bits per member**: the structure's total retained storage divided by the number of positive keys in `R`. It is an average, not the size of an individual record. For gated structures it includes the cost of indexing all of `U`.

| Structure                  | `data.txt` (1,387 members) | `en_US.dic` (21,825 members) | `ru_RU.dic` (39,904 members) |
| :------------------------- | -------------------------: | ---------------------------: | ---------------------------: |
| Clubcard (known universe)  |     **0.62 B / 4.94 bits** |       **0.20 B / 1.58 bits** |       **0.19 B / 1.51 bits** |
| Clubcard + exact U index   |   180.29 B / 1,442.29 bits |     145.55 B / 1,164.42 bits |     216.59 B / 1,732.72 bits |
| CRLite '17 cascade         |        1.44 B / 11.50 bits |           0.83 B / 6.65 bits |           0.82 B / 6.55 bits |
| CRLite '17 + exact U index |   181.11 B / 1,448.85 bits |     146.19 B / 1,169.49 bits |     217.22 B / 1,737.76 bits |
| RecSplit + bitmap          |        2.58 B / 20.60 bits |          1.78 B / 14.28 bits |          1.78 B / 14.26 bits |
| Bloom (12 bits/member)     |        1.52 B / 12.19 bits |          1.50 B / 12.01 bits |          1.50 B / 12.01 bits |
| std::set                   |      81.72 B / 653.78 bits |        72.15 B / 577.19 bits |        91.00 B / 728.02 bits |
| std::unordered_set         |      66.34 B / 530.72 bits |        56.38 B / 451.02 bits |        75.43 B / 603.45 bits |
| tsl::hopscotch_set         |      82.75 B / 661.99 bits |        72.35 B / 578.82 bits |        97.91 B / 783.27 bits |
| Sorted vector              |      49.71 B / 397.64 bits |        40.15 B / 321.18 bits |        59.00 B / 472.01 bits |
| Sparse byte trie           |   152.48 B / 1,219.81 bits |        49.73 B / 397.85 bits |       115.53 B / 924.25 bits |
| MARISA static trie*        |      16.40 B / 131.16 bits |          3.96 B / 31.70 bits |          4.59 B / 36.69 bits |

## Build latency

Table units: **wall ms / build**.

| Structure                  | `data.txt` (5,000 keys) | `en_US.dic` (79,013 keys) | `ru_RU.dic` (146,269 keys) |
| :------------------------- | ----------------------: | ------------------------: | -------------------------: |
| Clubcard (known universe)  |               **0.216** |                 **3.299** |                  **7.708** |
| Clubcard + exact U index   |                   1.235 |                    23.946 |                     48.718 |
| CRLite '17 cascade         |                   0.335 |                     5.267 |                     12.979 |
| CRLite '17 + exact U index |                   1.356 |                    26.108 |                     53.010 |
| RecSplit + bitmap          |                   3.049 |                    44.214 |                     84.867 |

![Build latency by structure and dataset](charts/build-latency.png)

Builds start with prepared, labeled keys. Clubcard includes rank fitting, ribbon construction and exception handling; the 2017 cascade includes all Bloom levels and scans for false positives; RecSplit includes hashing and bucketing all keys, searching for split and bijection seeds, and filling the bitmap. A gated build also copies and sorts the unique universe into its exact index. File I/O, parsing, label generation, initial block grouping, validation and final destruction are not timed. Other structures' build times were not measured.

## Correctness

Totals across 230,282 known keys (167,166 known nonmembers) and 230,282 outside probes. The false-positive rate is false positives divided by **known nonmembers**, not by all known keys. The outside hit rate divides positive replies by **all outside probes**; it is separate from the in-universe rate.

| Structure                  | In-universe FP (rate) | In-universe FN | Outside hits (rate) |
| :------------------------- | --------------------: | -------------: | ------------------: |
| Clubcard (known universe)  |             0 (0.00%) |              0 |     64,198 (27.88%) |
| Clubcard + exact U index   |             0 (0.00%) |              0 |           0 (0.00%) |
| CRLite '17 cascade         |             0 (0.00%) |              0 |     41,206 (17.89%) |
| CRLite '17 + exact U index |             0 (0.00%) |              0 |           0 (0.00%) |
| RecSplit + bitmap          |             0 (0.00%) |              0 |     63,097 (27.40%) |
| Bloom (12 bits/member)     |         1,096 (0.66%) |              0 |       1,535 (0.67%) |
| std::set                   |             0 (0.00%) |              0 |           0 (0.00%) |
| std::unordered_set         |             0 (0.00%) |              0 |           0 (0.00%) |
| tsl::hopscotch_set         |             0 (0.00%) |              0 |           0 (0.00%) |
| Sorted vector              |             0 (0.00%) |              0 |           0 (0.00%) |
| Sparse byte trie           |             0 (0.00%) |              0 |           0 (0.00%) |
| MARISA static trie*        |             0 (0.00%) |              0 |           0 (0.00%) |

### Breakdown by input

Only structures with at least one false positive or outside hit are shown below.

| Structure and metric                     | `data.txt` (5,000 keys) | `en_US.dic` (79,013 keys) | `ru_RU.dic` (146,269 keys) |
| :--------------------------------------- | ----------------------: | ------------------------: | -------------------------: |
| Clubcard (known universe) — outside hits |          1,466 (29.32%) |           22,160 (28.05%) |            40,572 (27.74%) |
| CRLite '17 cascade — outside hits        |            892 (17.84%) |           14,298 (18.10%) |            26,016 (17.79%) |
| RecSplit + bitmap — outside hits         |          1,396 (27.92%) |           21,781 (27.57%) |            39,920 (27.29%) |
| Bloom (12 bits/member) — in-universe FP  |              27 (0.75%) |               383 (0.67%) |                686 (0.64%) |
| Bloom (12 bits/member) — outside hits    |              36 (0.72%) |               553 (0.70%) |                946 (0.65%) |

## Verdict: write once, look up many times

- **Exact membership for arbitrary strings, latency first:** use `tsl::hopscotch_set` when it wins on your workload and its extra memory fits. It trades a larger bucket array for faster probes. `std::unordered_set` is a standard-library compromise.
- **Exact membership for arbitrary strings, memory first:** choose **MARISA** if you can afford slower lookups or want prefix search. Its estimated memory was 5.0× to 21.3× smaller than hopscotch. Use a sorted vector as a dependency-free middle ground.
- **Guaranteed known-universe queries, with memory as the priority:** prefer Clubcard (known universe) on `ru_RU.dic`. Clubcard used 7.34 KiB at 57.6 ns/lookup versus 31.91 KiB at 86.6 ns/lookup for the 2017 cascade. RecSplit used 69.46 KiB (3.89 bits per key in `U`) at 121.8 ns/lookup and took 84.87 ms to build versus 7.71 ms for Clubcard. These are measured implementations, not bounds on the algorithms. Do not add a full universe index just to use Clubcard for arbitrary strings without comparing it against storing only the target members.
- **Approximate membership:** use Bloom if false positives are acceptable or can be verified against an existing exact store. It is not a standalone exact set.
