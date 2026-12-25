"""Read the fresh depth runs against two predictions, by the rules of docs/gpu-fresh-depth.md.

    python tools/gpu_fresh_depth_reading.py

The rules and this file were written while the runs were still being taken and before any of
them had been compared with a prediction.

A cell is one metric of one condition. A cell the launch cost prediction misses by more than
25 percent gets one of two marks.

W  The second prediction, with the pass length the worker had on November 28, 2026, is
   within 25 percent there.
?  Not explained.

The pass length inside the worker is estimated from the fresh runs the same way as from the
November runs, and set beside both references. W is read as a reason only when the longer pass
came back and there are more W cells than cells that the second prediction alone misses, over
all metrics together.
This file needs only the standard library.
"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fresh = sibling("gpu_fresh_depth_tables")
worker = sibling("gpu_worker_pass_predictions")
page = sibling("gpu_depth_page")
runs_tool = fresh.depth_tables

METRICS = runs_tool.METRICS
KEYS = runs_tool.KEYS
COLUMNS = {name: (title, digits) for name, title, digits in runs_tool.STOP_COLUMNS + runs_tool.ADOPTION_COLUMNS}
OUTCOMES = ("", "W", "?")
CAME_BACK = "as long as on November 28"
EARLIER = ("", "A", "?")


def marked_rows(report, launch, second):
    """Every condition with both predictions, the measurement and the mark of each cell."""
    first_rows = runs_tool.comparisons(report, launch)
    second_rows = runs_tool.comparisons(report, second)
    rows = []
    for one, two in zip(first_rows, second_rows, strict=True):
        metrics = {}
        for name in METRICS:
            missed, other = one["metrics"][name]["miss"], two["metrics"][name]["miss"]
            metrics[name] = {"launch": one["metrics"][name]["predicted"],
                             "worker": two["metrics"][name]["predicted"],
                             "measured": one["metrics"][name]["measured"],
                             "launch_miss": missed, "worker_miss": other,
                             "mark": "" if not missed else "?" if other else "W"}
        rows.append({**{key: one[key] for key in KEYS}, "metrics": metrics})
    return rows


def mark_counts(rows):
    counts = {}
    for name in METRICS:
        cells = [row["metrics"][name] for row in rows]
        counts[name] = {"launch_miss": sum(cell["launch_miss"] for cell in cells),
                        "W": sum(cell["mark"] == "W" for cell in cells),
                        "?": sum(cell["mark"] == "?" for cell in cells),
                        "worker_miss": sum(cell["worker_miss"] for cell in cells),
                        "only_worker_miss": sum(cell["worker_miss"] and not cell["launch_miss"] for cell in cells)}
    return counts


def w_verdict(counts, length):
    """W is a reason when the longer pass came back and the second prediction gains more than it loses."""
    gained, lost = (sum(count[key] for count in counts.values()) for key in ("W", "only_worker_miss"))
    word = "is read as a reason" if gained > lost and length == CAME_BACK else "is not read as a reason"
    return (f"{gained} cells are W and {lost} are missed by the worker pass prediction alone. The length of the "
            f"pass is {length}. W {word}.")


def earlier_marks():
    """The mark each cell got on the November runs, from the page that reads them."""
    data = {"runs": page.load("gpu-depth-runs.json"), "predictions": page.load("gpu-depth-predictions.json")}
    # The marks do not depend on the replay, so the predictions stand in for it.
    same = {page.key_of(row): row["predicted"] for row in data["predictions"]["rows"]}
    return {(page.key_of(row), name): cell["mark"] for row in page.marked_rows(data, same)
            for name, cell in row["metrics"].items()}


def earlier_counts(rows, marks):
    """For each November mark, how the cell of the same name and metric came out this time."""
    counts = {earlier: dict.fromkeys(OUTCOMES, 0) for earlier in EARLIER}
    for row in rows:
        for name, cell in row["metrics"].items():
            counts[marks[page.key_of(row), name]][cell["mark"]] += 1
    return counts


def pass_lengths(conditions, november):
    """The full pass inside the worker over all rounds, then in each round alone.

    Each round holds other conditions, and those differ in their passes. So each one also gets
    the mean of the November samples of the same conditions.
    """
    rounds, held = {}, {}
    for condition in conditions:
        for run in condition["runs"]:
            rounds.setdefault(run["round"], []).extend(run["samples"])
            held.setdefault(run["round"], set()).add(fresh.case_of(condition))
    whole = worker.PassLengths(sample for samples in rounds.values() for sample in samples).summary()
    earlier = {fresh.case_of(condition): [sample for run in condition["runs"] for sample in run["samples"]]
               for condition in november}
    return whole, {number: {**worker.PassLengths(rounds[number]).summary(),
                            "november_mean_ms": worker.PassLengths(
                                sample for case in held[number] for sample in earlier[case]).mean()}
                   for number in sorted(rounds)}


def length_verdict(mean_ms, november_ms, back_to_back_ms):
    """Which reference the mean pass is within 25 percent of. All three are host times, and the
    two bands overlap."""
    near_november = abs(mean_ms - november_ms) <= runs_tool.MISS_SHARE * november_ms
    near_back_to_back = abs(mean_ms - back_to_back_ms) <= runs_tool.MISS_SHARE * back_to_back_ms
    if near_november == near_back_to_back:
        return "undecided"
    return CAME_BACK if near_november else "as short as back to back"


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows])


def mark_table(counts):
    names = ("launch_miss", "W", "?", "worker_miss", "only_worker_miss")
    rows = [[COLUMNS[name][0], *(counts[name][key] for key in names)] for name in METRICS]
    rows.append(["All", *(sum(counts[name][key] for name in METRICS) for key in names)])
    return table(["Metric", "Missed by the launch cost prediction", "W", "Not explained",
                  "Missed by the worker pass prediction", "Missed by the worker pass prediction alone"], rows)


def earlier_table(counts):
    titles = {"": "Within 25 percent", "A": "A, no stop predicted", "?": "Not explained"}
    return table(["Cell on November 28", "Cells", "Within 25 percent now", "W now", "Not explained now"],
                 [[titles[earlier], sum(counts[earlier].values()), *(counts[earlier][mark] for mark in OUTCOMES)]
                  for earlier in EARLIER])


def length_table(whole, rounds, started, second):
    def cells(title, when, item):
        same = item.get("november_mean_ms")
        return [title, when, item["completed"], item["stopped"], f"{item['mean_ms']:.3f}",
                "" if same is None else f"{same:.3f}", *(f"{item[name]:.3f}" for name, _ in worker.SHOWN)]
    rows = [cells(str(number), started[number][:16].replace("T", " "), item) for number, item in rounds.items()]
    rows.append(cells("All", "", whole))
    rows.append(cells("November 28 run", second["pass_length_started_utc"][:16].replace("T", " "),
                      second["pass_length"]))
    return table(["Round", "Started (UTC)", "Completed passes", "Stopped passes", "Mean full pass (ms)",
                  "Same conditions on November 28 (ms)", "p5 (ms)", "p50 (ms)", "p95 (ms)"], rows)


def comparison_table(rows, columns):
    def show(value, digits):
        return "none" if value is None else f"{value:.{digits}f}"
    out = []
    for row in rows:
        line = [row["chunk_blocks"], page.label(row["depth"]), row["arrival"], f"{row['load']:.1f}"]
        for name, _, digits in columns:
            cell = row["metrics"][name]
            line.append(" / ".join(show(cell[side], digits) for side in ("launch", "worker", "measured"))
                        + (f" {cell['mark']}" if cell["mark"] else ""))
        out.append(line)
    return table(["Chunk blocks", "Depth", "Arrivals", "Load", *(title for _, title, _ in columns)], out)


def report_text(report, samples, launch, second, november):
    """Every table and verdict, from the saved runs and both predictions."""
    rows = marked_rows(report, launch, second)
    counts = mark_counts(rows)
    whole, rounds = pass_lengths(samples["conditions"], november["conditions"])
    length = second["pass_length"]
    host = length["back_to_back"]["host_mean_ms"]
    verdict = length_verdict(whole["mean_ms"], length["mean_ms"], host)
    started = [part["started_utc"] for part in report["rounds"]]
    return "\n\n".join([
        mark_table(counts), w_verdict(counts, verdict), earlier_table(earlier_counts(rows, earlier_marks())),
        length_table(whole, rounds, started, second),
        f"A pass back to back takes {host:.3f} ms on the host. The length of the full pass inside the worker "
        f"is {verdict}.",
        "Each cell is the launch cost prediction / the worker pass prediction / measured.",
        comparison_table(rows, runs_tool.STOP_COLUMNS), comparison_table(rows, runs_tool.ADOPTION_COLUMNS),
        fresh.tail_table(fresh.comparisons(report, launch))])


def main():
    if not fresh.RUNS.exists():
        raise SystemExit(f"{fresh.RUNS.name} is not saved yet")
    report, launch, second = (json.loads(path.read_text(encoding="utf-8")) for path in
                              (fresh.RUNS, fresh.PREDICTIONS, EVIDENCE / "gpu-worker-pass-predictions.json"))
    print(report_text(report, runs_tool.load_samples(fresh.SAMPLES), launch, second, runs_tool.load_samples()))


if __name__ == "__main__":
    main()
