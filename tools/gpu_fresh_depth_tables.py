"""Summarise the fresh depth runs and set each condition beside its prediction.

    python tools/gpu_fresh_depth_tables.py

examples/gpu_queue_study/fresh_depth_run.py writes the runs to
docs/evidence/gpu-fresh-depth-runs.json and one sample for every calculation that started to
docs/evidence/gpu-fresh-depth-runs-samples.json.gz. The predictions are
docs/evidence/gpu-enqueue-predictions.json, which hold the measured launch time and new
seeds. The metrics, the percentiles and the 25 percent rule for a miss are those of
tools/gpu_depth_run_tables.py. The adopted age has a tail here too, and it rests on the
adopted results of a condition, which are fewer than its starts. This file needs only the
standard library, so the comparison can be checked on a machine with no GPU.
"""
import importlib.util
import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"
RUNS = EVIDENCE / "gpu-fresh-depth-runs.json"
SAMPLES = EVIDENCE / "gpu-fresh-depth-runs-samples.json.gz"
PREDICTIONS = EVIDENCE / "gpu-enqueue-predictions.json"

spec = importlib.util.spec_from_file_location("gpu_depth_run_tables",
                                              Path(__file__).with_name("gpu_depth_run_tables.py"))
depth_tables = importlib.util.module_from_spec(spec)
spec.loader.exec_module(depth_tables)

KEYS = depth_tables.KEYS
TARGET_STARTS = depth_tables.TAIL_COUNT
ORDER_SEED = 61
ROUND_CONDITIONS = 40
WORKER_KEYS = ("submitted", "computed", "replaced", "stale", "adopted", "failures", "adopted_check_mismatch")


def case_of(row):
    """The key of one condition, from a prediction, a saved condition or a result row."""
    return tuple(row[key] for key in KEYS)


def round_order(cases, starts, turns, target, number):
    """The conditions of one round: at most ROUND_CONDITIONS of those still short of the target.

    Only the count of starts decides whether a condition runs again. The conditions that have
    run the fewest times come first, so each one has its second turn only after all of them had
    a first. Conditions with equal turns are in that round's own shuffled order, which spreads
    any drift of the desktop load over them. Late rounds hold only the conditions with a low
    computed share.
    """
    short = [case for case in cases if starts.get(case, 0) < target]
    shuffled = random.Random(f"{ORDER_SEED}/{number}").sample(short, len(short))
    return sorted(shuffled, key=lambda case: turns.get(case, 0))[:ROUND_CONDITIONS]


def conditions_from(cases, parts):
    """Join the saved rounds into one entry for each condition, in the order of `cases`."""
    runs = {case: [] for case in cases}
    for number, part in enumerate(parts):
        for position, condition in enumerate(part["conditions"]):
            runs[case_of(condition)].extend(
                {"round": number, "order": position, **run} for run in condition["runs"])
    return [{**dict(zip(KEYS, case)), "runs": runs[case]} for case in cases]


def card_range(runs):
    """Lowest and highest utilization and memory read just before and just after the runs."""
    readings = [[int(field) for field in run[key].split(",")] for run in runs
                for key in ("utilization_memory_clock_before", "utilization_memory_clock_after")]
    return {"utilization_percent": [min(r[0] for r in readings), max(r[0] for r in readings)],
            "memory_mib": [min(r[1] for r in readings), max(r[1] for r in readings)]}


def summarise(condition):
    """One result row from the runs of one condition, with nothing that its samples lack."""
    runs = condition["runs"]
    row = depth_tables.summarise(condition)
    for name, value in row["measured"].items():
        if value is not None:
            present = [item for item in value["runs"] if item is not None]
            row["measured"][name] = {"mean": value["mean"], "low": min(present), "high": max(present),
                                     "runs": len(present)}
    row["adopted_age"] = depth_tables.spread(
        [sample[0] + sample[1] for run in runs for sample in run["samples"]
         if sample[5] & depth_tables.ADOPTED])
    row["rounds"] = len({run["round"] for run in runs})
    row["worker"] = {key: sum(run["worker"][key] for run in runs) for key in WORKER_KEYS}
    late = [run["arrival_lateness_ms"] for run in runs]
    row["arrival_lateness_ms"] = {"mean": statistics.fmean(item["mean"] for item in late),
                                  "highest_p95": max(item["p95"] for item in late),
                                  "max": max(item["max"] for item in late)}
    row["card_between_runs"] = card_range(runs)
    return row


def comparisons(report, predictions):
    found = {case_of(row): row for row in report["rows"]}
    return [{**row, "adopted_age": found[case_of(row)]["adopted_age"]}
            for row in depth_tables.comparisons(report, predictions)]


def tail(spread):
    return " / ".join("none" if spread[f"{name}_ms"] is None else f"{spread[name + '_ms']:.3f}"
                      for name, _ in depth_tables.QUANTILES)


def tail_table(rows):
    head = ["Chunk blocks", "Depth", "Arrivals", "Load", "Starts", "Start delay p50 / p99 / p99.9 (ms)",
            "Adopted", "Adopted age p50 / p99 / p99.9 (ms)"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for row in rows:
        cells = [row["chunk_blocks"], "all" if row["depth"] is None else row["depth"], row["arrival"],
                 f"{row['load']:.1f}", row["starts"], tail(row["start_delay"]), row["adopted_age"]["count"],
                 tail(row["adopted_age"])]
        lines.append("| " + " | ".join(str(value) for value in cells) + " |")
    return "\n".join(lines)


def main():
    report = json.loads(RUNS.read_text(encoding="utf-8"))
    predictions = json.loads(PREDICTIONS.read_text(encoding="utf-8"))
    rows = comparisons(report, predictions)
    print("Each cell is predicted / measured. A star marks a miss over 25 percent.\n")
    print(depth_tables.table(rows, depth_tables.STOP_COLUMNS))
    print()
    print(depth_tables.table(rows, depth_tables.ADOPTION_COLUMNS))
    print()
    print(tail_table(rows))
    print()
    for name, count in depth_tables.miss_counts(rows).items():
        print(f"{name}: {count} of {len(rows)} missed")


if __name__ == "__main__":
    main()
