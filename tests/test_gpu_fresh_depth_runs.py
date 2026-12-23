"""The fresh depth runs answer the committed predictions and hold 10,000 starts each."""
import ast
import gzip
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gpu_queue_study"

spec = importlib.util.spec_from_file_location("gpu_fresh_depth_tables", ROOT / "tools" / "gpu_fresh_depth_tables.py")
tables = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tables)
ADOPTED = tables.depth_tables.ADOPTED
STOPPED = tables.depth_tables.STOPPED


def single_run(seed, samples, mean=0.2, p95=0.4, highest=0.9, before="7, 4000, 210", after="60, 4100, 2700"):
    adopted = sum(1 for sample in samples if sample[5] & ADOPTED)
    return {"seed": seed, "requests": 4, "samples": samples,
            "utilization_memory_clock_before": before, "utilization_memory_clock_after": after,
            "arrival_lateness_ms": {"mean": mean, "p95": p95, "max": highest, "share_over_1ms": 0.0},
            "worker": {"submitted": 4, "computed": len(samples), "replaced": 4 - len(samples),
                       "stale": len(samples) - adopted, "adopted": adopted, "failures": 0,
                       "adopted_check_mismatch": 0}}


class RoundOrderTests(unittest.TestCase):
    cases = [(4, 8, depth, "poisson", load) for depth in (1, 2, 4, None) for load in (0.9, 1.5)]

    def test_a_round_holds_only_the_conditions_still_short_of_the_target(self):
        starts = {self.cases[0]: 100, self.cases[1]: 99, self.cases[2]: 250}
        order = tables.round_order(self.cases, starts, 100, 3)
        self.assertEqual(sorted(order, key=str), sorted([self.cases[1], *self.cases[3:]], key=str))

    def test_each_round_has_its_own_order_and_the_same_one_every_time(self):
        first = tables.round_order(self.cases, {}, 100, 0)
        self.assertEqual(first, tables.round_order(self.cases, {}, 100, 0))
        self.assertNotEqual(first, tables.round_order(self.cases, {}, 100, 1))

    def test_no_round_is_left_once_every_condition_holds_the_target(self):
        self.assertEqual(tables.round_order(self.cases, {case: 100 for case in self.cases}, 100, 2), [])


class FreshSummaryTests(unittest.TestCase):
    case = (4, 8, 2, "poisson", 0.9)

    def condition(self):
        keys = dict(zip(tables.KEYS, self.case))
        parts = [
            {"conditions": [{**keys, "runs": [
                single_run(11, [[100, 2000, 500, 1, 2, STOPPED], [900, 3000, None, 6, 8, ADOPTED]]),
                single_run(58, [[300, 2500, None, 6, 8, ADOPTED]], mean=0.4, p95=0.8, highest=2.5)]}]},
            {"conditions": [{**keys, "runs": [
                single_run(11, [[200, 2600, None, 6, 8, ADOPTED]], before="3, 3900, 210")]}]},
        ]
        return tables.conditions_from([self.case], parts)[0]

    def test_the_rounds_of_a_condition_join_in_order_and_keep_their_place(self):
        runs = self.condition()["runs"]
        self.assertEqual([(run["round"], run["order"], run["seed"]) for run in runs],
                         [(0, 0, 11), (0, 0, 58), (1, 0, 11)])

    def test_the_summary_holds_the_spread_of_the_runs_and_the_age_of_adopted_results(self):
        row = tables.summarise(self.condition())
        self.assertEqual((row["starts"], row["requests"], row["rounds"]), (4, 12, 2))
        self.assertTrue(row["tail_rests_on_fewer_than_10000_starts"])
        self.assertEqual(row["measured"]["computed_share"], {"mean": (0.5 + 0.25 + 0.25) / 3, "low": 0.25,
                                                             "high": 0.5, "runs": 3})
        # Only one of the three runs stopped a pass.
        self.assertEqual(row["measured"]["stopped_pass_ms"], {"mean": 2.0, "low": 2.0, "high": 2.0, "runs": 1})
        self.assertEqual(row["adopted_age"], {"count": 3, "p50_ms": 2.8, "p99_ms": 3.9, "p99_9_ms": 3.9,
                                              "max_ms": 3.9})
        self.assertEqual(row["start_delay"]["count"], 4)
        self.assertEqual(row["worker"]["computed"], 4)
        self.assertEqual(row["card_between_runs"], {"utilization_percent": [3, 60], "memory_mib": [3900, 4100]})
        self.assertEqual((row["arrival_lateness_ms"]["highest_p95"], row["arrival_lateness_ms"]["max"]), (0.8, 2.5))

    def test_a_condition_with_no_adopted_result_has_no_adopted_age(self):
        condition = self.condition()
        condition["runs"] = [single_run(11, [[100, 2000, 500, 1, 2, STOPPED]])] * 2
        for number, run in enumerate(condition["runs"]):
            condition["runs"][number] = {"round": number, "order": 0, **run}
        row = tables.summarise(condition)
        self.assertIsNone(row["measured"]["mean_adopted_age_ms"])
        self.assertEqual(row["adopted_age"]["count"], 0)
        self.assertIn("none / none / none", tables.tail_table([row]))


