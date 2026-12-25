"""Predict the fresh depth conditions again with the pass length seen inside the worker.

    python tools/gpu_worker_pass_predictions.py --output docs/evidence/gpu-worker-pass-predictions.json

tools/gpu_enqueue_predictions.py predicts the fresh conditions with passes timed back to back
outside the worker, as long as they took on the card. In the depth runs of November 28, 2026
the passes inside the worker were longer than that. This second prediction changes one thing.
It draws the same passes and stretches each one to a host time drawn from those runs. One
distribution of lengths serves every condition, where the first prediction has the lengths of
each chunk size and depth. The model, the launch times, the seeds, the loads and the load unit
stay the same.

A stopped pass never ran to its end, so its full length is unknown and only known to be
longer than what was measured. Leaving those passes out would favor short passes, because a
long pass is more likely to be stopped. They count here as cut short at their measured length
in the product limit estimate of Kaplan and Meier.

On top of the assumptions of tools/gpu_enqueue_predictions.py, this prediction assumes the following.

1. A pass inside the worker is as long in the fresh runs as it was on November 28, whatever
   made it long that day.
2. The length is spread over the chunks of a pass in proportion to their card times. The
   launch times do not stretch with it.
3. The lengths of consecutive passes have nothing to do with each other.
4. A pass makes the waits it made back to back, although longer chunks could fill the queue
   more often.
5. The moment a pass was cut short says nothing else about its full length. This does not quite
   hold. A stopped pass ends when the chunks it already launched have finished, which takes
   longer in a slow pass, so slow passes are watched for longer and the estimate is pushed up.
   Conditions with unlike passes are pooled too, and that can push it either way.

The report also applies both models to the November conditions, with the seeds and load units
of those runs. The drawn lengths come from the same runs, so that part is hindsight and tests
nothing. This file never reads the fresh runs. It needs only the standard library and this
repository's own package.
"""
import argparse
from bisect import bisect_left
import importlib.util
import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launch_model = sibling("gpu_enqueue_predictions")
runs_tool = sibling("gpu_depth_run_tables")

METRICS = launch_model.METRICS
SIZES = (1, 2, 4, 8)
SHOWN = (("p5_ms", 0.05), ("p50_ms", 0.50), ("p95_ms", 0.95))


class PassLengths:
    """The distribution of a full pass, from samples of tools/gpu_depth_run_tables.py."""

    def __init__(self, samples):
        # At equal lengths a completed pass comes before a stopped one, as the estimate asks.
        ordered = sorted((sample[1], bool(sample[5] & runs_tool.STOPPED)) for sample in samples)
        self.stopped = sum(stopped for _, stopped in ordered)
        self.completed = len(ordered) - self.stopped
        if not self.completed:
            raise ValueError("no pass ran to its end")
        self.lengths, self.shares = [], []
        beyond = 1.0
        for number, (length, stopped) in enumerate(ordered):
            if not stopped:
                beyond *= 1 - 1 / (len(ordered) - number)
                self.lengths.append(length / 1000.0)
                self.shares.append(1 - beyond)
        # What lies beyond the last completed pass is put at the longest pass of all.
        if self.shares[-1] < 1:
            self.lengths.append(ordered[-1][0] / 1000.0)
            self.shares.append(1.0)

    def at(self, share):
        """The length that this share of full passes does not exceed."""
        return self.lengths[min(bisect_left(self.shares, share), len(self.lengths) - 1)]

    def mean(self):
        before, total = 0.0, 0.0
        for length, share in zip(self.lengths, self.shares):
            total += length * (share - before)
            before = share
        return total

    def summary(self):
        return {"completed": self.completed, "stopped": self.stopped, "mean_ms": self.mean(),
                **{name: self.at(share) for name, share in SHOWN}}


def page_label(depth):
    return "all" if depth is None else str(depth)


def stretched(saved, length_ms):
    factor = length_ms / sum(saved["chunk_ms"])
    return {**saved, "chunk_ms": [value * factor for value in saved["chunk_ms"]]}


