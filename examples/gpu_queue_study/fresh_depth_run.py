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
short. One sample for every calculation that started goes beside them in a file ending in
-samples.json.gz. From the repository root, python tools/gpu_fresh_depth_tables.py prints
each condition beside its prediction.
"""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import torch

import model
from arrival_run import DEPTH_MODE, ROOT, run_case, smi
from factor_run import committed_predictions, git
from factors import host_receipt

sys.path.insert(0, str(ROOT / "tools"))
import gpu_fresh_depth_tables as tables  # noqa: E402

READING = "utilization.gpu,memory.used,clocks.sm"
QUICK = {"sizes": (4,), "depths": (2, None), "arrivals": ("poisson",), "loads": (0.9,), "seeds": (7,),
         "requests": 40, "target": 60}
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


def study_settings(predictions, quick):
    """The conditions, in the order of the predictions, with their seeds, requests and target."""
    if quick:
        rows = [row for row in predictions["rows"]
                if row["chunk_blocks"] in QUICK["sizes"] and row["depth"] in QUICK["depths"]
                and row["arrival"] in QUICK["arrivals"] and row["load"] in QUICK["loads"]]
        seeds, requests, target = QUICK["seeds"], QUICK["requests"], QUICK["target"]
    else:
        rows = predictions["rows"]
        seeds, requests = predictions["settings"]["seeds"], predictions["settings"]["requests_per_run"]
        target = tables.TARGET_STARTS
    return {"cases": [tables.case_of(row) for row in rows], "seeds": list(seeds), "requests": requests,
            "target": target, "units": predictions["settings"]["time_unit_ms"]}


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


def part_path(folder, number):
    return folder / f"round-{number:02d}.json.gz"


def part_paths(folder):
    """The saved rounds in order. A gap is refused, since a new round would overwrite a later one."""
    found = set(folder.glob("round-*.json.gz"))
    paths = [part_path(folder, number) for number in range(len(found))]
    if found != set(paths):
        raise SystemExit(f"a round is missing before {max(found).name}")
    return paths


def read_part(path, identity):
    part = json.loads(gzip.decompress(path.read_bytes()))
    if part_path(path.parent, part["round"]) != path:
        raise SystemExit(f"{path.name} holds round {part['round']}")
    changed = [key for key in identity if part["identity"].get(key) != identity[key]]
    if changed:
        raise SystemExit(f"{path.name} ran with a different {', '.join(changed)}")
    return part


def write_packed(path, value):
    """Write in one step, so a stopped process never leaves half a round behind."""
    waiting = path.with_name(path.name + ".tmp")
    waiting.write_bytes(gzip.compress(json.dumps(value, separators=(",", ":")).encode(), compresslevel=9,
                                      mtime=0))
    os.replace(waiting, path)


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


def write_report(output, identity, settings, parts):
    conditions = tables.conditions_from(settings["cases"], parts)
    samples = output.with_name(output.stem + "-samples.json.gz")
    output.parent.mkdir(parents=True, exist_ok=True)
    write_packed(samples, {"schema_version": 1, "conditions": conditions})
    source = json.loads((ROOT / "docs" / "evidence" / "gpu-service-time.json").read_text(encoding="utf-8"))
    report = {
        "schema_version": 1, **identity, "toolkit": source["toolkit"],
        "started_utc": parts[0]["started_utc"], "finished_utc": parts[-1]["finished_utc"],
        "rounds": [{"conditions": len(part["conditions"]), "started_utc": part["started_utc"],
                    "finished_utc": part["finished_utc"]} for part in parts],
        "settings": {
            "seeds": settings["seeds"], "requests_per_run": settings["requests"],
            "target_starts": settings["target"], "order_seed": tables.ORDER_SEED,
            "conditions_per_round": tables.ROUND_CONDITIONS,
            "stopping_rule": "a condition runs again, once for every seed, while it holds fewer starts than the "
                             "target. The starts are the computed share times the requests, and no other metric "
                             "is looked at. A round takes the conditions with the fewest turns first, and late "
                             "rounds hold only those with a low computed share. One turn for every "
                             "condition takes several rounds, and time can pass between them",
            "depth_null": "every chunk of the pass is queued",
            "time_unit_ms": settings["units"],
            "time_unit": "the time unit of the predictions, the mean host time of a pass with every chunk "
                         "queued in the enqueue cost run",
            "schedule_key": "gpu/{arrival}/{load}/{seed}, as in the predictions. Every round repeats the same "
                            "schedules",
            "arrival_wait": "sleep only, no spin",
            "arrivals_source": "generated in real time, not from any person",
            "sample": "[delay_us, pass_us, newer_us, waits, launched, flags], see "
                      "tools/gpu_depth_run_tables.py",
            "start_delay": "from just before the request call to the first line of the calculation, any wait "
                           "behind an earlier pass included",
            "adopted_age": "from just before the request call to the return of the closing synchronize, over "
                           "adopted results only",
            "percentile": "nearest rank over the pooled runs of a condition",
            "toolkit": "copied from the service time results, not read during the run",
            "desktop_load": "a working desktop. Utilization, memory and core clock are read before and after "
                            "every run as utilization.gpu,memory.used,clocks.sm and kept with its samples"},
        "samples_file": samples.name, "samples_sha256": hashlib.sha256(samples.read_bytes()).hexdigest(),
        "note": "One card, one machine, one model, generated arrivals. A stopped pass stops itself between "
                "launches, and the chunks it already queued run to their end. Nothing here is a latency bound, "
                "forced cancellation or a measure of human performance.",
        "rows": [tables.summarise(condition) for condition in conditions],
    }
    output.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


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
