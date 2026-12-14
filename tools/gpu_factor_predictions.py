"""Predict the pass time of every factor from single call costs and committed chunk times.

The model walks one pass with two clocks. The host clock adds the cost of each call. The
card starts a chunk once its launch has returned and the chunk before it has ended, and
takes the mean time of that chunk in the depth chunk time run with every chunk queued.
The first chunk's time there starts on an idle stream, so it already holds its launch.
The pass ends when both clocks have arrived, plus one synchronize.

It assumes the following, and the run is there to test it.

1. The card starts a launched chunk at once. Launches are not held back and sent in
   batches.
2. A call costs what it cost on its own.
3. The chunk times of the earlier run still hold. They came from passes that made events
   and queries, on a different day and desktop load.
4. In the thread condition every arrival costs the pass its full wake, one arrival per
   spacing for the length of the base pass. With no GIL it costs nothing. The wake
   timed is the append and notify alone, not the return from sleep or taking the
   lock back.
5. A graph replay is the chunk times and one synchronize. The measured replay call is
   not used, since the first chunk time already holds an ordinary launch from idle.

Run from the repository root:

    python tools/gpu_factor_predictions.py
"""
import argparse
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
COSTS = ROOT / "docs" / "evidence" / "gpu-factor-costs.json"
CHUNK_TIMES = ROOT / "docs" / "evidence" / "gpu-depth-chunk-times.json"
OUTPUT = ROOT / "docs" / "evidence" / "gpu-factor-predictions.json"

BUILDS = {"gil": ("base", "record", "query", "read", "thread", "graph"),
          "free threaded": ("base", "thread")}
ARRIVAL_LOAD = 1.5
PASSES_PER_CONDITION = 10_000
ROUNDS = 20
ORDER_SEED = 61
MISS_SHARE = 0.25


def pass_ms(chunk_ms, launch, before=0.0, after=0.0, sync=0.0):
    """The length of one pass when every launch costs `launch` with calls around it.

    `before` is paid ahead of every launch but the first and `after` behind every launch.
    """
    host = card = 0.0
    for position, chunk in enumerate(chunk_ms):
        if position:
            host += before
        host += launch
        card = chunk if position == 0 else max(card, host) + chunk
        host += after
    return max(card, host) + sync


def mean_chunk_times(chunk_times):
    """The mean card time of each chunk position, with every chunk queued, by chunk size."""
    return {row["chunk_blocks"]: [statistics.fmean(position) for position in
                                  zip(*(one["chunk_ms"] for one in row["passes"]))]
            for row in chunk_times["rows"] if row["depth"] is None}


def time_units(chunk_times):
    """The mean host time of a pass with every chunk queued, the unit of the arrival load."""
    return {row["chunk_blocks"]: round(statistics.fmean(one["host_ms"] for one in row["passes"]), 3)
            for row in chunk_times["rows"] if row["depth"] is None}


def predict_size(chunk_ms, costs, call_costs, unit_ms, build):
    """Predicted pass time in ms of every condition of one chunk size and build."""
    launch, record, query = (call_costs[name]["median"] / 1000.0
                             for name in ("launch_us", "record_us", "query_us"))
    read = costs["read_us"]["median"] / 1000.0
    wake = costs["wake_us"]["median"] / 1000.0
    sync = costs["idle_synchronize_us"]["median"] / 1000.0
    base = pass_ms(chunk_ms, launch, sync=sync)
    arrivals = base * ARRIVAL_LOAD / unit_ms
    predicted = {
        "base": base,
        "record": pass_ms(chunk_ms, launch, after=record, sync=sync),
        "query": pass_ms(chunk_ms, launch, before=query, after=record, sync=sync),
        "read": pass_ms(chunk_ms, launch, before=read, sync=sync),
        "thread": base + (arrivals * wake if build == "gil" else 0.0),
        "graph": sum(chunk_ms) + sync,
    }
    return {condition: predicted[condition] for condition in BUILDS[build]}


def predict(costs_report, chunk_times):
    costs = costs_report["costs"]
    chunks = mean_chunk_times(chunk_times)
    units = time_units(chunk_times)
    rows = []
    for build in BUILDS:
        for size in sorted(chunks):
            predicted = predict_size(chunks[size], costs, costs["sizes"][str(size)], units[size], build)
            for condition, value in predicted.items():
                rows.append({"build": build, "chunk_blocks": size, "condition": condition,
                             "predicted_pass_ms": round(value, 4),
                             "predicted_added_ms": round(value - predicted["base"], 4)})
    return {
        "schema_version": 1,
        "costs_started_utc": costs_report["started_utc"],
        "chunk_times_revision": chunk_times["revision"],
        "settings": {
            "conditions": {build: list(conditions) for build, conditions in BUILDS.items()},
            "passes_per_condition": PASSES_PER_CONDITION, "rounds": ROUNDS, "order_seed": ORDER_SEED,
            "arrival_load": ARRIVAL_LOAD, "time_unit_ms": {str(size): units[size] for size in sorted(units)},
            "compared_with": "the median host time of a pass, from before its first launch to the "
                             "return of its closing synchronize",
            "miss": "a measured median more than 25 percent from the predicted one",
        },
        "note": "Committed before any factor sample. One card, one machine, one model.",
        "rows": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    report = predict(json.loads(COSTS.read_text(encoding="utf-8")),
                     json.loads(CHUNK_TIMES.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    for row in report["rows"]:
        print(f"{row['build']:13} {row['chunk_blocks']} {row['condition']:6} "
              f"{row['predicted_pass_ms']:.4f} ms, added {row['predicted_added_ms']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
