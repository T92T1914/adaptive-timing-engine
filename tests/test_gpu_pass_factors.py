"""The factor passes, the predictions of the factor run, the harness and the saved runs."""
from datetime import datetime
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gpu_queue_study"
EVIDENCE = ROOT / "docs" / "evidence"
sys.path.insert(0, str(EXAMPLE))
sys.path.insert(0, str(ROOT / "tools"))

import factors  # noqa: E402
import gpu_factor_predictions  # noqa: E402
from gpu_pass_timing_tables import QUANTILES, percentile  # noqa: E402

# The commit that fixed the predictions and its commit time. Every saved run has to start after it.
PREDICTIONS_COMMIT = "8490f2c667ad19fe15e81be341cbd4f1dd316529"
PREDICTIONS_COMMITTED = "2026-12-13T22:57:55-06:00"
# The revision every saved run started from.
RUN_REVISION = "24dfc9a17286c46aef54fff6623655bc2cd35e2d"
# Each saved run, its build and the Python release it ran on.
SAVED_RUNS = (
    ("gpu-factor-runs.json", "gil", "3.11.8 "),
    ("gpu-factor-runs-free-threaded.json", "free threaded", "3.14.11 "),
    ("gpu-factor-runs-gil-314.json", "gil", "3.14.11 "),
)


class Event:
    def __init__(self, log):
        self.log = log
        log.append("record")

    def query(self):
        self.log.append("query")
        return False

    def synchronize(self):
        self.log.append("wait")


def order_of(condition, chunks=3):
    log = []
    value = factors.run_pass(condition, list(range(chunks)), 0,
                             lambda chunk, value: log.append("launch") or value + 1,
                             lambda: Event(log), lambda: log.append("read"))
    return value, log


class PassOrderTests(unittest.TestCase):
    def test_base_and_thread_only_launch(self):
        for condition in ("base", "thread"):
            self.assertEqual(order_of(condition), (3, ["launch"] * 3))

    def test_record_makes_one_event_after_every_launch(self):
        self.assertEqual(order_of("record"), (3, ["launch", "record"] * 3))

    def test_query_looks_before_every_later_launch_and_never_waits(self):
        self.assertEqual(order_of("query"),
                         (3, ["launch", "record", "query", "launch", "record", "query", "launch", "record"]))

    def test_read_looks_before_every_launch_but_the_first(self):
        self.assertEqual(order_of("read"), (3, ["launch", "read", "launch", "read", "launch"]))

    def test_the_graph_has_no_launch_loop(self):
        with self.assertRaises(ValueError):
            order_of("graph")

    def test_the_arrival_thread_arrives_and_stops(self):
        with factors.ArrivalThread(unit_seconds=0.003) as thread:
            while len(thread.arrived) < 3:
                time.sleep(0.001)
        self.assertFalse(thread._thread.is_alive())

    def test_the_scheduling_setting_is_named_without_a_guess(self):
        self.assertEqual([factors.hags_setting(value) for value in (2, 1, None)], ["on", "off", "not set"])


class PredictionTests(unittest.TestCase):
    def test_a_pass_is_its_chunks_when_launches_are_free(self):
        self.assertAlmostEqual(gpu_factor_predictions.pass_ms([1.0, 2.0, 3.0], 0.0), 6.0)

    def test_a_cost_the_card_hides_does_not_lengthen_the_pass(self):
        self.assertAlmostEqual(gpu_factor_predictions.pass_ms([1.0, 1.0], 0.1, before=0.1), 2.0)

    def test_launches_slower_than_the_card_set_the_pass(self):
        self.assertAlmostEqual(gpu_factor_predictions.pass_ms([0.1, 0.1, 0.1], 1.0, sync=0.5), 3.6)

    def test_every_condition_of_the_protocol_has_a_pass(self):
        self.assertEqual(gpu_factor_predictions.BUILDS["gil"], factors.CONDITIONS)
        self.assertEqual(gpu_factor_predictions.ARRIVAL_LOAD, factors.ARRIVAL_LOAD)

    def test_the_committed_predictions_follow_from_the_committed_costs(self):
        costs = json.loads(gpu_factor_predictions.COSTS.read_text(encoding="utf-8"))
        chunk_times = json.loads(gpu_factor_predictions.CHUNK_TIMES.read_text(encoding="utf-8"))
        kept = json.loads(gpu_factor_predictions.OUTPUT.read_text(encoding="utf-8"))
        self.assertEqual(gpu_factor_predictions.predict(costs, chunk_times), kept)


@unittest.skipUnless(importlib.util.find_spec("torch"), "torch is not installed here")
class HarnessTests(unittest.TestCase):
    def test_a_quick_factor_run_saves_every_condition_of_this_build(self):
        import torch
        if not torch.cuda.is_available():
            self.skipTest("no CUDA device")
        import factor_run
        import model
        width, batch = model.WIDTH, model.BATCH
        try:
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "runs.json"
                self.assertEqual(factor_run.main(["--quick", "--output", str(output)]), 0)
                report = json.loads(output.read_text(encoding="utf-8"))
        finally:
            model.WIDTH, model.BATCH = width, batch
        self.assertTrue(report["quick"])
        self.assertEqual([row["condition"] for row in report["rows"]], report["settings"]["conditions"])
        for row in report["rows"]:
            self.assertEqual(row["host_ms"]["count"], 6)


