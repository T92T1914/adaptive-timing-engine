"""Read the fresh depth runs against two predictions, by the rules of docs/gpu-fresh-depth.md.

    python tools/gpu_fresh_depth_reading.py

The rules and this file were written while the runs were still being taken and before any of
them had been compared with a prediction.

A cell is one metric of one condition. A cell the launch cost prediction misses by more than
25 percent gets one of two marks.

W  The second prediction, with the pass length the worker had on November 28, 2026, is
   within 25 percent there.
?  Not explained.

The pass length inside the worker is estimated from the fresh runs the same way as from the
November runs, and set beside both references. W is read as a reason only when the longer pass
came back and there are more W cells than cells that the second prediction alone misses, over
all metrics together.

One table says what disturbed each round. It gives no cell a mark.

The start delay and the adopted age get their p99 and p99.9 with an interval, made by drawing
whole runs again, and with the value of each seed. Runs that did not end by the rule of that
page are not read. This file needs only the standard library.
"""
import importlib.util
import json
from pathlib import Path
import random

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fresh = sibling("gpu_fresh_depth_tables")
worker = sibling("gpu_worker_pass_predictions")
page = sibling("gpu_depth_page")
runs_tool = fresh.depth_tables

METRICS = runs_tool.METRICS
KEYS = runs_tool.KEYS
COLUMNS = {name: (title, digits) for name, title, digits in runs_tool.STOP_COLUMNS + runs_tool.ADOPTION_COLUMNS}
OUTCOMES = ("", "W", "?")
CAME_BACK = "as long as on November 28"
EARLIER = ("", "A", "?")
TAILS = (("p99", 990), ("p99.9", 999))
DRAWS = 2000
# The share of the draws on each side of the interval.
SIDE_PER_MILLE = 25


def marked_rows(report, launch, second):
    """Every condition with both predictions, the measurement and the mark of each cell."""
    first_rows = runs_tool.comparisons(report, launch)
    second_rows = runs_tool.comparisons(report, second)
    rows = []
    for one, two in zip(first_rows, second_rows, strict=True):
        metrics = {}
        for name in METRICS:
            missed, other = one["metrics"][name]["miss"], two["metrics"][name]["miss"]
            metrics[name] = {"launch": one["metrics"][name]["predicted"],
                             "worker": two["metrics"][name]["predicted"],
                             "measured": one["metrics"][name]["measured"],
                             "launch_miss": missed, "worker_miss": other,
                             "mark": "" if not missed else "?" if other else "W"}
        rows.append({**{key: one[key] for key in KEYS}, "metrics": metrics})
    return rows


def mark_counts(rows):
    counts = {}
    for name in METRICS:
        cells = [row["metrics"][name] for row in rows]
        counts[name] = {"launch_miss": sum(cell["launch_miss"] for cell in cells),
                        "W": sum(cell["mark"] == "W" for cell in cells),
                        "?": sum(cell["mark"] == "?" for cell in cells),
                        "worker_miss": sum(cell["worker_miss"] for cell in cells),
                        "only_worker_miss": sum(cell["worker_miss"] and not cell["launch_miss"] for cell in cells)}
    return counts


def w_verdict(counts, length):
    """W is a reason when the longer pass came back and the second prediction gains more than it loses."""
    gained, lost = (sum(count[key] for count in counts.values()) for key in ("W", "only_worker_miss"))
    word = "is read as a reason" if gained > lost and length == CAME_BACK else "is not read as a reason"
    return (f"{gained} cells are W and {lost} are missed by the worker pass prediction alone. The length of the "
            f"pass is {length}. W {word}.")


def earlier_marks():
    """The mark each cell got on the November runs, from the page that reads them."""
    data = {"runs": page.load("gpu-depth-runs.json"), "predictions": page.load("gpu-depth-predictions.json")}
    # The marks do not depend on the replay, so the predictions stand in for it.
    same = {page.key_of(row): row["predicted"] for row in data["predictions"]["rows"]}
    return {(page.key_of(row), name): cell["mark"] for row in page.marked_rows(data, same)
            for name, cell in row["metrics"].items()}