def predict_condition(row, unit_ms, arrival, load, lengths, seeds):
    """One condition, as launch_model.predict_condition does it, with a length for every pass.

    The passes come from the same random stream as there. Their lengths have a stream of their own.
    """
    results = []
    for seed in seeds:
        rng = random.Random(f"gpu/{arrival}/{load}/{seed}")
        schedule = [t * unit_ms for t in
                    launch_model.queue_model.arrival_times(arrival, load, launch_model.REQUESTS, rng)]
        for repeat in range(launch_model.REPEATS):
            key = f"{row['chunk_blocks']}/{row['depth']}/{arrival}/{load}/{seed}/{repeat}"
            draws, own = random.Random(f"enqueue/{key}"), random.Random(f"worker/{key}")
            draw = (draws.choice if lengths is None else
                    lambda passes: stretched(draws.choice(passes), lengths.at(own.random())))
            results.append(launch_model.simulate(schedule, row["passes"], row["depth"], draw))
    predicted = {}
    for name in METRICS:
        values = [result[name] for result in results if result[name] is not None]
        predicted[name] = ({"mean": statistics.fmean(values), "low": min(values), "high": max(values),
                            "runs": len(values)} if values else None)
    return {**{key: row[key] for key in ("chunk_blocks", "chunks_per_pass", "depth")},
            "arrival": arrival, "load": load, "predicted": predicted}


def inputs():
    def load(name):
        return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))
    return {"cost": load("gpu-enqueue-cost.json"), "launch": load("gpu-enqueue-predictions.json"),
            "november": load("gpu-depth-runs.json"), "november_predictions": load("gpu-depth-predictions.json"),
            "samples": runs_tool.load_samples()}


def november_lengths(data, keep=lambda condition: True):
    return PassLengths(sample for condition in data["samples"]["conditions"] if keep(condition)
                       for run in condition["runs"] for sample in run["samples"])


def back_to_back(cost):
    """The mean pass that ran back to back outside the worker, on the card and on the host clock."""
    return {"card_mean_ms": statistics.fmean(sum(saved["chunk_ms"]) for row in cost["rows"]
                                             for saved in row["passes"]),
            "host_mean_ms": statistics.fmean(row["summary"]["pass_host_mean_ms"] for row in cost["rows"])}


def hindsight(data, lengths, sizes=SIZES):
    """How many of the 240 November cells of each chunk size both models miss."""
    source = {(row["chunk_blocks"], row["depth"]): row for row in data["cost"]["rows"]}
    earlier = data["november_predictions"]
    settings = earlier["settings"]
    counts = {}
    for size in sizes:
        rows = [row for row in earlier["rows"] if row["chunk_blocks"] == size]
        report = {"rows": [row for row in data["november"]["rows"] if row["chunk_blocks"] == size]}
        counts[str(size)] = {}
        for name, used in (("launch_cost", None), ("worker_pass", lengths)):
            again = [predict_condition(source[(size, row["depth"])], settings["time_unit_ms"][str(size)],
                                       row["arrival"], row["load"], used, settings["seeds"])
                     for row in rows]
            counts[str(size)][name] = sum(
                runs_tool.miss_counts(runs_tool.comparisons(report, {"rows": again})).values())
    return counts


def predict(data, sizes=SIZES):
    lengths = november_lengths(data)
    cost, launch = data["cost"], data["launch"]
    units = launch_model.time_units(cost)
    rows = [predict_condition(row, units[row["chunk_blocks"]], arrival, load, lengths, launch_model.SEEDS)
            for row in cost["rows"] if row["chunk_blocks"] in sizes
            for arrival in launch_model.queue_model.ARRIVALS for load in launch_model.LOADS]
    return {
        "schema_version": 1,
        "enqueue_cost_revision": cost["revision"],
        "pass_length_revision": data["november"]["revision"],
        "pass_length_started_utc": data["november"]["started_utc"],
        "settings": launch["settings"],
        "pass_length": {
            **lengths.summary(),
            "mean_by_depth_ms": {page_label(depth): november_lengths(
                data, lambda condition: condition["depth"] == depth).mean() for depth in (1, 2, 4, 8, None)},
            "back_to_back": back_to_back(cost),
            "estimate": "product limit over every pass of the depth runs, a stopped pass counted as cut "
                        "short at its measured length. Host time from the first line of the calculation to "
                        "the return of its closing synchronize",
            "back_to_back_source": "the passes of the enqueue cost run, over every chunk size and depth",
        },
        "november_misses_in_hindsight": hindsight(data, lengths, sizes),
        "note": "Predictions from a model. No fresh depth run was read to make them. Nothing here is a "
                "measurement of a fresh run or a latency bound. The assumptions are listed in "
                "tools/gpu_worker_pass_predictions.py.",
        "rows": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.write_text(json.dumps(predict(inputs()), indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
