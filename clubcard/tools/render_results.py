#!/usr/bin/env python3
"""Turn an unfiltered Google Benchmark JSON run into Markdown and PNG charts."""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import shutil
from statistics import median
import subprocess


LABELS = {
    "Clubcard": "Clubcard (known universe)",
    "GatedClubcard": "Clubcard + exact U index",
    "Cascade2017": "CRLite '17 cascade",
    "GatedCascade2017": "CRLite '17 + exact U index",
    "RecSplitBitmap": "RecSplit + bitmap",
    "Bloom": "Bloom (12 bits/member)",
    "Set": "std::set",
    "UnorderedSet": "std::unordered_set",
    "HopscotchSet": "tsl::hopscotch_set",
    "SortedVector": "Sorted vector",
    "Trie": "Sparse byte trie",
    "Marisa": "MARISA static trie*",
}
COLORS = ("#1864ab", "#0b8064", "#9c36b5", "#b54708", "#ab254e")


def read_runs(document):
    groups = defaultdict(list)
    for run in document["benchmarks"]:
        parts = run.get("run_name", run["name"]).split("/")
        if len(parts) < 4:
            continue
        index, dataset, structure, workload = parts[:4]
        if not index.isdecimal() or structure not in LABELS or workload not in {"U", "OOV", "Build"}:
            continue
        if run.get("error_occurred") or run.get("skipped"):
            raise ValueError(f"benchmark did not complete: {run['name']}")
        if run.get("aggregate_name") in (None, "median"):
            groups[(int(index), dataset, structure, workload)].append(run)

    # Prefer the library's median when present. Single-run exports need no aggregates.
    rows = {}
    for key, runs in groups.items():
        aggregated = [r for r in runs if r.get("aggregate_name") == "median"]
        selected = aggregated or runs
        first = selected[0].copy()
        for field in ("cpu_time", "real_time"):
            first[field] = median(r[field] * {"ns": 1, "us": 1e3, "ms": 1e6, "s": 1e9}[r["time_unit"]]
                                  for r in selected)
        rows[key] = first
    return rows


