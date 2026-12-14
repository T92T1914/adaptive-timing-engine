"""Time the pass under every factor, in shuffled rounds, beside its committed prediction.

Every round runs a block of each chunk size and condition in a new shuffled order, so a
drift of the desktop load spreads over all of them. The run refuses to start unless the
prediction file is committed, unchanged and already on origin/main. The protocol is in
docs/gpu-pass-factors.md. Run from this folder in the GPU environment:

    python factor_run.py --output ../../docs/evidence/gpu-factor-runs.json

A free threaded build runs only the conditions its predictions name:

    python3.14t factor_run.py --output ../../docs/evidence/gpu-factor-runs-free-threaded.json

--quick swaps in a tiny model and a few passes. It shows that the harness runs and says
nothing about the pass under study.
"""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import time

import torch

import model
from arrival_run import LatestWorker, ROOT, new_event, smi
from factor_costs import capture
from factors import CONDITIONS, ArrivalThread, host_receipt, run_pass

sys.path.insert(0, str(ROOT / "tools"))
from gpu_factor_predictions import OUTPUT as PREDICTIONS  # noqa: E402
from gpu_pass_timing_tables import percentile  # noqa: E402

READING = "utilization.gpu,memory.used,clocks.sm"
WARMUP = 5
QUICK = {"sizes": (4,), "rounds": 2, "passes": 3, "width": 64, "batch": 4}


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True,
                          timeout=30).stdout.strip()


def committed_predictions(path=PREDICTIONS):
    """The commit of the prediction file, or SystemExit if a sample would come before it."""
    name = path.relative_to(ROOT).as_posix()
    log = git("log", "-1", "--format=%H%n%cI", "--", name)
    if not log or git("status", "--porcelain", "--", name):
        raise SystemExit("the prediction file is not committed as it stands")
    commit, committed = log.splitlines()
    merged = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "origin/main"], cwd=ROOT,
                            capture_output=True, timeout=30).returncode == 0
    if not merged:
        raise SystemExit("the prediction commit is not on origin/main")
    return commit, committed


def summary(times_ms):
    ordered = sorted(times_ms)
    return {"count": len(ordered), "p50": round(percentile(ordered, 500), 4),
            "p99": round(percentile(ordered, 990), 4), "p99_9": round(percentile(ordered, 999), 4)}


def one_pass(condition, chunk_list, inputs, graph, read):
    """Host time of the pass and card time between an event before it and one after, in ms."""
    torch.cuda.synchronize()
    start = time.perf_counter()
    first = new_event()
    if condition == "graph":
        graph.replay()
    else:
        run_pass(condition, chunk_list, inputs, model.run_chunk, new_event, read)
    last = new_event()
    torch.cuda.synchronize()
    host = (time.perf_counter() - start) * 1000.0
    return host, first.elapsed_time(last)


def check_same_result(chunk_list, inputs, graph, output, read):
    """Every condition has to compute what the plain pass computes."""
    plain = run_pass("base", chunk_list, inputs, model.run_chunk)
    for condition in ("record", "query", "read"):
        if not torch.equal(plain, run_pass(condition, chunk_list, inputs, model.run_chunk, new_event, read)):
            raise SystemExit(f"the {condition} pass computed a different result")
    # The output is an inference tensor, so clearing it also has to be inside inference mode.
    with torch.inference_mode():
        output.zero_()
    graph.replay()
    torch.cuda.synchronize()
    if not torch.allclose(plain, output):
        raise SystemExit("the graph replay computed a different result")