def earlier_counts(rows, marks):
    """For each November mark, how the cell of the same name and metric came out this time."""
    counts = {earlier: dict.fromkeys(OUTCOMES, 0) for earlier in EARLIER}
    for row in rows:
        for name, cell in row["metrics"].items():
            counts[marks[page.key_of(row), name]][cell["mark"]] += 1
    return counts


def pass_lengths(conditions, november):
    """The full pass inside the worker over all rounds, then in each round alone.

    Each round holds other conditions, and those differ in their passes. So each one also gets
    the mean of the November samples of the same conditions.
    """
    rounds, held = {}, {}
    for condition in conditions:
        for run in condition["runs"]:
            rounds.setdefault(run["round"], []).extend(run["samples"])
            held.setdefault(run["round"], set()).add(fresh.case_of(condition))
    whole = worker.PassLengths(sample for samples in rounds.values() for sample in samples).summary()
    earlier = {fresh.case_of(condition): [sample for run in condition["runs"] for sample in run["samples"]]
               for condition in november}
    return whole, {number: {**worker.PassLengths(rounds[number]).summary(),
                            "november_mean_ms": worker.PassLengths(
                                sample for case in held[number] for sample in earlier[case]).mean()}
                   for number in sorted(rounds)}


def length_verdict(mean_ms, november_ms, back_to_back_ms):
    """Which reference the mean pass is within 25 percent of. All three are host times, and the
    two bands overlap."""
    near_november = abs(mean_ms - november_ms) <= runs_tool.MISS_SHARE * november_ms
    near_back_to_back = abs(mean_ms - back_to_back_ms) <= runs_tool.MISS_SHARE * back_to_back_ms
    if near_november == near_back_to_back:
        return "undecided"
    return CAME_BACK if near_november else "as short as back to back"


def drawn_interval(groups, per_mille, name):
    """The middle 95 percent of one percentile over many draws of whole runs.

    `groups` holds the values of each run. A draw takes as many runs as there are, some of them
    more than once, and reads the percentile of all their values. Values of one run depend on
    each other, so drawing single values would make the interval too narrow. The upper end is
    None when there are too few values to give one even if they were independent. With fewer
    than two runs that hold a value there is no interval.
    """
    if sum(bool(group) for group in groups) < 2:
        return None
    falling = sorted(((value, index) for index, group in enumerate(groups) for value in group), reverse=True)
    rng = random.Random(name)
    drawn = []
    while len(drawn) < DRAWS:
        times = [0] * len(groups)
        for index in rng.choices(range(len(groups)), k=len(groups)):
            times[index] += 1
        total = sum(count * len(group) for count, group in zip(times, groups))
        if not total:
            continue
        # The percentile of the places 1 to total is its own place among them.
        above = total - runs_tool.percentile(range(1, total + 1), per_mille)
        for value, index in falling:
            above -= times[index]
            if above < 0:
                drawn.append(value)
                break
    drawn.sort()
    bounded = (per_mille / 1000) ** len(falling) <= SIDE_PER_MILLE / 1000
    return (runs_tool.percentile(drawn, SIDE_PER_MILLE),
            runs_tool.percentile(drawn, 1000 - SIDE_PER_MILLE) if bounded else None)


def start_delays(samples):
    return [sample[0] for sample in samples]


def adopted_ages(samples):
    return [sample[0] + sample[1] for sample in samples if sample[5] & runs_tool.ADOPTED]


