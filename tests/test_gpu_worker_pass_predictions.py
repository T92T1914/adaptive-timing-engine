"""The second prediction of the fresh depth runs, and the rules that will read those runs."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / "docs" / "evidence" / "gpu-worker-pass-predictions.json"
PAGE = ROOT / "docs" / "gpu-fresh-depth.md"


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


model = load_tool("gpu_worker_pass_predictions")
reading = load_tool("gpu_fresh_depth_reading")
STOPPED = model.runs_tool.STOPPED


def in_rounds(conditions, number):
    """Saved conditions with a round for each, as the fresh study keeps them."""
    return [{**condition, "runs": [{**run, "round": number(index)} for run in condition["runs"]]}
            for index, condition in enumerate(conditions)]


def sample(length_us, stopped=False):
    return [50, length_us, None, 0, 4, STOPPED if stopped else 0]


class PassLengthTests(unittest.TestCase):
    def test_with_no_stopped_pass_it_is_the_plain_distribution(self):
        lengths = model.PassLengths([sample(us) for us in (4000, 1000, 3000, 2000)])
        self.assertAlmostEqual(lengths.mean(), 2.5)
        self.assertEqual([lengths.at(share) for share in (0.0, 0.2, 0.5, 0.6, 1.0)], [1.0, 1.0, 2.0, 3.0, 4.0])

    def test_a_stopped_pass_moves_its_weight_to_the_longer_ones(self):
        # The pass cut short at 2 ms leaves two at risk, so 3 and 4 ms carry three eighths each.
        lengths = model.PassLengths([sample(1000), sample(2000, True), sample(3000), sample(4000)])
        self.assertEqual(lengths.lengths, [1.0, 3.0, 4.0])
        for found, expected in zip(lengths.shares, (0.25, 0.625, 1.0), strict=True):
            self.assertAlmostEqual(found, expected)
        self.assertAlmostEqual(lengths.mean(), 0.25 + 3 * 0.375 + 4 * 0.375)
        self.assertEqual((lengths.completed, lengths.stopped), (3, 1))

    def test_a_completed_pass_counts_before_a_stopped_one_of_the_same_length(self):
        lengths = model.PassLengths([sample(2000, True), sample(2000), sample(3000)])
        self.assertAlmostEqual(lengths.shares[0], 1 / 3)

    def test_what_lies_beyond_the_last_completed_pass_goes_to_the_longest_one(self):
        lengths = model.PassLengths([sample(1000), sample(5000, True)])
        self.assertEqual((lengths.lengths, lengths.shares), ([1.0, 5.0], [0.5, 1.0]))

    def test_it_refuses_when_no_pass_completed(self):
        with self.assertRaises(ValueError):
            model.PassLengths([sample(1000, True)])

    def test_stretching_keeps_the_launch_times_and_the_waits(self):
        saved = {"chunk_ms": [1.0, 3.0], "enqueue_ms": [0.1, 0.2], "waits": 1}
        self.assertEqual(model.stretched(saved, 8.0), {**saved, "chunk_ms": [2.0, 6.0]})


class SavedWorkerPassPredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads(SAVED.read_text(encoding="utf-8"))
        cls.data = model.inputs()

    def test_it_answers_the_same_conditions_as_the_launch_cost_prediction(self):
        launch = self.data["launch"]
        keys = model.runs_tool.KEYS
        self.assertEqual([[row[key] for key in keys] for row in self.saved["rows"]],
                         [[row[key] for key in keys] for row in launch["rows"]])
        self.assertEqual(self.saved["settings"], launch["settings"])
        self.assertEqual(self.saved["enqueue_cost_revision"], self.data["cost"]["revision"])
        self.assertEqual(self.saved["pass_length_revision"], self.data["november"]["revision"])

    def test_with_no_length_it_is_the_launch_cost_prediction(self):
        # The one change is the pass length, so without it both tools have to agree.
        launch = self.data["launch"]
        units = model.launch_model.time_units(self.data["cost"])
        source = {(row["chunk_blocks"], row["depth"]): row for row in self.data["cost"]["rows"]}
        for row in launch["rows"][::17]:
            again = model.predict_condition(source[(row["chunk_blocks"], row["depth"])],
                                            units[row["chunk_blocks"]], row["arrival"], row["load"], None,
                                            launch["settings"]["seeds"])
            for name, value in row["predicted"].items():
                if value is None:
                    self.assertIsNone(again["predicted"][name])
                else:
                    self.assertAlmostEqual(again["predicted"][name]["mean"], value["mean"], places=6, msg=name)

    def test_the_lengths_are_the_only_change(self):
        # Stretched to the length each pass already has, the second prediction is the first one.
        class Same:
            def at(self, share):
                return None

        row = next(row for row in self.data["cost"]["rows"] if (row["chunk_blocks"], row["depth"]) == (8, 2))
        unit = model.launch_model.time_units(self.data["cost"])[8]
        with mock.patch.object(model, "stretched", lambda saved, length: saved):
            again = model.predict_condition(row, unit, "poisson", 0.9, Same(), (11,))
        self.assertEqual(again, model.predict_condition(row, unit, "poisson", 0.9, None, (11,)))

    def assert_close(self, found, saved, where):
        if isinstance(saved, dict):
            self.assertEqual(set(found), set(saved), where)
            for key in saved:
                self.assert_close(found[key], saved[key], f"{where}.{key}")
        elif isinstance(saved, float):
            self.assertAlmostEqual(found, saved, places=6, msg=where)
        else:
            self.assertEqual(found, saved, where)

    def test_the_script_reproduces_the_saved_length_and_one_chunk_size(self):
        again = model.predict(self.data, sizes=(8,))
        self.assert_close(again["pass_length"], self.saved["pass_length"], "pass_length")
        self.assertEqual(again["november_misses_in_hindsight"],
                         {"8": self.saved["november_misses_in_hindsight"]["8"]})
        rows = [row for row in self.saved["rows"] if row["chunk_blocks"] == 8]
        self.assertEqual(len(rows), 30)
        for found, saved in zip(again["rows"], rows, strict=True):
            self.assert_close(found, saved, f"{saved['depth']}/{saved['arrival']}/{saved['load']}")

    def test_the_prediction_never_reads_the_fresh_runs(self):
        text = (ROOT / "tools" / "gpu_worker_pass_predictions.py").read_text(encoding="utf-8")
        self.assertNotIn("gpu-fresh-depth-runs", text)
        self.assertNotIn("gpu_fresh_depth", text)


class ReadingRuleTests(unittest.TestCase):
    def rows(self, launch, second, measured):
        """One condition where every metric has the same three values."""
        key = dict(zip(reading.KEYS, (8, 4, None, "poisson", 0.9)))
        def side(value):
            return {name: None if value is None else {"mean": value} for name in reading.METRICS}
        report = {"rows": [{**key, "measured": side(measured), "start_delay": {}, "starts": 1}]}
        return reading.marked_rows(report, {"rows": [{**key, "predicted": side(launch)}]},
                                   {"rows": [{**key, "predicted": side(second)}]})

    def test_a_cell_gets_the_mark_the_rules_give_it(self):
        cases = {"both hold": ((1.0, 1.1, 1.0), ""), "only the launch cost holds": ((1.0, 2.0, 1.0), ""),
                 "only the worker pass holds": ((1.0, 2.0, 2.0), "W"), "neither holds": ((1.0, 2.0, 4.0), "?"),
                 "on the edge": ((1.0, 2.0, 1.25), ""), "none measured": ((1.0, 2.0, None), "?"),
                 "only the worker pass predicts none": ((1.0, None, None), "W")}
        for title, (values, mark) in cases.items():
            with self.subTest(title):
                self.assertEqual({cell["mark"] for cell in self.rows(*values)[0]["metrics"].values()}, {mark})

    def test_the_counts_keep_the_cells_that_only_the_second_prediction_misses(self):
        counts = reading.mark_counts(self.rows(1.0, 2.0, 1.0) + self.rows(1.0, 2.0, 2.0) + self.rows(1.0, 2.0, 4.0))
        for name in reading.METRICS:
            self.assertEqual(counts[name], {"launch_miss": 2, "W": 1, "?": 1, "worker_miss": 2,
                                            "only_worker_miss": 1})

    def test_the_earlier_marks_are_the_ones_the_depth_page_counts(self):
        marks = reading.earlier_marks()
        self.assertEqual([list(marks.values()).count(mark) for mark in reading.EARLIER], [364, 126, 470])
        counts = reading.earlier_counts(self.rows(1.0, 2.0, 2.0), marks)
        self.assertEqual(sum(sum(outcome.values()) for outcome in counts.values()), len(reading.METRICS))
        # Every chunk was queued in this condition, so its three stop metrics carried the mark A.
        self.assertEqual(counts["A"], {"": 0, "W": 3, "?": 0})

    def test_the_length_of_the_pass_is_read_against_both_references(self):
        saved = json.loads(SAVED.read_text(encoding="utf-8"))["pass_length"]
        november, back_to_back = saved["mean_ms"], saved["back_to_back"]["host_mean_ms"]
        for mean, verdict in ((november, "as long as on November 28"), (back_to_back, "as short as back to back"),
                              (3.6, "undecided"), (9.0, "undecided"), (3.8, "as long as on November 28"),
                              (3.4, "as short as back to back")):
            self.assertEqual(reading.length_verdict(mean, november, back_to_back), verdict, mean)

    def test_the_november_samples_read_as_one_round_give_the_saved_length(self):
        saved = json.loads(SAVED.read_text(encoding="utf-8"))["pass_length"]
        november = model.runs_tool.load_samples()["conditions"]
        whole, rounds = reading.pass_lengths(in_rounds(november, lambda number: 0), november)
        self.assertEqual({**whole, "november_mean_ms": whole["mean_ms"]}, rounds[0])
        self.assertAlmostEqual(whole["mean_ms"], saved["mean_ms"], places=9)

    def test_a_round_is_set_beside_the_november_samples_of_its_own_conditions(self):
        november = model.runs_tool.load_samples()["conditions"][::30]
        _, rounds = reading.pass_lengths(in_rounds(november, lambda number: number), november)
        self.assertEqual(len(rounds), 4)
        self.assertEqual(len({item["mean_ms"] for item in rounds.values()}), 4)
        for item in rounds.values():
            self.assertAlmostEqual(item["mean_ms"], item["november_mean_ms"], places=12)

    def test_w_is_a_reason_only_when_it_gains_cells_and_the_longer_pass_came_back(self):
        gained, lost = self.rows(1.0, 2.0, 2.0), self.rows(1.0, 2.0, 1.0)
        back = reading.CAME_BACK
        for rows, length, words in ((gained, back, " W is read as a reason."),
                                    (gained, "undecided", " W is not read as a reason."),
                                    (gained, "as short as back to back", " W is not read as a reason."),
                                    (lost, back, " W is not read as a reason."),
                                    (gained + lost, back, " W is not read as a reason.")):
            text = reading.w_verdict(reading.mark_counts(rows), length)
            self.assertTrue(text.endswith(words), text)

    def test_the_whole_report_prints_from_a_saved_study(self):
        # The November samples of two conditions stand in for a study of three rounds.
        saved = json.loads(SAVED.read_text(encoding="utf-8"))
        launch = json.loads(reading.fresh.PREDICTIONS.read_text(encoding="utf-8"))
        november = model.runs_tool.load_samples()
        cases = [(8, 4, None, "poisson", 0.9), (1, 32, 2, "bursty", 1.5)]
        chosen = [condition for case in cases for condition in november["conditions"]
                  if reading.fresh.case_of(condition) == case]
        extra = {"utilization_memory_clock_before": "7, 4000, 210", "utilization_memory_clock_after": "60, 4100, 2700",
                 "arrival_lateness_ms": {"mean": 0.2, "p95": 0.4, "max": 0.9},
                 "worker": dict.fromkeys(reading.fresh.WORKER_KEYS, 0)}
        parts = [{"conditions": [{**condition, "runs": [{**run, **extra} for run in condition["runs"]]}
                                 for condition in chosen]} for _ in range(3)]
        conditions = reading.fresh.conditions_from(cases, parts)
        report = {"rows": [reading.fresh.summarise(condition) for condition in conditions],
                  "rounds": [{"started_utc": f"2026-12-2{number}T01:02:03+00:00"} for number in range(3)]}
        def only(predictions):
            return {**predictions, "rows": [row for case in cases for row in predictions["rows"]
                                            if reading.fresh.case_of(row) == case]}
        text = reading.report_text(report, {"conditions": conditions}, only(launch), only(saved), november)
        self.assertIn("| All | ", text)
        self.assertIn("| 2 | 2026-12-22 01:02 | ", text)
        self.assertIn("| 8 | all | poisson | 0.9 | ", text)
        self.assertIn("A pass back to back takes 3.024 ms on the host. The length of the full pass inside the "
                      "worker is ", text)
        self.assertRegex(text, r"\d+ cells are W and \d+ are missed by the worker pass prediction alone")

    def test_it_says_when_the_runs_are_not_saved_yet(self):
        with mock.patch.object(reading.fresh, "RUNS", ROOT / "docs" / "evidence" / "no-such-runs.json"):
            with self.assertRaisesRegex(SystemExit, "no-such-runs.json is not saved yet"):
                reading.main()

    def test_nothing_in_the_package_imports_the_tools(self):
        for path in (ROOT / "adaptive_timing").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("gpu_worker_pass_predictions", text, path.name)
            self.assertNotIn("gpu_fresh_depth_reading", text, path.name)


class ProtocolPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = PAGE.read_text(encoding="utf-8")
        cls.saved = json.loads(SAVED.read_text(encoding="utf-8"))

    def says(self, text):
        self.assertIn(text, self.text)

    def test_the_page_states_the_saved_lengths(self):
        length = self.saved["pass_length"]
        back_to_back = length["back_to_back"]
        self.says(f"{back_to_back['card_mean_ms']:.3f} ms on the card on average and "
                  f"{back_to_back['host_mean_ms']:.3f} ms on the host")
        self.says(f"November 28 runs, {length['mean_ms']:.3f} ms on average")
        depths = length["mean_by_depth_ms"]
        others = [value for depth, value in depths.items() if depth != "1"]
        self.says(f"The mean is {depths['1']:.3f} ms at depth 1 and between {min(others):.3f} and "
                  f"{max(others):.3f} ms at the other depths")
        self.says(f"Of the {length['completed'] + length['stopped']:,} passes in the November runs, "
                  f"{length['stopped']:,} were stopped")
        self.says(f"The median full pass becomes {length['p50_ms']:.3f} ms, with 5 percent of passes at or below "
                  f"{length['p5_ms']:.3f} ms and 95 percent at or below {length['p95_ms']:.3f} ms")
        low, high = 0.75 * length["mean_ms"], 1.25 * back_to_back["host_mean_ms"]
        self.says(f"overlap from {low:.3f} to {high:.3f} ms")

    def test_the_page_states_the_passes_of_the_day_before(self):
        timing = json.loads((ROOT / "docs" / "evidence" / "gpu-pass-timing.json").read_text(encoding="utf-8"))
        runs = json.loads((ROOT / "docs" / "evidence" / "gpu-depth-runs.json").read_text(encoding="utf-8"))
        self.assertEqual(timing["driver"], runs["driver"])
        for arrival, words in (("poisson", "no depth limit and no stop, and its median pass was {:.3f} to {:.3f} ms"),
                               ("bursty", "Bursty arrivals gave {:.3f} to {:.3f} ms")):
            medians = [row["completed_pass"]["p50_ms"] for row in timing["rows"]
                       if (row["mode"], row["arrival"]) == ("plain", arrival)]
            self.says(words.format(min(medians), max(medians)))

    def test_the_page_states_the_hindsight_counts(self):
        counts = self.saved["november_misses_in_hindsight"].values()
        launch, second = (sum(count[name] for count in counts) for name in ("launch_cost", "worker_pass"))
        self.says(f"the launch cost model misses {launch} of 960 cells and the worker pass model {second}.")

    def test_the_page_states_both_load_units(self):
        earlier = json.loads((ROOT / "docs" / "evidence" / "gpu-depth-predictions.json").read_text(encoding="utf-8"))
        new, old = (sorted(report["settings"]["time_unit_ms"].values()) for report in (self.saved, earlier))
        self.says(f"the load unit is {new[0]:.2f} to {new[-1]:.2f} ms where it was {old[0]:.2f} to {old[-1]:.2f} ms")


if __name__ == "__main__":
    unittest.main()