class SavedFactorRunTests(unittest.TestCase):
    """The saved runs answer the committed predictions as written and name their machine."""

    @classmethod
    def setUpClass(cls):
        cls.predictions = json.loads(gpu_factor_predictions.OUTPUT.read_text(encoding="utf-8"))
        cls.runs = []
        for name, build, python in SAVED_RUNS:
            report = json.loads((EVIDENCE / name).read_text(encoding="utf-8"))
            cls.runs.append((name, build, python, report))

    def test_every_run_started_after_the_prediction_commit(self):
        for name, _, _, report in self.runs:
            with self.subTest(name):
                self.assertFalse(report["quick"])
                self.assertEqual(report["predictions_commit"], PREDICTIONS_COMMIT)
                self.assertEqual(report["predictions_committed"], PREDICTIONS_COMMITTED)
                committed = datetime.fromisoformat(report["predictions_committed"])
                started = datetime.fromisoformat(report["started_utc"])
                self.assertLess(committed, started)
                self.assertLess(started, datetime.fromisoformat(report["finished_utc"]))

    def test_every_run_names_its_machine_and_build(self):
        for name, build, python, report in self.runs:
            with self.subTest(name):
                for key in ("revision", "card", "driver", "driver_model", "torch", "torch_cuda"):
                    self.assertTrue(report[key], key)
                self.assertTrue(report["tree_clean"])
                self.assertEqual(report["build"], build)
                host = report["host"]
                self.assertTrue(host["python"].startswith(python), host["python"])
                self.assertEqual(host["free_threaded_build"], build == "free threaded")
                self.assertEqual(host["gil_enabled"], build == "gil")
                for key in ("high_resolution_waitable_timer", "hardware_accelerated_gpu_scheduling"):
                    self.assertIn(key, host)

    def test_every_condition_of_the_build_has_its_samples_in_rounds(self):
        settings = self.predictions["settings"]
        rounds = settings["rounds"]
        passes = settings["passes_per_condition"] // rounds
        for name, build, _, report in self.runs:
            with self.subTest(name):
                conditions = settings["conditions"][build]
                self.assertEqual(report["settings"]["conditions"], conditions)
                self.assertEqual(report["settings"]["sizes"], [1, 2, 4, 8])
                self.assertEqual((report["settings"]["rounds"], report["settings"]["passes_per_block"]),
                                 (rounds, passes))
                found = sorted((row["chunk_blocks"], row["condition"]) for row in report["rows"])
                self.assertEqual(found, sorted((size, condition) for size in (1, 2, 4, 8)
                                               for condition in conditions))
                for row in report["rows"]:
                    self.assertEqual(row["host_ms"]["count"], settings["passes_per_condition"])
                    self.assertEqual(row["card_ms"]["count"], settings["passes_per_condition"])
                blocks = [(reading["round"], reading["chunk_blocks"], reading["condition"])
                          for reading in report["readings"]]
                self.assertEqual(sorted(blocks), sorted((number, size, condition) for number in range(rounds)
                                                        for size, condition in found))
                for reading in report["readings"]:
                    for key in ("utilization_memory_clock_before", "utilization_memory_clock_after"):
                        fields = [int(field) for field in reading[key].split(",")]
                        self.assertEqual(len(fields), 3)
                        self.assertLessEqual(fields[0], 100)
                    if reading["condition"] == "thread":
                        self.assertGreater(reading["arrivals"], 0)

    def test_each_row_holds_the_prediction_it_answers(self):
        for name, build, _, report in self.runs:
            with self.subTest(name):
                predicted = {(row["chunk_blocks"], row["condition"]): row["predicted_pass_ms"]
                             for row in self.predictions["rows"] if row["build"] == build}
                for row in report["rows"]:
                    self.assertEqual(row["predicted_pass_ms"], predicted[(row["chunk_blocks"], row["condition"])])

    def test_the_summaries_follow_from_the_saved_samples(self):
        for name, _, _, report in self.runs:
            with self.subTest(name):
                path = EVIDENCE / report["samples_file"]
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), report["samples_sha256"])
                saved = json.loads(gzip.decompress(path.read_bytes()))
                kept = {(item["chunk_blocks"], item["condition"]): item for item in saved["conditions"]}
                for row in report["rows"]:
                    item = kept[(row["chunk_blocks"], row["condition"])]
                    for side in ("host_ms", "card_ms"):
                        ordered = sorted(item[side])
                        expected = {"count": len(ordered)}
                        expected.update({key: round(percentile(ordered, per_mille), 4)
                                         for key, per_mille in QUANTILES})
                        self.assertEqual(row[side], expected)

    def test_the_runs_share_one_revision_and_card_and_ran_one_after_another(self):
        reports = [report for _, _, _, report in self.runs]
        for key in ("revision", "card", "driver", "driver_model", "torch", "torch_cuda"):
            self.assertEqual(len({report[key] for report in reports}), 1, key)
        self.assertEqual(reports[0]["revision"], RUN_REVISION)
        for earlier, later in zip(reports, reports[1:]):
            self.assertLess(datetime.fromisoformat(earlier["finished_utc"]),
                            datetime.fromisoformat(later["started_utc"]))

    def test_the_two_314_builds_are_one_python_release_and_one_torch_release(self):
        builds = [report for _, _, python, report in self.runs if python.startswith("3.14")]
        self.assertEqual(len(builds), 2)
        # The source tag in sys.version names the exact CPython commit of the release.
        tags = {report["host"]["python"].split("(tags/", 1)[1].split(",", 1)[0] for report in builds}
        self.assertEqual(len(tags), 1, tags)
        self.assertEqual({(report["torch"], report["torch_cuda"]) for report in builds},
                         {(builds[0]["torch"], builds[0]["torch_cuda"])})
        self.assertEqual({report["host"]["free_threaded_build"] for report in builds}, {False, True})


if __name__ == "__main__":
    unittest.main()