def chart(path, title, unit, columns, rows, converter, logarithmic=False):
    """Rasterize grouped horizontal bars directly with ImageMagick."""
    width, left, right, top = 920, 223, 860, 86
    stride = 16 * len(columns) + 10
    bottom = top + stride * len(rows)
    height = bottom + 66
    values = [value for _, group in rows for value in group]
    if logarithmic:
        low = 10 ** math.floor(math.log10(min(values)))
        high = 10 ** math.ceil(math.log10(max(values)))
        ticks = [10 ** i for i in range(round(math.log10(low)), round(math.log10(high)) + 1)]
        scale = math.log10
    else:
        low = 0
        step = 10 ** math.floor(math.log10(max(values) / 5))
        step *= next(k for k in (1, 2, 5, 10) if k * step >= max(values) / 5)
        high = math.ceil(max(values) / step) * step
        ticks = [i * step for i in range(round(high / step) + 1)]
        scale = float

    def x(value):
        return left + (right - left) * (scale(value) - scale(low)) / (scale(high) - scale(low))

    draw = ["scale 2,2"]

    def text(xx, yy, content, *, centered=False, title=False):
        # Use typographic quotes so filenames cannot end the MVG string.
        label = " ".join(content.splitlines()).replace("\\", "/").replace("'", "’")
        anchor = "middle" if centered else "start"
        font = "DejaVu-Sans-Bold" if title else "DejaVu-Sans"
        draw.append(f"stroke none fill '#172b42' font '{font}' font-size {22 if title else 14} "
                    f"text-anchor {anchor} text {xx:.2f},{yy:.2f} '{label}'")

    def rectangle(x1, y1, x2, y2, color):
        draw.append(f"stroke none fill '{color}' rectangle {x1:.2f},{y1:.2f} {x2:.2f},{y2:.2f}")

    text(18, 30, title, title=True)
    for i, label in enumerate(columns):
        cx = 18 + i * (width - 36) // len(columns)
        rectangle(cx, 48, cx + 13, 61, COLORS[i % len(COLORS)])
        text(cx + 18, 60, label)
    for tick in ticks:
        xx = x(tick)
        draw.append(f"stroke '#cfd9e3' line {xx:.2f},{top - 4} {xx:.2f},{bottom}")
        text(xx, bottom + 21, f"{tick:,g}", centered=True)
    for i, (label, group) in enumerate(rows):
        y = top + i * stride
        text(18, y + 8 * len(columns) + 3, label)
        for j, value in enumerate(group):
            rectangle(left, y + 16 * j, max(left + 0.7, x(value)), y + 16 * j + 12,
                      COLORS[j % len(COLORS)])
    text((left + right) // 2, bottom + 46, unit, centered=True)
    subprocess.run([converter, "-size", f"{width * 2}x{height * 2}", "xc:#f8fafc",
                    "-draw", "\n".join(draw), "-depth", "8", "-strip", str(path)], check=True)


def render(document, output, environment):
    runs = read_runs(document)
    datasets = sorted({key[:2] for key in runs})
    if not datasets:
        raise ValueError("no Clubcard benchmarks in the input")
    has_marisa = any(key[2] == "Marisa" for key in runs)
    structures = [s for s in LABELS if s != "Marisa" or has_marisa]
    charts = output.parent / "charts"
    charts.mkdir(parents=True, exist_ok=True)
    converter = shutil.which("magick") or shutil.which("convert")
    if not converter:
        raise ValueError("rendering PNG charts requires ImageMagick (magick or convert)")

    def get(dataset, structure, workload):
        return runs[(*dataset, structure, workload)]

    counts = [int(get(d, "Clubcard", "U")["queries_per_pass"]) for d in datasets]
    member_counts = [int(get(d, "Clubcard", "U")["universe_members"]) for d in datasets]
    negative_counts = [n - r for n, r in zip(counts, member_counts)]
    names = [d[1] for d in datasets]
    headers = [f"`{name}` ({n:,} keys)" for name, n in zip(names, counts)]
    repetitions = get(datasets[0], "Clubcard", "U").get("repetitions", 1)
    version = document["context"].get("library_version", "unknown version")
    content = ["# Clubcard benchmark results", "", f"{environment}. Google Benchmark {version}; "
               f"{repetitions} repetition(s). Figures are medians when using multiple repetitions. "
               "The input files are separate known universes with synthetic membership labels; "
               "see [methodology](README.md#how-it-works).", "",
               "**Bold values** mark the lowest number in each timing or memory column. "
               "Check the correctness table before comparing exact and approximate lookups.", ""]

    def table(labels, columns, rows):
        # Pad raw Markdown as well as right-aligning the rendered numeric
        # columns, so the file is easy to scan in an editor or on GitHub.
        matrix = [[labels, *columns], *([label, *cells] for label, cells in rows)]
        widths = [max(4, *(len(cell) for cell in column)) for column in zip(*matrix)]

        def line(cells):
            return "| " + " | ".join(cells) + " |"

        for i, row in enumerate(matrix):
            content.append(line([row[0].ljust(widths[0]),
                                 *(cell.rjust(w) for cell, w in zip(row[1:], widths[1:]))]))
            if i == 0:
                content.append(line([":" + "-" * (widths[0] - 1),
                                     *("-" * (w - 1) + ":" for w in widths[1:])]))
        content.append("")

    def highlight_minima(rows, format_value):
        minima = [min((v for v in column if v is not None), default=None)
                  for column in zip(*(values for _, values in rows))]
        return [(label, ["n/a" if v is None else
                         f"**{format_value(v)}**" if v == lowest else format_value(v)
                         for v, lowest in zip(values, minima)]) for label, values in rows]

    def metric(heading, filename, unit, fmt, value, ids=structures, logarithmic=False):
        rows = [(LABELS[s], [value(d, s) for d in datasets]) for s in ids]
        image = charts / f"{filename}.png"
        chart(image, heading, unit, names, rows, converter, logarithmic)
        content.extend([f"## {heading}", "", f"Table units: **{unit.replace(' (log scale)', '')}**.", ""])
        table("Structure", headers, highlight_minima(rows, lambda v: format(v, fmt)))
        content.extend([f"![{heading} by structure and dataset](charts/{image.name})", ""])

    def latency(dataset, structure, workload):
        row = get(dataset, structure, workload)
        return row["cpu_time"] / row["queries_per_pass"]

    metric("In-universe lookup latency", "lookup-in-universe", "CPU ns / lookup", ",.1f",
           lambda d, s: latency(d, s, "U"))
    metric("Out-of-universe lookup latency", "lookup-out-of-universe", "CPU ns / lookup", ",.1f",
           lambda d, s: latency(d, s, "OOV"))
    metric("Retained memory", "memory", "KiB (log scale)", ",.2f",
           lambda d, s: get(d, s, "U")["resident_bytes"] / 1024, logarithmic=True)
    content += ["Memory includes owned strings and container allocations, not allocator overhead, RSS, "
                "or peak construction memory. The gated Clubcard includes its complete universe index.", ""]
    if has_marisa:
        content += ["\\* MARISA is an estimate: `Trie::total_size()` plus the public wrapper and agent "
                    "objects. It does not include private library objects or unreported capacity.", ""]
    content += ["### Retained memory per member", "",
                "Each cell is **bytes / bits per member**: the structure's total retained storage divided "
                "by the number of positive keys in `R`. It is an average, not the size of an individual "
                "record. For gated structures it includes the cost of indexing all of `U`.", ""]
    per_member = [(LABELS[s], [get(d, s, "U")["resident_bytes"] / n if n else None
                               for d, n in zip(datasets, member_counts)]) for s in structures]
    table("Structure", [f"`{name}` ({n:,} members)" for name, n in zip(names, member_counts)],
          highlight_minima(per_member, lambda b: f"{b:,.2f} B / {8 * b:,.2f} bits"))
    metric("Build latency", "build-latency", "wall ms / build", ",.3f",
           lambda d, s: get(d, s, "Build")["real_time"] / 1e6,
           ("Clubcard", "GatedClubcard", "Cascade2017", "GatedCascade2017", "RecSplitBitmap"))
    content += ["Builds start with prepared, labeled keys. Clubcard includes rank fitting, ribbon "
                "construction and exception handling; the 2017 cascade includes all Bloom levels and "
                "scans for false positives; RecSplit includes hashing and bucketing all keys, searching "
                "for split and bijection seeds, and filling the bitmap. A gated build also copies and "
                "sorts the unique universe into "
                "its exact index. File I/O, parsing, label generation, initial block grouping, validation "
                "and final destruction are not timed. Other structures' build times were not measured.", "",
                "## Correctness", "",
                f"Totals across {sum(counts):,} known keys ({sum(negative_counts):,} known nonmembers) "
                f"and {sum(counts):,} outside probes. The false-positive rate is false positives divided "
                "by **known nonmembers**, not by all known keys. The outside hit rate divides positive "
                "replies by **all outside probes**; it is separate from the in-universe rate.", ""]

    def count_rate(hits, total):
        return f"{hits:,} ({hits / total:.2%})" if total else f"{hits:,} (n/a)"

    def hits(dataset, structure, field):
        return int(get(dataset, structure, "U")[field])

    def total(structure, field):
        return sum(hits(d, structure, field) for d in datasets)

    fp, fn, outside = "universe_false_positives", "universe_false_negatives", "outside_hits"
    table("Structure", ["In-universe FP (rate)", "In-universe FN", "Outside hits (rate)"],
          [(LABELS[s], [count_rate(total(s, fp), sum(negative_counts)), f"{total(s, fn):,}",
                        count_rate(total(s, outside), sum(counts))]) for s in structures])

    content += ["### Breakdown by input", "",
                "Only structures with at least one false positive or outside hit are shown below.", ""]
    rows = []
    for s in structures:
        for field, denominators, label in ((fp, negative_counts, "in-universe FP"),
                                          (outside, counts, "outside hits")):
            if total(s, field):
                rows.append((f"{LABELS[s]} — {label}",
                             [count_rate(hits(d, s, field), n) for d, n in zip(datasets, denominators)]))
    if rows:
        table("Structure and metric", headers, rows)
    else:
        content += ["No false positives or outside hits were recorded.", ""]

    if has_marisa:
        ratios = [get(d, "HopscotchSet", "U")["resident_bytes"] / get(d, "Marisa", "U")["resident_bytes"]
                  for d in datasets]
        memory_verdict = ("choose **MARISA** if you can afford slower lookups or want prefix search. "
                          f"Its estimated memory was {min(ratios):.1f}× to {max(ratios):.1f}× smaller "
                          "than hopscotch. Use a sorted vector as a dependency-free middle ground.")
    else:
        memory_verdict = ("use a sorted vector if slower binary search is acceptable. For a more "
                          "compact representation or prefix search, rerun with the optional MARISA trie.")

    largest = datasets[counts.index(max(counts))]
    club_kib = get(largest, "Clubcard", "U")["resident_bytes"] / 1024
    cascade_kib = get(largest, "Cascade2017", "U")["resident_bytes"] / 1024
    rec_bytes = get(largest, "RecSplitBitmap", "U")["resident_bytes"]
    club_ns = latency(largest, "Clubcard", "U")
    cascade_ns = latency(largest, "Cascade2017", "U")
    rec_ns = latency(largest, "RecSplitBitmap", "U")
    core_build = get(largest, "Clubcard", "Build")["real_time"] / 1e6
    rec_build = get(largest, "RecSplitBitmap", "Build")["real_time"] / 1e6
    known_options = ("Clubcard", "Cascade2017", "RecSplitBitmap")
    smallest = min(known_options, key=lambda s: get(largest, s, "U")["resident_bytes"])
    content += ["## Verdict: write once, look up many times", "",
                "- **Exact membership for arbitrary strings, latency first:** use `tsl::hopscotch_set` "
                "when it wins on your workload and its extra memory fits. It trades a larger bucket "
                "array for faster probes. `std::unordered_set` is a standard-library compromise.",
                "- **Exact membership for arbitrary strings, memory first:** " + memory_verdict,
                "- **Guaranteed known-universe queries, with memory as the priority:** "
                f"prefer {LABELS[smallest]} on `{largest[1]}`. Clubcard used {club_kib:.2f} KiB "
                f"at {club_ns:.1f} ns/lookup versus {cascade_kib:.2f} KiB at {cascade_ns:.1f} ns/lookup "
                f"for the 2017 cascade. RecSplit used {rec_bytes / 1024:.2f} KiB "
                f"({8 * rec_bytes / max(counts):.2f} bits per key in `U`) at {rec_ns:.1f} ns/lookup "
                f"and took {rec_build:.2f} ms to build versus {core_build:.2f} ms for Clubcard. "
                "These are measured implementations, not bounds on the algorithms. Do not add a "
                "full universe index just to use Clubcard for arbitrary strings without comparing it "
                "against storing only the target members.",
                "- **Approximate membership:** use Bloom if false positives are acceptable or can be "
                "verified against an existing exact store. It is not a standalone exact set.", ""]
    output.write_text("\n".join(content), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json", type=Path, help="unfiltered Google Benchmark JSON export")
    parser.add_argument("--output", type=Path, default=Path("RESULTS.md"))
    parser.add_argument("--environment", default="Single-threaded benchmark")
    args = parser.parse_args()
    try:
        render(json.loads(args.json.read_text(encoding="utf-8")), args.output, args.environment)
    except (OSError, KeyError, ValueError, IndexError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot render results (use a complete, unfiltered run): {error}\n")


if __name__ == "__main__":
    main()