def tails(condition, values_of):
    """The count and p50 of one condition, and each tail with its interval and the value of each seed."""
    groups = [values_of(run["samples"]) for run in condition["runs"]]
    by_seed = {}
    for run, group in zip(condition["runs"], groups, strict=True):
        by_seed.setdefault(run["seed"], []).extend(group)
    whole = sorted(value for group in groups for value in group)
    seeds = [sorted(by_seed[seed]) for seed in sorted(by_seed)]
    return {"count": len(whole), "p50": runs_tool.percentile(whole, 500),
            **{title: {"value": runs_tool.percentile(whole, per_mille),
                       "interval": drawn_interval(groups, per_mille,
                                                  f"{fresh.case_of(condition)}/{values_of.__name__}/{title}"),
                       "seeds": [runs_tool.percentile(values, per_mille) for values in seeds]}
               for title, per_mille in TAILS}}


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows])


def mark_table(counts):
    names = ("launch_miss", "W", "?", "worker_miss", "only_worker_miss")
    rows = [[COLUMNS[name][0], *(counts[name][key] for key in names)] for name in METRICS]
    rows.append(["All", *(sum(counts[name][key] for name in METRICS) for key in names)])
    return table(["Metric", "Missed by the launch cost prediction", "W", "Not explained",
                  "Missed by the worker pass prediction", "Missed by the worker pass prediction alone"], rows)


def earlier_table(counts):
    titles = {"": "Within 25 percent", "A": "A, no stop predicted", "?": "Not explained"}
    return table(["Cell on November 28", "Cells", "Within 25 percent now", "W now", "Not explained now"],
                 [[titles[earlier], sum(counts[earlier].values()), *(counts[earlier][mark] for mark in OUTCOMES)]
                  for earlier in EARLIER])


def length_table(whole, rounds, started, second):
    def cells(title, when, item):
        same = item.get("november_mean_ms")
        return [title, when, item["completed"], item["stopped"], f"{item['mean_ms']:.3f}",
                "" if same is None else f"{same:.3f}", *(f"{item[name]:.3f}" for name, _ in worker.SHOWN)]
    rows = [cells(str(number), started[number][:16].replace("T", " "), item) for number, item in rounds.items()]
    rows.append(cells("All", "", whole))
    rows.append(cells("November 28 run", second["pass_length_started_utc"][:16].replace("T", " "),
                      second["pass_length"]))
    return table(["Round", "Started (UTC)", "Completed passes", "Stopped passes", "Mean full pass (ms)",
                  "Same conditions on November 28 (ms)", "p5 (ms)", "p50 (ms)", "p95 (ms)"], rows)


def noise_table(report, conditions):
    """What disturbed each round, one line for each, from the runs in the samples file."""
    held = [[] for _ in report["rounds"]]
    for condition in conditions:
        for run in condition["runs"]:
            held[run["round"]].append(run)
    rows = []
    for number, (part, runs) in enumerate(zip(report["rounds"], held, strict=True)):
        noise = fresh.noise_of(runs)
        low, high = noise["card_between_runs"]["utilization_percent"]
        rows.append([number, part["started_utc"][:16].replace("T", " "), part["conditions"], noise["runs"],
                     noise["starts"], noise["late_runs"], f"{noise['highest_lateness_p95_ms']:.2f}",
                     f"{noise['highest_lateness_ms']:.2f}", f"{noise['longest_pass_ms']:.3f}", f"{low} to {high}"])
    return table(["Round", "Started (UTC)", "Conditions", "Runs", "Starts",
                  f"Runs over {fresh.LATE_MS:g} ms late at p95", "Highest p95 of lateness (ms)",
                  "Latest arrival (ms)", "Longest pass (ms)", "Card use between runs (percent)"], rows)


def comparison_table(rows, columns):
    def show(value, digits):
        return "none" if value is None else f"{value:.{digits}f}"
    out = []
    for row in rows:
        line = [row["chunk_blocks"], page.label(row["depth"]), row["arrival"], f"{row['load']:.1f}"]
        for name, _, digits in columns:
            cell = row["metrics"][name]
            line.append(" / ".join(show(cell[side], digits) for side in ("launch", "worker", "measured"))
                        + (f" {cell['mark']}" if cell["mark"] else ""))
        out.append(line)
    return table(["Chunk blocks", "Depth", "Arrivals", "Load", *(title for _, title, _ in columns)], out)


