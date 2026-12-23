"""The launch cost model does what its assumptions say, and the saved predictions are its output."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gpu_queue_study"
SAVED = ROOT / "docs" / "evidence" / "gpu-enqueue-predictions.json"

spec = importlib.util.spec_from_file_location("gpu_enqueue_predictions", ROOT / "tools" / "gpu_enqueue_predictions.py")
model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model)


def one(depth, schedule, chunks=8, launch=0.0, waits=0):
    saved = [{"chunk_ms": [1.0] * chunks, "enqueue_ms": [launch] * chunks, "waits": waits}]
    return model.simulate(schedule, saved, depth, lambda passes: passes[0])


class EnqueueModelTests(unittest.TestCase):
    def test_checks_follow_the_launches_when_the_queue_never_fills(self):
        begins = model.check_times(10.0, [11.0 + k for k in range(4)], [0.5] * 4, None)
        self.assertEqual(begins, [10.0, 10.5, 11.0, 11.5])

    def test_a_full_queue_holds_the_next_launch_until_the_oldest_chunk_finishes(self):
        finished = [11.0, 12.0, 13.0, 14.0]
        self.assertEqual(model.check_times(10.0, finished, [0.1] * 4, 1), [10.0, 11.0, 12.0, 13.0])
        # A slow launch can run past the finish it waits for.
        self.assertEqual(model.check_times(10.0, finished, [1.5] * 4, 2), [10.0, 11.5, 13.0, 14.5])

    def test_a_free_launch_matches_the_earlier_depth_model(self):
        earlier_spec = importlib.util.spec_from_file_location(
            "gpu_depth_predictions", ROOT / "tools" / "gpu_depth_predictions.py")
        earlier = importlib.util.module_from_spec(earlier_spec)
        earlier_spec.loader.exec_module(earlier)
        for depth in (1, 2, 4):
            saved = [{"chunk_ms": [1.0] * 8, "enqueue_ms": [0.0] * 8, "waits": 6}]
            for schedule in ([0.0, 2.5], [0.0, 4.5], [0.0, 1.0, 2.0, 9.5]):
                new = model.simulate(schedule, saved, depth, lambda p: p[0])
                old = earlier.simulate(schedule, saved, depth, lambda p: p[0])
                for name in ("stopped_pass_ms", "mean_adopted_age_ms", "computed_share", "adopted_share",
                             "synchronizes_per_pass", "stopped_share_of_requests", "stale_gpu_time_share"):
                    self.assertEqual(new[name], old[name], (depth, schedule, name))

    def test_a_launch_that_takes_time_lets_a_late_request_stop_a_pass_queued_in_full(self):
        # Eight chunks of 1 ms, every chunk queued. A request at 0.35 ms stops nothing when launches
        # are free and stops the pass at the fourth launch when each takes 0.1 ms.
        free = one(None, [0.0, 0.35])
        slow = one(None, [0.0, 0.35], launch=0.1)
        self.assertEqual(free["stopped_share_of_requests"], 0.0)
        self.assertEqual(slow["stopped_share_of_requests"], 0.5)
        # Launches begin at 0, 0.1, 0.2, 0.3, 0.4. The check at 0.4 is the first at or after 0.35,
        # so four chunks were launched and the pass ends when the fourth finishes.
        self.assertEqual(slow["stopped_pass_ms"], 4.0)

    def test_a_stopped_pass_makes_its_share_of_the_waits(self):
        result = one(2, [0.0, 2.5], waits=6)
        self.assertEqual(result["synchronizes_per_pass"], (1 + 3.0 + 1 + 6) / 2)

    def test_a_stopped_pass_with_every_chunk_queued_makes_no_waits(self):
        result = one(None, [0.0, 0.35], launch=0.1, waits=5)
        self.assertEqual(result["synchronizes_per_pass"], (1 + 0 + 1 + 5) / 2)

    def test_a_pass_stopped_before_its_first_wait_makes_none_of_them(self):
        # Depth 4 over 8 chunks. Launches begin at 0, 0.1, 0.2 and 0.3, so a request at 0.25 stops
        # the pass at the fourth launch, before any check that waits.
        result = one(4, [0.0, 0.25], launch=0.1, waits=4)
        self.assertEqual(result["synchronizes_per_pass"], (1 + 0 + 1 + 4) / 2)

    def test_a_request_exactly_at_a_launch_stops_the_pass_there(self):
        result = one(None, [0.0, 0.25], launch=0.125)
        self.assertEqual(result["stopped_pass_ms"], 2.0)


class SavedEnqueuePredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads(SAVED.read_text(encoding="utf-8"))
        cls.source = json.loads(model.SOURCE.read_text(encoding="utf-8"))

    def test_every_depth_arrival_and_load_has_a_prediction(self):
        found = [(r["chunk_blocks"], r["depth"], r["arrival"], r["load"]) for r in self.saved["rows"]]
        expected = [(size, depth, arrival, load) for size in (1, 2, 4, 8) for depth in (1, 2, 4, 8, None)
                    for arrival in ("poisson", "periodic", "bursty") for load in (0.9, 1.5)]
        self.assertEqual(found, expected)
        self.assertEqual(self.saved["enqueue_cost_revision"], self.source["revision"])

    def test_the_seeds_are_new_and_the_loads_are_kept(self):
        earlier = json.loads((ROOT / "docs" / "evidence" / "gpu-depth-predictions.json").read_text(encoding="utf-8"))
        self.assertFalse(set(self.saved["settings"]["seeds"]) & set(earlier["settings"]["seeds"]))
        self.assertEqual(self.saved["settings"]["loads"], earlier["settings"]["loads"])
        self.assertEqual(self.saved["settings"]["requests_per_run"], earlier["settings"]["requests_per_run"])

    def test_the_measurement_keeps_one_launch_time_per_chunk_of_every_pass(self):
        self.assertEqual(self.source["schema_version"], 1)
        for row in self.source["rows"]:
            self.assertEqual(len(row["passes"]), row["summary"]["passes"])
            for item in row["passes"]:
                self.assertEqual(len(item["chunk_ms"]), row["chunks_per_pass"])
                self.assertEqual(len(item["enqueue_ms"]), row["chunks_per_pass"])
                self.assertTrue(all(value > 0 for value in item["enqueue_ms"]))

    def assert_close(self, found, saved, where):
        if isinstance(saved, dict):
            self.assertEqual(set(found), set(saved), where)
            for key in saved:
                self.assert_close(found[key], saved[key], f"{where}.{key}")
        elif isinstance(saved, list):
            self.assertEqual(len(found), len(saved), where)
            for number, (one_found, one_saved) in enumerate(zip(found, saved)):
                self.assert_close(one_found, one_saved, f"{where}[{number}]")
        elif isinstance(saved, float):
            self.assertAlmostEqual(found, saved, places=6, msg=where)
        else:
            self.assertEqual(found, saved, where)

    def test_the_script_reproduces_the_whole_saved_report(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "predictions.json"
            self.assertEqual(model.main(["--output", str(output)]), 0)
            again = json.loads(output.read_text(encoding="utf-8"))
        self.assert_close(again, self.saved, "report")

    def test_nothing_in_the_package_imports_the_launch_cost_files(self):
        for path in (ROOT / "adaptive_timing").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("enqueue_cost", text, path.name)
            self.assertNotIn("gpu_enqueue_predictions", text, path.name)


@unittest.skipUnless(importlib.util.find_spec("torch"), "torch is not installed here")
class EnqueueCostCardTests(unittest.TestCase):
    def setUp(self):
        import torch
        if not torch.cuda.is_available():
            self.skipTest("no CUDA device")
        sys.path.insert(0, str(EXAMPLE))
        self.addCleanup(sys.path.remove, str(EXAMPLE))

    def test_a_quick_run_saves_a_launch_time_for_every_chunk(self):
        import enqueue_cost
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "cost.json"
            self.assertEqual(enqueue_cost.main(["--quick", "--output", str(output)]), 0)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual([row["depth"] for row in report["rows"]], [1, 2, 4, 8, None])
        for row in report["rows"]:
            for item in row["passes"]:
                self.assertEqual(len(item["enqueue_ms"]), row["chunks_per_pass"])
                self.assertEqual(len(item["chunk_ms"]), row["chunks_per_pass"])


if __name__ == "__main__":
    unittest.main()
