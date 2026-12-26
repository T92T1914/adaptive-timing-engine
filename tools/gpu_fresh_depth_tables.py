"""Summarise the fresh depth runs and set each condition beside its prediction.

    python tools/gpu_fresh_depth_tables.py

examples/gpu_queue_study/fresh_depth_run.py, or tools/gpu_fresh_depth_rounds.py when the runs
end early, writes the runs to docs/evidence/gpu-fresh-depth-runs.json and one sample for every
calculation that started to docs/evidence/gpu-fresh-depth-runs-samples.json.gz. The
predictions are
docs/evidence/gpu-enqueue-predictions.json, which hold the measured launch time and new
seeds. The metrics, the percentiles and the 25 percent rule for a miss are those of
tools/gpu_depth_run_tables.py. The adopted age has a tail here too, and it rests on the
adopted results of a condition, which are fewer than its starts. The rule that ends the runs
is here too, as docs/gpu-fresh-depth.md states it. This file needs only the standard library,
so the comparison can be checked on a machine with no GPU.
"""
from datetime import datetime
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
# The end rule was written on December 25, 2026, before any fresh round was set beside a prediction.
END_DAY = datetime.fromisoformat("2027-01-04T00:00:00+00:00")
LEAST_ROUNDS = 9
# A run counts as late when the p95 of its arrival lateness is over this. Chosen on December 24, 2026,
# after the first round had run.
LATE_MS = 2.0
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


def rounds_of(report, conditions):
    """Every saved round as the time it finished and the starts it gave each of its conditions."""
    rounds = [(part["finished_utc"], {}) for part in report["rounds"]]
    for condition in conditions:
        for run in condition["runs"]:
            added = rounds[run["round"]][1]
            added[case_of(condition)] = added.get(case_of(condition), 0) + len(run["samples"])
    return rounds


def end_of_runs(cases, rounds, target=TARGET_STARTS):
    """The number of rounds after which the runs end, or None while they go on.

    They end once no condition is short of the target. They also end with the first round that
    completes a cycle and finishes at END_DAY or later, with LEAST_ROUNDS saved. A cycle is
    complete when every condition still short of the target has had one more turn. That takes
    three rounds while all 120 conditions are short. Later a round can hold turns of two cycles,
    and then some conditions are one turn ahead of others when the runs end.
    """
    starts, turns = dict.fromkeys(cases, 0), dict.fromkeys(cases, 0)
    cycles = 0
    for number, (finished, added) in enumerate(rounds, start=1):
        for case, count in added.items():
            starts[case] += count
            turns[case] += 1
        short = [turns[case] for case in cases if starts[case] < target]
        if not short:
            return number
        completed, cycles = min(short) > cycles, min(short)
        if completed and number >= LEAST_ROUNDS and datetime.fromisoformat(finished) >= END_DAY:
            return number
    return None


def ended(cases, rounds, target=TARGET_STARTS):
    """The number of rounds the study holds, or SystemExit while its runs go on."""
    end = end_of_runs(cases, rounds, target)
    if end is None:
        raise SystemExit(f"{len(rounds)} rounds are saved, and by the rule in docs/gpu-fresh-depth.md the runs "
                         "have not ended yet")
    return end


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


def noise_of(runs):
    """How disturbed the runs of one round were, with their counts.

    The starts add up the computed share, which has a prediction. The other values have none.
    """
    late = [run["arrival_lateness_ms"] for run in runs]
    return {"runs": len(runs), "starts": sum(len(run["samples"]) for run in runs),
            "late_runs": sum(item["p95"] > LATE_MS for item in late),
            "highest_lateness_p95_ms": max(item["p95"] for item in late),
            "highest_lateness_ms": max(item["max"] for item in late),
            "longest_pass_ms": max(sample[1] for run in runs for sample in run["samples"]) / 1000.0,
            "card_between_runs": card_range(runs)}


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