def milliseconds(value_us):
    return "none" if value_us is None else f"{value_us / 1000.0:.3f}"


def interval_text(tail):
    if tail["value"] is None:
        return "none"
    if tail["interval"] is None:
        return f"{milliseconds(tail['value'])} (one run, no interval)"
    low, high = tail["interval"]
    ends = f"from {milliseconds(low)}, no upper end" if high is None else f"{milliseconds(low)} to {milliseconds(high)}"
    return f"{milliseconds(tail['value'])} ({ends})"


def tail_table(conditions, values_of, counted):
    seeds = sorted({run["seed"] for condition in conditions for run in condition["runs"]})
    rows = []
    for condition in conditions:
        found = tails(condition, values_of)
        row = [condition["chunk_blocks"], page.label(condition["depth"]), condition["arrival"],
               f"{condition['load']:.1f}", found["count"], milliseconds(found["p50"])]
        for title, _ in TAILS:
            row += [interval_text(found[title]), " / ".join(milliseconds(value) for value in found[title]["seeds"])]
        rows.append(row)
    beside = f"by seed {' / '.join(str(seed) for seed in seeds)}"
    return table(["Chunk blocks", "Depth", "Arrivals", "Load", counted, "p50 (ms)",
                  *(head for title, _ in TAILS for head in (f"{title} (ms)", f"{title} {beside}"))], rows)


def check_ended(report, conditions):
    """Refuse results that hold fewer or more rounds than the rule gives the study."""
    cases = [fresh.case_of(condition) for condition in conditions]
    end = fresh.ended(cases, fresh.rounds_of(report, conditions))
    if end != len(report["rounds"]):
        raise SystemExit(f"{len(report['rounds'])} rounds are in the results, and by the rule in "
                         f"docs/gpu-fresh-depth.md the runs ended after round {end}")


def report_text(report, samples, launch, second, november):
    """Every table and verdict, from the saved runs and both predictions."""
    rows = marked_rows(report, launch, second)
    counts = mark_counts(rows)
    whole, rounds = pass_lengths(samples["conditions"], november["conditions"])
    length = second["pass_length"]
    host = length["back_to_back"]["host_mean_ms"]
    verdict = length_verdict(whole["mean_ms"], length["mean_ms"], host)
    started = [part["started_utc"] for part in report["rounds"]]
    return "\n\n".join([
        mark_table(counts), w_verdict(counts, verdict), earlier_table(earlier_counts(rows, earlier_marks())),
        length_table(whole, rounds, started, second),
        f"A pass back to back takes {host:.3f} ms on the host. The length of the full pass inside the worker "
        f"is {verdict}.",
        "Each cell is the launch cost prediction / the worker pass prediction / measured.",
        comparison_table(rows, runs_tool.STOP_COLUMNS), comparison_table(rows, runs_tool.ADOPTION_COLUMNS),
        "Start delay. Each interval comes from whole runs drawn again.",
        tail_table(samples["conditions"], start_delays, "Starts"),
        "Adopted age, over adopted results only. Each interval comes from whole runs drawn again.",
        tail_table(samples["conditions"], adopted_ages, "Adopted")])


def main():
    if not fresh.RUNS.exists():
        raise SystemExit(f"{fresh.RUNS.name} is not saved yet")
    report, launch, second = (json.loads(path.read_text(encoding="utf-8")) for path in
                              (fresh.RUNS, fresh.PREDICTIONS, EVIDENCE / "gpu-worker-pass-predictions.json"))
    samples = runs_tool.load_samples(fresh.SAMPLES)
    check_ended(report, samples["conditions"])
    print(noise_table(report, samples["conditions"]), end="\n\n")
    print(report_text(report, samples, launch, second, runs_tool.load_samples()))


if __name__ == "__main__":
    main()
