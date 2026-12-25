"""Run the worker over the fresh depth conditions until each one holds 10,000 starts.

The predictions in docs/evidence/gpu-enqueue-predictions.json use the measured launch time
and arrival schedules that no earlier study used. The study refuses to start unless that file
is committed, unchanged and already on origin/main. Every single run answers it as written:
one schedule of the predictions, with its seed, request count and time unit, through the
depth mode of arrival_run.run_case. --quick skips these checks, takes a few requests of one
older schedule and is only for tests.

A round takes at most 40 of the conditions that still hold fewer than 10,000 starts, those
with the fewest turns first and shuffled among equal turns, and runs each one once for every
seed. More starts therefore come from repeating the schedules and not from longer ones, and
only the count of starts decides whether a condition runs again. Each round is saved in the
--parts folder when it ends, so the study can stop after any round and go on later, and the
card is free in between. Rounds of a different revision, driver or environment are refused,
and so is a folder with a round missing in the middle. A calculation that fails ends the
study before its round is saved. Run from this folder in the GPU environment:

    python fresh_depth_run.py --parts PARTS --output ../../docs/evidence/gpu-fresh-depth-runs.json

--rounds stops after that many more rounds. The results are written once no condition is
short. When the runs end earlier, by the rule in docs/gpu-fresh-depth.md,
tools/gpu_fresh_depth_rounds.py writes them. One sample for every calculation that started
goes beside them in a file ending in -samples.json.gz. From the repository root, python
tools/gpu_fresh_depth_tables.py prints each condition beside its prediction.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import torch

import model
from arrival_run import DEPTH_MODE, ROOT, run_case, smi
from factor_run import committed_predictions, git
from factors import host_receipt

sys.path.insert(0, str(ROOT / "tools"))
from gpu_fresh_depth_rounds import (fresh as tables, part_path, part_paths, read_part,  # noqa: E402
                                    study_settings, write_packed, write_report)

READING = "utilization.gpu,memory.used,clocks.sm"
PRIORITIES = {0x40: "idle", 0x4000: "below normal", 0x20: "normal", 0x8000: "above normal", 0x80: "high",
              0x100: "realtime"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def process_priority():
    """The Windows priority class this process runs in, only read."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetPriorityClass.argtypes = (wintypes.HANDLE,)
    kernel32.GetPriorityClass.restype = wintypes.DWORD
    value = kernel32.GetPriorityClass(kernel32.GetCurrentProcess())
    return PRIORITIES.get(value, str(value))


def run_identity(predictions, quick):
    """Everything that all rounds of one study have to share."""
    if quick:
        commit = committed = None
    else:
        commit, committed = committed_predictions(tables.PREDICTIONS)
        if git("status", "--porcelain", "--untracked-files=no"):
            raise SystemExit("the tree has changes that no revision names")
    return {
        "quick": quick, "revision": git("rev-parse", "HEAD"),
        "predictions_commit": commit, "predictions_committed": committed,
        "predictions_digest": tables.depth_tables.predictions_digest(predictions),
        "card": torch.cuda.get_device_name(0), "driver": smi("driver_version"),
        "driver_model": smi("driver_model.current"), "torch": torch.__version__,
        "torch_cuda": torch.version.cuda, "host": host_receipt(), "process_priority": process_priority(),
    }


def card_reading(attempts=3):
    """Utilization, memory and core clock as three whole numbers. A failed reading is taken again."""
    for _ in range(attempts):
        try:
            reading = smi(READING)
            if len([int(field) for field in reading.split(",")]) == 3:
                return reading
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
    raise SystemExit("nvidia-smi gave no usable reading")


def check_run(result, passes, requests):
    """The worker catches a calculation that raises, so a lost one shows only in the counts."""
    if result["failures"] or len(passes) != result["computed"] \
            or result["computed"] + result["replaced"] != requests:
        raise SystemExit(f"a calculation failed or never ended: {result['failures']} failures, "
                         f"{result['computed']} computed, {len(passes)} samples, {result['replaced']} replaced")


def run_round(order, chunked, inputs, settings):
    conditions = []
    for number, case in enumerate(order):
        size, _, depth, arrival, load = case
        runs = []
        for seed in settings["seeds"]:
            passes = []
            before = card_reading()
            result = run_case(chunked[size], inputs, arrival, load, settings["units"][str(size)] / 1000.0,
                              settings["requests"], seed, DEPTH_MODE, depth=depth, passes=passes)
            after = card_reading()
            check_run(result, passes, settings["requests"])
            runs.append({"seed": seed, "requests": settings["requests"],
                         "utilization_memory_clock_before": before, "utilization_memory_clock_after": after,
                         "arrival_lateness_ms": {key: round(value, 4) for key, value
                                                 in result["arrival_lateness_ms"].items()},
                         "worker": {key: result[key] for key in tables.WORKER_KEYS},
                         # Kept as text until the round ends. As lists, the samples would make every
                         # garbage collection during a later run longer than the one before.
                         "samples": json.dumps(tables.depth_tables.samples_from(passes))})
        conditions.append({**dict(zip(tables.KEYS, case)), "runs": runs})
        print(f"{number + 1}/{len(order)} size {size} depth {depth} {arrival} {load}", flush=True)
    for condition in conditions:
        for run in condition["runs"]:
            run["samples"] = json.loads(run["samples"])
    return conditions


def add_round(starts, turns, part):
    for condition in part["conditions"]:
        case = tables.case_of(condition)
        turns[case] = turns.get(case, 0) + 1
        starts[case] = starts.get(case, 0) + sum(len(run["samples"]) for run in condition["runs"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parts", type=Path, required=True, help="folder that keeps every finished round")
    parser.add_argument("--rounds", type=int, help="stop after this many more rounds")
    parser.add_argument("--quick", action="store_true", help="two conditions and a few starts, for tests")
    args = parser.parse_args(argv)
    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    predictions = json.loads(tables.PREDICTIONS.read_text(encoding="utf-8"))
    settings = study_settings(predictions, args.quick)
    identity = run_identity(predictions, args.quick)
    args.parts.mkdir(parents=True, exist_ok=True)
    paths = part_paths(args.parts)
    starts, turns = {}, {}
    for path in paths:
        add_round(starts, turns, read_part(path, identity))
    left = args.rounds
    chunked = inputs = None
    while order := tables.round_order(settings["cases"], starts, turns, settings["target"], len(paths)):
        if left == 0:
            short = sum(starts.get(case, 0) < settings["target"] for case in settings["cases"])
            print(f"rounds saved: {len(paths)}, conditions below {settings['target']} starts: {short}")
            return 0
        if chunked is None:
            blocks, inputs = model.build()
            for _ in range(3):
                value = inputs
                for chunk in model.chunks(blocks, 1):
                    value = model.run_chunk(chunk, value)
            torch.cuda.synchronize()
            chunked = {case[0]: model.chunks(blocks, case[0]) for case in settings["cases"]}
        print(f"round {len(paths)}, {len(order)} conditions", flush=True)
        started = now()
        part = {"schema_version": 1, "round": len(paths), "identity": identity, "started_utc": started,
                "conditions": run_round(order, chunked, inputs, settings), "finished_utc": now()}
        paths.append(part_path(args.parts, len(paths)))
        write_packed(paths[-1], part)
        add_round(starts, turns, part)
        # The round is on disk. Holding it in memory would slow the collections of the next one.
        del part
        left = None if left is None else left - 1
    write_report(args.output, identity, settings, [read_part(path, identity) for path in paths])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
