"""Keep the rounds of the fresh depth study, and write its results when the runs have ended.

    python tools/gpu_fresh_depth_rounds.py --parts PARTS --output docs/evidence/gpu-fresh-depth-runs.json

examples/gpu_queue_study/fresh_depth_run.py saves every round as one file in the PARTS folder,
and it writes the results itself once no condition is short of the target. The runs can also
end earlier, by the rule in docs/gpu-fresh-depth.md, and then this command writes the same two
files. It writes nothing while the runs go on, and it leaves out any round saved after the one
that ended them and says how many. Rounds of different revisions, drivers or environments are
refused, and so are rounds that ran for other predictions than the saved ones. It takes no
sample, and it needs no GPU and only the standard library.
"""
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path

spec = importlib.util.spec_from_file_location("gpu_fresh_depth_tables",
                                              Path(__file__).with_name("gpu_fresh_depth_tables.py"))
fresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fresh)

QUICK = {"sizes": (4,), "depths": (2, None), "arrivals": ("poisson",), "loads": (0.9,), "seeds": (7,),
         "requests": 40, "target": 60}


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
        target = fresh.TARGET_STARTS
    return {"cases": [fresh.case_of(row) for row in rows], "seeds": list(seeds), "requests": requests,
            "target": target, "units": predictions["settings"]["time_unit_ms"]}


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
    """One saved round. A round that ran under anything else than this identity is refused."""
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


def write_report(output, identity, settings, parts, left_out=None):
    """Write the results and their samples. Only a caller that applied the end rule knows `left_out`."""
    conditions = fresh.conditions_from(settings["cases"], parts)
    samples = output.with_name(output.stem + "-samples.json.gz")
    output.parent.mkdir(parents=True, exist_ok=True)
    write_packed(samples, {"schema_version": 1, "conditions": conditions})
    source = json.loads((fresh.ROOT / "docs" / "evidence" / "gpu-service-time.json").read_text(encoding="utf-8"))
    report = {
        "schema_version": 1, **identity, "toolkit": source["toolkit"],
        "started_utc": parts[0]["started_utc"], "finished_utc": parts[-1]["finished_utc"],
        "rounds": [{"conditions": len(part["conditions"]), "started_utc": part["started_utc"],
                    "finished_utc": part["finished_utc"],
                    "noise": fresh.noise_of([run for condition in part["conditions"] for run in condition["runs"]])}
                   for part in parts],
        **({} if left_out is None else {"rounds_saved_after_the_end": left_out}),
        "settings": {
            "seeds": settings["seeds"], "requests_per_run": settings["requests"],
            "target_starts": settings["target"], "order_seed": fresh.ORDER_SEED,
            "conditions_per_round": fresh.ROUND_CONDITIONS,
            "stopping_rule": "a condition runs again, once for every seed, while it holds fewer starts than the "
                             "target. The starts are the computed share times the requests, and no other metric "
                             "is looked at. A round takes the conditions with the fewest turns first, and once "
                             "conditions reach the target, later rounds hold only the others. One turn for "
                             "every condition takes several rounds, and time can pass between them. The study "
                             "can end before every condition holds the target, by the rule in "
                             "docs/gpu-fresh-depth.md, which was written after the first three rounds",
            "depth_null": "every chunk of the pass is queued",
            "time_unit_ms": settings["units"],
            "time_unit": "the time unit of the predictions, the mean host time of a pass with every chunk "
                         "queued in the enqueue cost run",
            "schedule_key": "gpu/{arrival}/{load}/{seed}, as in the predictions. Every round repeats the same "
                            "schedules",
            "arrival_wait": "sleep only, no spin",
            "noise": f"late_runs counts the runs of a round that were more than {fresh.LATE_MS:g} ms late at the "
                     "p95 of their own arrivals. The other values are over every run of the round, and the card "
                     "readings include the study's own load",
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
        "rows": [fresh.summarise(condition) for condition in conditions],
    }
    output.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


def finish(folder, output):
    """Write the results of the rounds up to the one that ended the runs."""
    paths = part_paths(folder)
    if not paths:
        raise SystemExit(f"no round is saved in {folder}")
    identity = json.loads(gzip.decompress(paths[0].read_bytes()))["identity"]
    parts = [read_part(path, identity) for path in paths]
    predictions = json.loads(fresh.PREDICTIONS.read_text(encoding="utf-8"))
    if identity["quick"] or identity["predictions_digest"] != fresh.depth_tables.predictions_digest(predictions):
        raise SystemExit("the rounds ran for other predictions than the saved ones")
    settings = study_settings(predictions, quick=False)
    rounds = [(part["finished_utc"], {fresh.case_of(condition): sum(len(run["samples"]) for run in condition["runs"])
                                      for condition in part["conditions"]}) for part in parts]
    end = fresh.ended(settings["cases"], rounds, settings["target"])
    write_report(output, identity, settings, parts[:end], left_out=len(parts) - end)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--parts", type=Path, required=True, help="folder that keeps every finished round")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    finish(args.parts, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