def study(conditions, sizes, rounds, passes, units, order_seed):
    blocks, inputs = model.build()
    chunked = {size: model.chunks(blocks, size) for size in sizes}
    samples = {(size, condition): {"host_ms": [], "card_ms": []} for size in sizes for condition in conditions}
    readings = []
    order = random.Random(order_seed)
    with LatestWorker(lambda request: None) as worker:
        def read():
            # Nothing is ever requested, so the generation never goes stale.
            return worker.stats().generation

        graphs = {}
        for size, chunk_list in chunked.items():
            graph, output = capture(chunk_list, inputs)
            check_same_result(chunk_list, inputs, graph, output, read)
            graphs[size] = graph, output
        for number in range(rounds):
            for size, condition in order.sample(list(samples), len(samples)):
                thread = ArrivalThread(units[str(size)] / 1000.0, seed=number) if condition == "thread" else None
                if thread:
                    thread.__enter__()
                try:
                    for _ in range(WARMUP):
                        one_pass(condition, chunked[size], inputs, graphs[size][0], read)
                    before = smi(READING)
                    arrived = len(thread.arrived) if thread else 0
                    block_start = time.perf_counter()
                    for _ in range(passes):
                        host, card = one_pass(condition, chunked[size], inputs, graphs[size][0], read)
                        samples[(size, condition)]["host_ms"].append(round(host, 4))
                        samples[(size, condition)]["card_ms"].append(round(card, 4))
                    seconds = time.perf_counter() - block_start
                    arrived = len(thread.arrived) - arrived if thread else 0
                finally:
                    if thread:
                        thread.__exit__()
                readings.append({"round": number, "chunk_blocks": size, "condition": condition,
                                 "seconds": round(seconds, 3), "arrivals": arrived,
                                 "utilization_memory_clock_before": before,
                                 "utilization_memory_clock_after": smi(READING)})
            print(f"round {number + 1}/{rounds}", flush=True)
    return samples, readings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="a tiny model and a few passes, for tests")
    args = parser.parse_args(argv)
    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    predictions = json.loads(PREDICTIONS.read_text(encoding="utf-8"))
    settings = predictions["settings"]
    receipt = host_receipt()
    if receipt["free_threaded_build"] and receipt["gil_enabled"]:
        raise SystemExit("this free threaded build has the GIL switched back on, so it is neither build")
    build = "gil" if receipt["gil_enabled"] else "free threaded"
    conditions = [name for name in CONDITIONS if name in settings["conditions"][build]]
    if args.quick:
        model.WIDTH, model.BATCH = QUICK["width"], QUICK["batch"]
        sizes, rounds, passes = QUICK["sizes"], QUICK["rounds"], QUICK["passes"]
        commit = committed = None
    else:
        commit, committed = committed_predictions()
        sizes, rounds = model.CHUNK_SIZES, settings["rounds"]
        passes = settings["passes_per_condition"] // rounds
    revision = git("rev-parse", "HEAD")
    tree_clean = git("status", "--porcelain", "--untracked-files=no") == ""
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    samples, readings = study(conditions, sizes, rounds, passes, settings["time_unit_ms"],
                              settings["order_seed"])
    predicted = {(row["chunk_blocks"], row["condition"]): row["predicted_pass_ms"]
                 for row in predictions["rows"] if row["build"] == build}
    rows = [{"chunk_blocks": size, "condition": condition, "host_ms": summary(kept["host_ms"]),
             "card_ms": summary(kept["card_ms"]),
             "predicted_pass_ms": None if args.quick else predicted[(size, condition)]}
            for (size, condition), kept in samples.items()]
    raw_path = args.output.with_name(args.output.stem + "-samples.json.gz")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps({"schema_version": 1, "conditions": [
        {"chunk_blocks": size, "condition": condition, **kept} for (size, condition), kept in samples.items()]},
        separators=(",", ":")).encode()
    raw_path.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    report = {
        "schema_version": 1, "revision": revision, "tree_clean": tree_clean, "quick": args.quick,
        "build": build, "predictions_commit": commit, "predictions_committed": committed,
        "started_utc": started,
        "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "card": torch.cuda.get_device_name(0), "driver": smi("driver_version"),
        "driver_model": smi("driver_model.current"), "torch": torch.__version__,
        "torch_cuda": torch.version.cuda, "host": receipt,
        "settings": {"sizes": list(sizes), "conditions": conditions, "rounds": rounds,
                     "passes_per_block": passes, "warmup_per_block": WARMUP,
                     "order_seed": settings["order_seed"], "arrival_load": settings["arrival_load"],
                     "percentile": "nearest rank",
                     "desktop_load": "a working desktop. Utilization, memory and core clock are read "
                                     "before and after every block as utilization.gpu,memory.used,clocks.sm"},
        "samples_file": raw_path.name, "samples_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
        "note": "One card, one machine, one model, generated arrivals. The graph replay is a floor for "
                "measuring and no mode of the engine. Nothing here is a latency bound.",
        "rows": rows, "readings": readings,
    }
    args.output.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
