"""docs/gpu-pass-factor-results.md holds what the saved factor runs say."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tables_tool = tool("gpu_factor_run_tables")
figure = tool("render_factor_figure")
depth_page = tool("gpu_depth_page")
PAGE = (ROOT / "docs" / "gpu-pass-factor-results.md").read_text(encoding="utf-8")
LOCKED = ("3.11.8 GIL", "3.14.11 GIL")
FREE = "3.14.11 free threaded"
SIZES = (1, 2, 4, 8)


class ResultsPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = tables_tool.load()
        cls.by = {(row["run"], row["chunk_blocks"], row["condition"]): row for row in cls.rows}

    def says(self, text):
        self.assertIn(text, PAGE)

    def locked(self, condition):
        return [self.by[(run, size, condition)] for run in LOCKED for size in SIZES]

    def test_every_table_is_the_tool_output(self):
        for name, table in tables_tool.tables().items():
            self.assertIn(f"\n\n{table}\n", PAGE, name)

    def test_no_row_misses_and_every_median_is_above_its_prediction(self):
        self.assertFalse(any(row["miss"] for row in self.rows))
        self.assertTrue(all(row["relative"] > 0 for row in self.rows))
        self.says(f"None of the {len(self.rows)} rows misses.")
        self.says(f"The furthest is {100 * max(row['relative'] for row in self.rows):.1f} percent above.")
        for condition, words in (("base", "by {} to {} percent for `base`"),
                                 ("graph", "by {} to {} percent for `graph`")):
            found = [100 * row["relative"] for row in self.rows if row["condition"] == condition]
            self.says(words.format(f"{min(found):.1f}", f"{max(found):.1f}"))
        base = [row for row in self.rows if row["condition"] == "base"]
        share = tables_tool.MISS_SHARE
        added = [(1 + share) * row["predicted_ms"] - row["host_ms"]["p50"] for row in base]
        removed = [row["host_ms"]["p50"] - (1 - share) * row["predicted_ms"] for row in base]
        self.says(f"would have needed {min(added):.2f} to {max(added):.2f} ms to become a miss, "
                  f"and a removed one {min(removed):.2f} to {max(removed):.2f} ms")
        self.assertLessEqual(max(abs(row["predicted_effect_ms"]) for row in self.rows
                                 if "effect_ms" in row), 0.001)

    def test_the_largest_effects_on_a_median(self):
        effects = [row["effect_ms"]["p50"] for row in self.rows if "effect_ms" in row]
        self.says(f"The largest effect on a median pass was {-min(effects):.3f} ms, and it came from the CUDA graph")
        self.says(f"The largest addition was {max(effects):.3f} ms.")
        self.assertEqual(min(self.rows, key=lambda row: row.get("effect_ms", {}).get("p50", 0))["condition"],
                         "graph")

    def test_the_graph(self):
        rows = self.locked("graph")
        median = [-row["effect_ms"]["p50"] for row in rows]
        card = [-row["card_effect_ms"] for row in rows]
        self.says(f"`graph` was {min(median):.3f} to {max(median):.3f} ms below `base`")
        self.says(f"at most {max(row['rounds_slower'] for row in rows)} round of 20")
        self.says(f"lower too, by {min(card):.3f} to {max(card):.3f} ms")

    def test_record_query_read_and_thread(self):
        def record(size):
            return [self.by[(run, size, "record")]["effect_ms"]["p50"] for run in LOCKED]

        first, second = record(1)
        self.says(f"`record` added {first:.3f} and {second:.3f} ms with 32 chunks")
        self.says(f"{min(record(2)):.3f} to {max(record(2)):.3f} ms with 16")
        self.says(f"{min(record(4)):.3f} to {max(record(4)):.3f} ms with 8")
        low, high = sorted(record(8))
        self.assertLess(low, 0)
        self.assertGreater(high, 0)
        self.says(f"at {low:.3f} and +{high:.3f} ms")
        apart = max(abs(self.by[(run, size, "query")]["host_ms"]["p50"]
                        - self.by[(run, size, "record")]["host_ms"]["p50"]) for run in LOCKED for size in SIZES)
        self.says(f"differ by at most {apart:.3f} ms")
        near = max(abs(row["effect_ms"]["p50"]) for condition in ("read", "thread")
                   for row in self.locked(condition))
        self.says(f"`read` and `thread` stayed within {near:.3f} ms of `base`")

    def test_the_free_threaded_pair(self):
        def apart(stat):
            return max(abs(self.by[(FREE, size, condition)]["host_ms"][stat]
                           - self.by[("3.14.11 GIL", size, condition)]["host_ms"][stat])
                       for size in SIZES for condition in ("base", "thread"))

        self.says(f"are within {apart('p50'):.3f} ms of the build with the lock")
        self.says(f"The p99 values are within {apart('p99'):.3f} ms and the p99.9 values within "
                  f"{apart('p99_9'):.3f} ms")

    def test_the_tail(self):
        for condition, words in (("base", "p99 sits {} to {} ms above the median for `base`"),
                                 ("graph", "and {} to {} ms above it for `graph`")):
            spread = [row["host_ms"]["p99"] - row["host_ms"]["p50"] for row in self.locked(condition)]
            self.says(words.format(f"{min(spread):.2f}", f"{max(spread):.2f}"))
        for stat, words in (("p99", "Its p99 is {} to {} ms below"), ("p99_9", "and its p99.9 is {} to {} ms below")):
            below = [-row["effect_ms"][stat] for row in self.locked("graph")]
            self.assertGreater(min(below), 0)
            self.says(words.format(f"{min(below):.3f}", f"{max(below):.3f}"))
        tail = [row["effect_ms"]["p99_9"] for row in self.rows if "effect_ms" in row]
        self.says(f"run from {min(tail):.3f} to +{max(tail):.3f} ms")

    def test_the_machine_the_runs_name(self):
        for _, name, _ in tables_tool.RUNS:
            report = json.loads((tables_tool.EVIDENCE / name).read_text(encoding="utf-8"))
            self.says(f"driver {report['driver']}")
            self.says(f"`torch` {report['torch'].split('+')[0]}")
            self.assertEqual(report["host"]["hardware_accelerated_gpu_scheduling"], "on")
            self.assertTrue(report["host"]["high_resolution_waitable_timer"])
        depth = json.loads((tables_tool.EVIDENCE / "gpu-depth-runs.json").read_text(encoding="utf-8"))
        self.says(f"used driver {depth['driver']}.")

    def test_the_numbers_taken_from_the_depth_study(self):
        back_to_back = [entry["back_to_back_host_ms"] for entry in depth_page.trade(depth_page.inputs())]
        self.says(f"back to back passes of {min(back_to_back):.3f} to {max(back_to_back):.3f} ms on the host")
        depth_text = (ROOT / "docs" / "gpu-queue-depth.md").read_text(encoding="utf-8")
        self.assertIn("3.828 ms for all, the median of every completed pass", depth_text)
        self.says("3.828 ms as the median of every completed pass")
        self.assertIn("In all, 470 misses are not explained", depth_text)
        self.assertIn("For 126 of them", depth_text)
        self.says("470 cells are not explained.")
        self.says("126 cells carry the mark `A`")
        costs = json.loads((tables_tool.EVIDENCE / "gpu-factor-costs.json").read_text(encoding="utf-8"))
        launches = [size["launch_us"]["median"] for size in costs["costs"]["sizes"].values()]
        self.says(f"a median of {min(launches):.0f} to {max(launches):.0f} microseconds")


class FigureTests(unittest.TestCase):
    def test_the_committed_figure_matches_the_saved_runs(self):
        self.assertEqual(figure.check_outputs()["evidence"], figure.semantic_record(figure.load_data()))


if __name__ == "__main__":
    unittest.main()
