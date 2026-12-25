"""Set the saved factor runs beside the committed predictions.

The predicted pass comes from the committed predictions file, and the median, p99 and
p99.9 from the saved results files. The effect of a factor is its value minus the base value of the same chunk size and run.
The round count comes from the saved samples, which keep the passes in the order they
ran: it is the number of rounds in which the median of the condition was above the median
of base in the same round.

Run from the repository root:

    python tools/gpu_factor_run_tables.py
"""
import gzip
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "evidence"
PREDICTIONS = EVIDENCE / "gpu-factor-predictions.json"
# Short name, results file and the build whose predictions the run answers.
RUNS = (
    ("3.11.8 GIL", "gpu-factor-runs.json", "gil"),
    ("3.14.11 free threaded", "gpu-factor-runs-free-threaded.json", "free threaded"),
    ("3.14.11 GIL", "gpu-factor-runs-gil-314.json", "gil"),
)
STATS = ("p50", "p99", "p99_9")
# A median further than this from its prediction is a miss, as the protocol fixed.
MISS_SHARE = 0.25


def round_medians(times, rounds):
    size = len(times) // rounds
    return [statistics.median(times[start:start + size]) for start in range(0, len(times), size)]


def load():
    """One row for each condition of each saved run, with its prediction and its effect."""
    predictions = json.loads(PREDICTIONS.read_text(encoding="utf-8"))
    predicted = {(row["build"], row["chunk_blocks"], row["condition"]): row["predicted_pass_ms"]
                 for row in predictions["rows"]}
    rows = []
    for run, name, build in RUNS:
        report = json.loads((EVIDENCE / name).read_text(encoding="utf-8"))
        saved = json.loads(gzip.decompress((EVIDENCE / report["samples_file"]).read_bytes()))
        samples = {(item["chunk_blocks"], item["condition"]): item["host_ms"]
                   for item in saved["conditions"]}
        rounds = report["settings"]["rounds"]
        kept = {(row["chunk_blocks"], row["condition"]): row for row in report["rows"]}
        for (size, condition), row in sorted(kept.items(), key=lambda item: (
                item[0][0], report["settings"]["conditions"].index(item[0][1]))):
            base = kept[(size, "base")]
            pass_ms = predicted[(build, size, condition)]
            relative = (row["host_ms"]["p50"] - pass_ms) / pass_ms
            entry = {
                "run": run, "chunk_blocks": size, "condition": condition, "predicted_ms": pass_ms,
                "host_ms": row["host_ms"], "card_ms": row["card_ms"], "relative": relative,
                "miss": abs(relative) > MISS_SHARE,
            }
            if condition != "base":
                entry["effect_ms"] = {stat: row["host_ms"][stat] - base["host_ms"][stat] for stat in STATS}
                entry["card_effect_ms"] = row["card_ms"]["p50"] - base["card_ms"]["p50"]
                entry["predicted_effect_ms"] = pass_ms - predicted[(build, size, "base")]
                entry["rounds_slower"] = sum(
                    one > other for one, other in zip(round_medians(samples[(size, condition)], rounds),
                                                      round_medians(samples[(size, "base")], rounds)))
                entry["rounds"] = rounds
            rows.append(entry)
    return rows


def signed(value):
    text = f"{value:+.3f}"
    return "0.000" if text in ("+0.000", "-0.000") else text


def table(header, body):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in body]
    return "\n".join(lines)


def effect_table(rows):
    header = ("Run", "Chunk blocks", "Condition", "Predicted effect on the median (ms)",
              "Effect on the median (ms)", "Effect on p99 (ms)", "Effect on p99.9 (ms)",
              "Rounds slower than base, of 20")
    return table(header, [
        (row["run"], row["chunk_blocks"], f"`{row['condition']}`", signed(row["predicted_effect_ms"]),
         *(signed(row["effect_ms"][stat]) for stat in STATS), row["rounds_slower"])
        for row in rows if row["condition"] != "base"])


def pass_table(rows):
    header = ("Run", "Chunk blocks", "Condition", "Predicted pass (ms)", "Median (ms)",
              "Median against predicted", "p99 (ms)", "p99.9 (ms)", "Passes")
    return table(header, [
        (row["run"], row["chunk_blocks"], f"`{row['condition']}`", f"{row['predicted_ms']:.3f}",
         f"{row['host_ms']['p50']:.3f}", f"{100 * row['relative']:+.1f}%", f"{row['host_ms']['p99']:.3f}",
         f"{row['host_ms']['p99_9']:.3f}", f"{row['host_ms']['count']:,}")
        for row in rows])


def pair_table(rows):
    """Free threaded minus GIL, both on 3.14.11, for the two conditions both ran."""
    by = {(row["run"], row["chunk_blocks"], row["condition"]): row["host_ms"] for row in rows}
    header = ("Chunk blocks", "Condition", "Median difference (ms)", "p99 difference (ms)",
              "p99.9 difference (ms)")
    body = []
    for size in (1, 2, 4, 8):
        for condition in ("base", "thread"):
            free, gil = (by[(run, size, condition)] for run in ("3.14.11 free threaded", "3.14.11 GIL"))
            body.append((size, f"`{condition}`", *(signed(free[stat] - gil[stat]) for stat in STATS)))
    return table(header, body)


def tables():
    rows = load()
    return {"effects": effect_table(rows), "pair": pair_table(rows), "passes": pass_table(rows)}


def main():
    for text in tables().values():
        print(text)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
