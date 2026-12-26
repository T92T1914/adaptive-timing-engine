"""The results of the fresh depth study are written only from rounds that ended by the rule."""
import ast
import builtins
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rounds_tool = load_tool("gpu_fresh_depth_rounds")
fresh = rounds_tool.fresh
ADOPTED = fresh.depth_tables.ADOPTED
PREDICTIONS = json.loads(fresh.PREDICTIONS.read_text(encoding="utf-8"))
IDENTITY = {"quick": False, "revision": "1" * 40, "driver": "0.0",
            "predictions_digest": fresh.depth_tables.predictions_digest(PREDICTIONS)}


class FinishTests(unittest.TestCase):
    """A small study: every turn of a condition gives 15 starts and the target is 100."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.parts = Path(folder.name) / "parts"
        self.parts.mkdir()
        self.output = Path(folder.name) / "results" / "fresh.json"
        patch = mock.patch.object(fresh, "TARGET_STARTS", 100)
        patch.start()
        self.addCleanup(patch.stop)

    def run_of(self, seed):
        return {"seed": seed, "requests": 1000, "samples": [[100, 2000 + n, None, 0, 4, ADOPTED] for n in range(5)],
                "utilization_memory_clock_before": "7, 4000, 210", "utilization_memory_clock_after": "9, 4000, 210",
                "arrival_lateness_ms": {"mean": 0.2, "p95": 0.4, "max": 0.9},
                "worker": {**dict.fromkeys(fresh.WORKER_KEYS, 0), "submitted": 1000, "computed": 5, "replaced": 995,
                           "adopted": 5}}

    def save(self, count, day=24, **changed):
        """That many rounds, one a day from that day of December, in the runner's own order."""
        cases = [fresh.case_of(row) for row in PREDICTIONS["rows"]]
        starts, turns = {}, {}
        for number in range(count):
            order = fresh.round_order(cases, starts, turns, 100, number)
            for case in order:
                starts[case], turns[case] = starts.get(case, 0) + 15, turns.get(case, 0) + 1
            when = day + number
            when = f"2026-12-{when:02d}" if when <= 31 else f"2027-01-{when - 31:02d}"
            part = {"schema_version": 1, "round": number, "identity": {**IDENTITY, **changed},
                    "started_utc": f"{when}T12:00:00+00:00", "finished_utc": f"{when}T12:05:00+00:00",
                    "conditions": [{**dict(zip(fresh.KEYS, case)),
                                    "runs": [self.run_of(seed) for seed in PREDICTIONS["settings"]["seeds"]]}
                                   for case in order]}
            rounds_tool.write_packed(rounds_tool.part_path(self.parts, number), part)

    def finish(self):
        return rounds_tool.main(["--parts", str(self.parts), "--output", str(self.output)])

    def refused(self, words):
        with self.assertRaisesRegex(SystemExit, words):
            self.finish()
        self.assertFalse(self.output.parent.exists())

    def test_it_writes_the_results_and_the_samples_they_rest_on(self):
        self.save(12)
        self.assertEqual(self.finish(), 0)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        packed = self.output.with_name(report["samples_file"])
        self.assertEqual(hashlib.sha256(packed.read_bytes()).hexdigest(), report["samples_sha256"])
        conditions = json.loads(gzip.decompress(packed.read_bytes()))["conditions"]
        self.assertEqual([fresh.case_of(row) for row in report["rows"]],
                         [fresh.case_of(row) for row in PREDICTIONS["rows"]])
        for condition, row in zip(conditions, report["rows"], strict=True):
            self.assertEqual(json.loads(json.dumps(fresh.summarise(condition))), row)
        self.assertEqual({(row["starts"], row["rounds"]) for row in report["rows"]}, {(60, 4)})
        self.assertEqual((report["revision"], len(report["rounds"])), ("1" * 40, 12))
        self.assertEqual((report["started_utc"], report["finished_utc"]),
                         ("2026-12-24T12:00:00+00:00", "2027-01-04T12:05:00+00:00"))
        self.assertIn("by the rule in docs/gpu-fresh-depth.md", report["settings"]["stopping_rule"])
        # What it wrote is what the reading tool accepts.
        load_tool("gpu_fresh_depth_reading").check_ended(report, conditions)

    def disturb(self, number, position, changed, longest_us=None):
        """Change one saved run of a round, as a busy moment of the machine would."""
        path = rounds_tool.part_path(self.parts, number)
        part = json.loads(gzip.decompress(path.read_bytes()))
        run = part["conditions"][position]["runs"][1]
        run.update(changed)
        if longest_us is not None:
            run["samples"][2][1] = longest_us
        rounds_tool.write_packed(path, part)

    def test_each_round_says_what_disturbed_it(self):
        self.save(12)
        self.disturb(1, 7, {"arrival_lateness_ms": {"mean": 3.1, "p95": 9.8, "max": 54.25},
                            "utilization_memory_clock_after": "96, 5000, 2700"}, longest_us=140_500)
        self.disturb(1, 30, {"arrival_lateness_ms": {"mean": 0.9, "p95": 2.001, "max": 60.5}})
        self.disturb(2, 0, {"arrival_lateness_ms": {"mean": 0.9, "p95": 2.0, "max": 2.5}})
        self.finish()
        report = json.loads(self.output.read_text(encoding="utf-8"))
        noise = [part["noise"] for part in report["rounds"]]
        quiet = {"runs": 120, "starts": 600, "late_runs": 0, "highest_lateness_p95_ms": 0.4,
                 "highest_lateness_ms": 0.9, "longest_pass_ms": 2.004,
                 "card_between_runs": {"utilization_percent": [7, 9], "memory_mib": [4000, 4000]}}
        self.assertEqual(noise[0], quiet)
        self.assertEqual(noise[1], {**quiet, "late_runs": 2, "highest_lateness_p95_ms": 9.8,
                                    "highest_lateness_ms": 60.5, "longest_pass_ms": 140.5,
                                    "card_between_runs": {"utilization_percent": [7, 96],
                                                          "memory_mib": [4000, 5000]}})
        # Exactly 2 ms is not over 2 ms.
        self.assertEqual(noise[2], {**quiet, "highest_lateness_p95_ms": 2.0, "highest_lateness_ms": 2.5})
        self.assertEqual(noise[3:], [quiet] * 9)

    def test_the_noise_of_a_round_follows_from_the_samples_file(self):
        self.save(12)
        self.disturb(4, 11, {"arrival_lateness_ms": {"mean": 3.1, "p95": 9.8, "max": 54.25}}, longest_us=9_000)
        self.finish()
        report = json.loads(self.output.read_text(encoding="utf-8"))
        packed = self.output.with_name(report["samples_file"])
        conditions = json.loads(gzip.decompress(packed.read_bytes()))["conditions"]
        for number, part in enumerate(report["rounds"]):
            runs = [run for condition in conditions for run in condition["runs"] if run["round"] == number]
            self.assertEqual(fresh.noise_of(runs), part["noise"])

    def test_the_noise_table_has_one_line_for_each_round(self):
        self.save(12)
        self.disturb(1, 7, {"arrival_lateness_ms": {"mean": 3.1, "p95": 9.8, "max": 54.25}}, longest_us=140_500)
        self.finish()
        report = json.loads(self.output.read_text(encoding="utf-8"))
        packed = self.output.with_name(report["samples_file"])
        conditions = json.loads(gzip.decompress(packed.read_bytes()))["conditions"]
        # The runner can write the results too, and at the revision of the first rounds it doesn't save the noise.
        for part in report["rounds"]:
            del part["noise"]
        lines = load_tool("gpu_fresh_depth_reading").noise_table(report, conditions).split("\n")
        self.assertEqual(len(lines), 14)
        self.assertEqual(lines[0], "| Round | Started (UTC) | Conditions | Runs | Starts | Runs over 2 ms late "
                                   "at p95 | Highest p95 of lateness (ms) | Highest lateness (ms) | "
                                   "Longest pass (ms) |")
        self.assertEqual(lines[2], "| 0 | 2026-12-24 12:00 | 40 | 120 | 600 | 0 | 0.40 | 0.90 | 2.004 |")
        self.assertEqual(lines[3], "| 1 | 2026-12-25 12:00 | 40 | 120 | 600 | 1 | 9.80 | 54.25 | 140.500 |")

    def test_the_reading_prints_the_noise_before_every_other_table(self):
        self.save(12)
        self.finish()
        reading = load_tool("gpu_fresh_depth_reading")
        samples = self.output.with_name(self.output.stem + "-samples.json.gz")
        printed = io.StringIO()
        with mock.patch.object(reading.fresh, "RUNS", self.output), \
                mock.patch.object(reading.fresh, "SAMPLES", samples), \
                mock.patch.object(reading, "report_text", return_value="the other tables"), \
                contextlib.redirect_stdout(printed):
            reading.main()
        conditions = json.loads(gzip.decompress(samples.read_bytes()))["conditions"]
        table = reading.noise_table(json.loads(self.output.read_text(encoding="utf-8")), conditions)
        self.assertEqual(printed.getvalue(), f"{table}\n\nthe other tables\n")

    def test_every_file_the_results_name_exists(self):
        self.save(12)
        self.finish()
        named = set(re.findall(r"(?:tools|docs)/[\w/.-]+\.(?:py|md|json)", self.output.read_text(encoding="utf-8")))
        self.assertLessEqual({"tools/gpu_depth_run_tables.py", "docs/gpu-fresh-depth.md"}, named)
        for name in named:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_the_target_ends_the_runs_before_the_day(self):
        # Seven turns of 15 starts, the last of them on December 30.
        self.save(20, day=10)
        self.refused("20 rounds are saved, .* have not ended yet")
        self.save(21, day=10)
        self.finish()
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual({(row["starts"], row["rounds"]) for row in report["rows"]}, {(105, 7)})
        self.assertEqual((len(report["rounds"]), report["rounds_saved_after_the_end"]), (21, 0))

    def test_a_caller_that_did_not_apply_the_rule_claims_no_count(self):
        self.save(1)
        parts = [rounds_tool.read_part(path, IDENTITY) for path in rounds_tool.part_paths(self.parts)]
        cases = [fresh.case_of(condition) for condition in parts[0]["conditions"]]
        settings = {**rounds_tool.study_settings(PREDICTIONS, quick=False), "cases": cases}
        rounds_tool.write_report(self.output, IDENTITY, settings, parts)
        self.assertNotIn("rounds_saved_after_the_end", json.loads(self.output.read_text(encoding="utf-8")))

    def test_it_writes_nothing_while_the_runs_go_on(self):
        self.refused("no round is saved")
        self.save(11)
        self.refused("11 rounds are saved, .* have not ended yet")

    def test_a_round_saved_after_the_end_is_left_out_and_counted(self):
        self.save(12)
        self.finish()
        first = json.loads(self.output.read_text(encoding="utf-8"))
        self.save(14)
        self.finish()
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual((first.pop("rounds_saved_after_the_end"), report.pop("rounds_saved_after_the_end")), (0, 2))
        self.assertEqual(report, first)

    def test_it_refuses_rounds_that_do_not_belong_together(self):
        self.save(12)
        path = rounds_tool.part_path(self.parts, 7)
        whole = path.read_bytes()
        for key in IDENTITY:
            with self.subTest(key=key):
                part = json.loads(gzip.decompress(whole))
                part["identity"][key] = "another"
                rounds_tool.write_packed(path, part)
                self.refused(f"round-07.json.gz ran with a different {key}")

    def test_it_refuses_a_missing_round_and_one_in_the_wrong_place(self):
        self.save(12)
        path = rounds_tool.part_path(self.parts, 7)
        path.write_bytes(rounds_tool.part_path(self.parts, 8).read_bytes())
        self.refused("round-07.json.gz holds round 8")
        path.unlink()
        self.refused("a round is missing before round-11.json.gz")

    def test_it_refuses_rounds_of_other_predictions_and_test_rounds(self):
        for changed in ({"predictions_digest": "0" * 64}, {"quick": True}):
            self.save(1, **changed)
            self.refused("ran for other predictions")


class RoundsImportTests(unittest.TestCase):
    def test_it_needs_only_the_standard_library(self):
        tree = ast.parse((ROOT / "tools" / "gpu_fresh_depth_rounds.py").read_text(encoding="utf-8"))
        names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, set(sys.stdlib_module_names))

    def test_the_runner_has_every_name_it_uses(self):
        # The runner imports torch, so on a machine without it nothing else would notice a missing name.
        tree = ast.parse((ROOT / "examples" / "gpu_queue_study" / "fresh_depth_run.py").read_text(encoding="utf-8"))
        names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                 and node.module == "gpu_fresh_depth_rounds" for alias in node.names]
        self.assertIn("write_report", names)
        for name in names:
            self.assertTrue(hasattr(rounds_tool, name), name)
        # Nor would it notice a name the runner uses and no longer imports.
        used, known = set(), set(dir(builtins)) | {"__file__"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                (used if isinstance(node.ctx, ast.Load) else known).add(node.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                known |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                known.add(node.name)
            elif isinstance(node, ast.arg):
                known.add(node.arg)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "tables":
                self.assertTrue(hasattr(fresh, node.attr), node.attr)
        self.assertEqual(used - known, set())


if __name__ == "__main__":
    unittest.main()
