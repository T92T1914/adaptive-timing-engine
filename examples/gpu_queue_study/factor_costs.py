"""Measure what each call in the factor study costs, before any factor is run.

Each number is the host time of one call. No pass is timed here, so nothing this writes
is a sample of a factor. The predictions come from these costs and from the committed
chunk times. Run from this folder in the GPU environment:

    python factor_costs.py --output ../../docs/evidence/gpu-factor-costs.json
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

import torch

import model
from arrival_run import LatestWorker, ROOT, new_event, smi
from factors import ArrivalThread, host_receipt

FULL = {"sizes": model.CHUNK_SIZES, "passes": 200, "calls": 2000}
QUICK = {"sizes": (4,), "passes": 3, "calls": 20}
# A call that takes under a microsecond is timed in batches of this many.
BATCH = 100


def spread_us(seconds):
    """Median, mean and 95th percentile of call times, in microseconds."""
    ordered = sorted(seconds)
    return {"count": len(ordered), "median": round(statistics.median(ordered) * 1e6, 4),
            "mean": round(statistics.fmean(ordered) * 1e6, 4),
            "p95": round(ordered[int(0.95 * (len(ordered) - 1))] * 1e6, 4)}


def timed_call(function):
    start = time.perf_counter()
    result = function()
    return result, time.perf_counter() - start


def chunk_call_costs(chunk_list, inputs, passes):
    """Host time of each launch, of each event record and of a query on unfinished work."""
    launches, records, queries, pending = [], [], [], 0
    for _ in range(passes):
        torch.cuda.synchronize()
        value = inputs
        for chunk in chunk_list:
            value, seconds = timed_call(lambda: model.run_chunk(chunk, value))
            launches.append(seconds)
            event, seconds = timed_call(new_event)
            records.append(seconds)
        done, seconds = timed_call(event.query)
        pending += not done
        queries.append(seconds)
        torch.cuda.synchronize()
    return {"launch_us": spread_us(launches), "record_us": spread_us(records),
            "query_us": spread_us(queries), "queries_on_unfinished_work": pending}


def graph_replay_cost(chunk_list, inputs, passes):
    graph = capture(chunk_list, inputs)[0]
    seconds = []
    for _ in range(passes):
        torch.cuda.synchronize()
        _, elapsed = timed_call(graph.replay)
        seconds.append(elapsed)
    torch.cuda.synchronize()
    return spread_us(seconds)


def capture(chunk_list, inputs):
    """Capture one pass of the chunks as a CUDA graph. Returns the graph and its output."""
    for _ in range(3):
        value = inputs
        for chunk in chunk_list:
            value = model.run_chunk(chunk, value)
    torch.cuda.synchronize()
    graph = torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph):
        value = inputs
        for chunk in chunk_list:
            value = model.run_chunk(chunk, value)
    return graph, value


def read_cost(calls):
    """Host time of one look at the worker's generation, the read a pass makes."""
    with LatestWorker(lambda request: None) as worker:
        batches = []
        for _ in range(calls):
            start = time.perf_counter()
            for _ in range(BATCH):
                worker.stats().generation
            batches.append((time.perf_counter() - start) / BATCH)
    return spread_us(batches)


def wake_cost(calls):
    """Host time of what the arrival thread does between two sleeps."""
    thread = ArrivalThread(unit_seconds=1.0)
    batches = []
    for _ in range(calls):
        start = time.perf_counter()
        for _ in range(BATCH):
            thread.arrive()
        batches.append((time.perf_counter() - start) / BATCH)
    return spread_us(batches)


def idle_synchronize_cost(calls):
    torch.cuda.synchronize()
    return spread_us([timed_call(torch.cuda.synchronize)[1] for _ in range(calls)])


def study(settings):
    blocks, inputs = model.build()
    for _ in range(3):
        value = inputs
        for chunk in model.chunks(blocks, 1):
            value = model.run_chunk(chunk, value)
    torch.cuda.synchronize()
    sizes = {}
    for size in settings["sizes"]:
        chunk_list = model.chunks(blocks, size)
        sizes[str(size)] = chunk_call_costs(chunk_list, inputs, settings["passes"])
        sizes[str(size)]["replay_us"] = graph_replay_cost(chunk_list, inputs, settings["passes"])
    return {"sizes": sizes, "read_us": read_cost(settings["calls"]), "wake_us": wake_cost(settings["calls"]),
            "idle_synchronize_us": idle_synchronize_cost(settings["calls"])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="a short run for tests")
    args = parser.parse_args(argv)
    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    settings = QUICK if args.quick else FULL
    reading = "utilization.gpu,memory.used,clocks.sm"
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    before = smi(reading)
    costs = study(settings)
    source = json.loads((ROOT / "docs" / "evidence" / "gpu-service-time.json").read_text(encoding="utf-8"))
    report = {
        "schema_version": 1,
        "revision": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                                   check=True, timeout=30).stdout.strip(),
        "started_utc": started,
        "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "card": torch.cuda.get_device_name(0), "driver": smi("driver_version"),
        "driver_model": smi("driver_model.current"), "toolkit": source["toolkit"],
        "torch": torch.__version__, "torch_cuda": torch.version.cuda, "host": host_receipt(),
        "utilization_memory_clock_before": before, "utilization_memory_clock_after": smi(reading),
        "settings": {"passes": settings["passes"], "calls": settings["calls"], "batch": BATCH,
                     "unit": "microseconds of host time for one call"},
        "note": "Costs of single calls on one card and one machine. No pass time is recorded.",
        "costs": costs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
