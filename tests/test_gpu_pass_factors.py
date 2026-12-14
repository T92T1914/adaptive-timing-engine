"""The factor passes, the predictions of the factor run and the harness around them."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gpu_queue_study"
sys.path.insert(0, str(EXAMPLE))
sys.path.insert(0, str(ROOT / "tools"))

import factors  # noqa: E402
import gpu_factor_predictions  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