class FreshRunImportTests(unittest.TestCase):
    def test_the_tables_need_only_the_standard_library(self):
        tree = ast.parse((ROOT / "tools" / "gpu_fresh_depth_tables.py").read_text(encoding="utf-8"))
        names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, set(sys.stdlib_module_names))

    def test_nothing_in_the_package_names_the_fresh_run(self):
        for path in (ROOT / "adaptive_timing").glob("*.py"):
            self.assertNotIn("fresh_depth", path.read_text(encoding="utf-8"), path.name)


@unittest.skipUnless(importlib.util.find_spec("torch"), "torch is not installed here")
class FreshRunCardTests(unittest.TestCase):
    def setUp(self):
        import torch
        if not torch.cuda.is_available():
            self.skipTest("no CUDA device")
        sys.path.insert(0, str(EXAMPLE))
        self.addCleanup(sys.path.remove, str(EXAMPLE))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "fresh.json"
        self.parts = Path(folder.name) / "parts"

    def run_quick(self, *more):
        import fresh_depth_run
        return fresh_depth_run.main(["--quick", "--output", str(self.output), "--parts", str(self.parts), *more])

    def test_a_quick_run_stops_after_a_round_and_goes_on_to_the_target(self):
        self.assertEqual(self.run_quick("--rounds", "1"), 0)
        self.assertFalse(self.output.exists())
        self.assertEqual([path.name for path in self.parts.iterdir()], ["round-00.json.gz"])
        self.assertEqual(self.run_quick(), 0)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        saved = tables.depth_tables.load_samples(self.output.with_name(report["samples_file"]))
        self.assertEqual([row["depth"] for row in report["rows"]], [2, None])
        for condition, row in zip(saved["conditions"], report["rows"], strict=True):
            self.assertEqual(tables.summarise(condition), row)
            # Forty requests a round, so sixty starts need a second one.
            self.assertGreaterEqual(row["rounds"], 2)
            self.assertGreaterEqual(row["starts"], report["settings"]["target_starts"])
            self.assertEqual(row["worker"]["computed"], row["starts"])
            self.assertEqual(row["worker"]["failures"], 0)

    def test_a_round_of_another_revision_is_refused(self):
        self.assertEqual(self.run_quick("--rounds", "1"), 0)
        path = self.parts / "round-00.json.gz"
        part = json.loads(gzip.decompress(path.read_bytes()))
        part["identity"]["revision"] = "0" * 40
        path.write_bytes(gzip.compress(json.dumps(part).encode()))
        with self.assertRaisesRegex(SystemExit, "different revision"):
            self.run_quick()
        self.assertFalse(self.output.exists())

    def test_a_full_run_starts_only_when_the_prediction_guard_lets_it(self):
        import fresh_depth_run
        refusal = SystemExit("the prediction commit is not on origin/main")
        with mock.patch.object(fresh_depth_run, "committed_predictions", side_effect=refusal) as guard, \
                mock.patch.object(fresh_depth_run, "run_round") as run_round:
            with self.assertRaisesRegex(SystemExit, "not on origin/main"):
                fresh_depth_run.main(["--output", str(self.output), "--parts", str(self.parts)])
        guard.assert_called_once_with(tables.PREDICTIONS)
        run_round.assert_not_called()
        self.assertFalse(self.parts.exists())


if __name__ == "__main__":
    unittest.main()
