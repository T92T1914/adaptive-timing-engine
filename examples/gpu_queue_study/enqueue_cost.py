"""Measure the host time of each chunk launch inside the depth variant.

The pass is `depth.py` with no stale pass, the same one `chunk_depth.py` times, back to back
outside the worker. Each launch is timed on the host from the start of `run_chunk` to the
return of `new_event`, so it holds the kernel launches and the event record and not the wait
for a full queue, which sits between launches. If the driver holds a launch back because too much work is
pending, that time counts as launch cost. The chunk intervals on the card are saved
beside each launch time, so one pass keeps its chunk times, its launch times and its waits
together. Run from this folder:

    python enqueue_cost.py --output ../../docs/evidence/gpu-enqueue-cost.json
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import subprocess
import sys
import time

import torch

import model
from arrival_run import ROOT, new_event, smi
from chunk_depth import DEPTHS, FULL, QUICK, ORDER_SEED, READING
from depth import run_depth


def one_pass(chunk_list, inputs, depth):
    """Return the chunk intervals, the launch times, the host time of the pass and the waits, in ms."""
    launches = []
    started = []

    def launch(chunk, value):
        started.append(time.perf_counter())
        return model.run_chunk(chunk, value)

    def record():
        event = new_event()
        launches.append((time.perf_counter() - started[-1]) * 1000.0)
        return event

    torch.cuda.synchronize()
    start = time.perf_counter()
    first = new_event()
    _, events, waits = run_depth(chunk_list, inputs, depth, launch, record)
    torch.cuda.synchronize()
    host = (time.perf_counter() - start) * 1000.0
    intervals = []
    previous = first
    for event in events:
        intervals.append(previous.elapsed_time(event))
        previous = event
    return intervals, launches, host, waits


def summarise(passes):
    """The enqueue time at each chunk position, pooled over the saved passes."""
    import statistics
    pooled = sorted(value for item in passes for value in item["enqueue_ms"])
    positions = len(passes[0]["enqueue_ms"])
    by_position = [statistics.fmean(item["enqueue_ms"][index] for item in passes) for index in range(positions)]
    return {
        "passes": len(passes), "launch_count": len(pooled),
        "enqueue_mean_ms": statistics.fmean(pooled), "enqueue_median_ms": statistics.median(pooled),
        "enqueue_p95_ms": pooled[int(0.95 * len(pooled))], "enqueue_p99_ms": pooled[int(0.99 * len(pooled))],
        "enqueue_mean_ms_by_position": [round(value, 6) for value in by_position],
        "pass_host_mean_ms": statistics.fmean(item["host_ms"] for item in passes),
        "synchronizes_per_pass": 1 + statistics.fmean(item["waits"] for item in passes),
    }


def study(settings):
    blocks, inputs = model.build()
    chunked = {size: model.chunks(blocks, size) for size in settings["sizes"]}
    for _ in range(settings["warmup"]):
        for chunk_list in chunked.values():
            one_pass(chunk_list, inputs, None)
    cases = [(size, depth) for size in settings["sizes"] for depth in DEPTHS]
    passes = {case: [] for case in cases}
    readings = []
    order = random.Random(ORDER_SEED)
    for number in range(settings["rounds"]):
        for size, depth in order.sample(cases, len(cases)):
            before = smi(READING)
            for _ in range(settings["passes_per_round"]):
                intervals, launches, host, waits = one_pass(chunked[size], inputs, depth)
                passes[(size, depth)].append({
                    "round": number, "chunk_ms": [round(v, 6) for v in intervals],
                    "enqueue_ms": [round(v, 6) for v in launches], "host_ms": round(host, 6), "waits": waits})
            readings.append({"round": number, "chunk_blocks": size, "depth": depth,
                             "utilization_memory_clock_before": before,
                             "utilization_memory_clock_after": smi(READING)})
    rows = [{"chunk_blocks": size, "chunks_per_pass": len(chunked[size]), "depth": depth,
             "summary": summarise(passes[(size, depth)]), "passes": passes[(size, depth)]}
            for size, depth in cases]
    return rows, readings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="a short run for tests")
    args = parser.parse_args(argv)
    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    settings = QUICK if args.quick else FULL
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True, timeout=30).stdout.strip()
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows, readings = study(settings)
    source = json.loads((ROOT / "docs" / "evidence" / "gpu-service-time.json").read_text(encoding="utf-8"))
    report = {
        "schema_version": 1, "revision": revision,
        "card": torch.cuda.get_device_name(0), "driver": smi("driver_version"), "toolkit": source["toolkit"],
        "torch": torch.__version__, "torch_cuda": torch.version.cuda, "python": sys.version.split()[0],
        "started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": {**{key: settings[key] for key in ("rounds", "passes_per_round", "warmup")},
                     "depths": list(DEPTHS), "depth_null": "every chunk of the pass is queued",
                     "order_seed": ORDER_SEED,
                     "enqueue_time": "host time from the start of the chunk launch to the return of the "
                                     "event record, in ms. The wait for a full queue is not included",
                     "chunk_time": "interval on the card between the events after consecutive chunks",
                     "desktop_load": "a working desktop. Utilization, memory and core clock are read "
                                     "before and after every round of a case"},
        "note": "One card, one machine, one model. No pass goes stale and no pass runs inside the worker. "
                "Timing each launch adds two clock reads to the pass. Nothing here is a latency bound.",
        "readings": readings, "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
