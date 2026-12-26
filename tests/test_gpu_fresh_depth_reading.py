"""When the fresh depth runs end, and the intervals their tails are read with."""
import importlib.util
import json
import math
from pathlib import Path
import random
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "gpu-fresh-depth.md"

spec = importlib.util.spec_from_file_location("gpu_fresh_depth_reading", ROOT / "tools" / "gpu_fresh_depth_reading.py")
reading = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reading)
tables = reading.fresh
ADOPTED = reading.runs_tool.ADOPTED
CASES = [(4, 8, depth, "poisson", 0.9) for depth in range(120)]


def study(per_turn, finished):
    """Rounds in the runner's own order, where a turn of a condition always gives the same starts."""
    starts, turns, rounds = {}, {}, []
    for when in finished:
        order = tables.round_order(CASES, starts, turns, tables.TARGET_STARTS, len(rounds))
        rounds.append((when, {case: per_turn(case) for case in order}))
        for case in order:
            starts[case] = starts.get(case, 0) + per_turn(case)
            turns[case] = turns.get(case, 0) + 1
    return rounds, starts, turns


def december(day):
    """Noon UTC of that day, counted on past the end of the month."""
    return f"2026-12-{day:02d}T12:00:00+00:00" if day <= 31 else f"2027-01-{day - 31:02d}T12:00:00+00:00"


class EndRuleTests(unittest.TestCase):
    def test_the_runs_go_on_before_the_day_whatever_is_saved(self):
        rounds, _, _ = study(lambda case: 1500, ["2027-01-03T23:59:59+00:00"] * 15)
        self.assertIsNone(tables.end_of_runs(CASES, rounds))

    def test_they_end_with_the_first_cycle_that_is_complete_on_the_day_or_later(self):
        for first_day, last in ((24, 12), (23, 15), (22, 15), (25, 12)):
            with self.subTest(first_day):
                rounds, _, _ = study(lambda case: 1500, [december(first_day + n) for n in range(18)])
                self.assertEqual(tables.end_of_runs(CASES, rounds), last)
        rounds, _, turns = study(lambda case: 1500, [december(24 + n) for n in range(12)])
        self.assertEqual(set(turns.values()), {4})

    def test_the_day_begins_at_midnight_utc(self):
        early = [december(20)] * 11
        for last, end in (("2027-01-03T23:59:59+00:00", None), ("2027-01-04T00:00:00+00:00", 12),
                          ("2027-01-03T18:00:00-06:00", 12)):
            rounds, _, _ = study(lambda case: 1500, early + [last])
            self.assertEqual(tables.end_of_runs(CASES, rounds), end, last)

    def test_after_the_day_they_go_on_until_nine_rounds_are_saved(self):
        rounds, _, _ = study(lambda case: 1500, [december(40)] * 12)
        self.assertIsNone(tables.end_of_runs(CASES, rounds[:8]))
        self.assertEqual(tables.end_of_runs(CASES, rounds), 9)

    def test_they_end_early_once_no_condition_is_short(self):
        rounds, starts, _ = study(lambda case: 2500, [december(24)] * 12)
        self.assertEqual(set(starts.values()), {10_000})
        self.assertIsNone(tables.end_of_runs(CASES, rounds[:11]))
        self.assertEqual(tables.end_of_runs(CASES, rounds), 12)

    def test_a_cycle_can_end_inside_a_round_once_conditions_drop_out(self):
        # After four turns 71 conditions hold the target, and the 49 left do not fill whole rounds.
        def per_turn(case):
            return 2600 if case[2] < 71 else 1500
        rounds, starts, turns = study(per_turn, [december(24)] * 12 + [december(35)] * 2)
        self.assertIsNone(tables.end_of_runs(CASES, rounds[:13]))
        self.assertEqual(tables.end_of_runs(CASES, rounds), 14)
        short = [turns[case] for case in CASES if starts[case] < tables.TARGET_STARTS]
        self.assertEqual((len(short), min(short), max(short)), (49, 5, 6))

    def report(self, rounds):
        """A saved study with these rounds, each run holding its starts and nothing else."""
        conditions = [{**dict(zip(tables.KEYS, case)), "runs": []} for case in CASES]
        by_case = {tables.case_of(condition): condition for condition in conditions}
        for number, (_, added) in enumerate(rounds):
            for case, count in added.items():
                by_case[case]["runs"] += [{"round": number, "seed": 11, "samples": [[]] * (count - 10)},
                                          {"round": number, "seed": 58, "samples": [[]] * 10}]
        return {"rounds": [{"finished_utc": when} for when, _ in rounds]}, conditions

    def test_the_rounds_of_a_saved_study_are_read_back(self):
        rounds, _, _ = study(lambda case: 1500, [december(24 + n) for n in range(4)])
        self.assertEqual(tables.rounds_of(*self.report(rounds)), rounds)

    def test_the_reading_refuses_runs_that_stopped_anywhere_else(self):
        rounds, _, _ = study(lambda case: 1500, [december(24 + n) for n in range(13)])
        reading.check_ended(*self.report(rounds[:12]))
        for count, words in ((11, "11 rounds are saved, .* have not ended yet"),
                             (13, "13 rounds are in the results, .* ended after round 12")):
            with self.assertRaisesRegex(SystemExit, words):
                reading.check_ended(*self.report(rounds[:count]))

    def test_no_table_is_printed_from_runs_that_go_on(self):
        rounds, _, _ = study(lambda case: 1500, [december(24 + n) for n in range(3)])
        report, conditions = self.report(rounds)
        path = mock.Mock(**{"exists.return_value": True, "read_text.return_value": json.dumps(report)})
        with mock.patch.object(reading.fresh, "RUNS", path), \
                mock.patch.object(reading.runs_tool, "load_samples", return_value={"conditions": conditions}), \
                mock.patch.object(reading, "report_text") as text:
            with self.assertRaisesRegex(SystemExit, "not ended yet"):
                reading.main()
            text.assert_not_called()


class DrawnIntervalTests(unittest.TestCase):
    def plain(self, groups, per_mille, name):
        """The same draws the long way, with every drawn value sorted again."""
        rng, drawn = random.Random(name), []
        while len(drawn) < reading.DRAWS:
            values = sorted(value for index in rng.choices(range(len(groups)), k=len(groups)) for value in groups[index])
            if values:
                drawn.append(reading.runs_tool.percentile(values, per_mille))
        drawn.sort()
        return drawn[49], drawn[1949]

    def test_it_is_the_middle_95_percent_of_the_percentile_over_the_draws(self):
        rng = random.Random(3)
        groups = [[round(rng.expovariate(1 / (900 + 80 * run))) for _ in range(40 + 9 * run)] for run in range(9)]
        for per_mille in (500, 900, 990, 999):
            low, high = self.plain(groups, per_mille, "case")
            found = reading.drawn_interval(groups, per_mille, "case")
            self.assertEqual(found[0], low, per_mille)
            self.assertIn(found[1], (high, None), per_mille)
        # 684 values are enough for an upper end of p99 and not of p99.9.
        self.assertEqual(reading.drawn_interval(groups, 990, "case"), self.plain(groups, 990, "case"))
        self.assertIsNone(reading.drawn_interval(groups, 999, "case")[1])

    def test_it_draws_whole_runs_and_not_single_values(self):
        # The run at 1 ms is all that 1 draw in 27 holds. Single values would always include the 3 ms run.
        groups = [[value] * 2000 for value in (1000, 2000, 3000)]
        self.assertEqual(reading.drawn_interval(groups, 990, "whole"), (1000, 3000))
        single = [[value] for group in groups for value in group]
        self.assertEqual(reading.drawn_interval(single, 990, "single"), (3000, 3000))

    def test_the_upper_end_needs_enough_values(self):
        for per_mille, least in ((999, 3688), (990, 368)):
            for count, bounded in ((least - 1, False), (least, True)):
                groups = [list(range(count // 2)), list(range(count - count // 2))]
                self.assertEqual(reading.drawn_interval(groups, per_mille, "ends")[1] is not None, bounded, count)

    def test_it_needs_two_runs_that_hold_a_value(self):
        self.assertIsNone(reading.drawn_interval([[1, 2, 3], [], []], 990, "one"))
        self.assertIsNone(reading.drawn_interval([[], []], 990, "none"))
        self.assertEqual(reading.drawn_interval([[5], [], [7]], 990, "two"), (5, None))

    def test_the_same_condition_gives_the_same_interval_again(self):
        rng = random.Random(5)
        groups = [[rng.randrange(5000) for _ in range(200)] for _ in range(4)]
        self.assertEqual(reading.drawn_interval(groups, 990, "a"), reading.drawn_interval(groups, 990, "a"))


class TailTableTests(unittest.TestCase):
    def condition(self):
        def run(number, seed, base, flags):
            return {"round": number, "seed": seed, "samples": [[base + n, 1000, None, 0, 4, flags] for n in range(200)]}
        return {**dict(zip(tables.KEYS, (8, 4, None, "poisson", 0.9))),
                "runs": [run(0, 58, 3000, 0), run(0, 11, 1000, ADOPTED), run(1, 58, 4000, 0), run(1, 11, 2000, 0)]}

    def test_each_tail_has_the_value_of_every_seed_over_its_rounds(self):
        found = reading.tails(self.condition(), reading.start_delays)
        self.assertEqual((found["count"], found["p50"]), (800, 2199))
        self.assertEqual(found["p99"]["value"], 4191)
        self.assertEqual(found["p99"]["seeds"], [2195, 4195])
        low, high = found["p99"]["interval"]
        self.assertLessEqual(low, 4191)
        self.assertGreaterEqual(high, 4191)
        self.assertIsNone(found["p99.9"]["interval"][1])

    def test_an_adopted_age_rests_on_adopted_results_only(self):
        found = reading.tails(self.condition(), reading.adopted_ages)
        self.assertEqual((found["count"], found["p50"], found["p99"]["value"]), (200, 2099, 2197))
        self.assertEqual(found["p99"]["seeds"], [2197, None])
        self.assertIsNone(found["p99"]["interval"])

    def test_the_table_says_which_ends_are_missing(self):
        text = reading.tail_table([self.condition()], reading.start_delays, "Starts")
        self.assertIn("| Starts | p50 (ms) | p99 (ms) | p99 by seed 11 / 58 | p99.9 (ms) | p99.9 by seed 11 / 58 |", text)
        self.assertRegex(text, r"\| 8 \| all \| poisson \| 0\.9 \| 800 \| 2\.199 \| 4\.191 \(\d\.\d{3} to \d\.\d{3}\) "
                               r"\| 2\.195 / 4\.195 \| 4\.199 \(from \d\.\d{3}, no upper end\) \| 2\.199 / 4\.199 \|")
        text = reading.tail_table([self.condition()], reading.adopted_ages, "Adopted")
        self.assertIn("| 200 | 2.099 | 2.197 (one run, no interval) | 2.197 / none |", text)
        empty = {**self.condition(), "runs": self.condition()["runs"][:1]}
        self.assertIn("| 0 | none | none | none | none | none |",
                      reading.tail_table([empty], reading.adopted_ages, "Adopted"))


class EndRulePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = PAGE.read_text(encoding="utf-8")

    def says(self, text):
        self.assertIn(text, self.text)

    def places(self, count, share):
        """Where the 95 percent interval of a percentile starts and ends, counted down from the largest.

        The number of independent values above the percentile is binomial, and each end leaves at
        most 2.5 percent outside.
        """
        low = high = None
        below = 0.0
        for above in range(count + 1):
            below += math.comb(count, above) * share ** above * (1 - share) ** (count - above)
            if below <= 0.025:
                high = above + 1
            if low is None and 1 - below <= 0.025:
                return above + 1, high

    def test_the_page_states_the_rule_the_tool_applies(self):
        self.assertEqual((tables.END_DAY.isoformat(), tables.LEAST_ROUNDS), ("2027-01-04T00:00:00+00:00", 9))
        self.says("at or after 00:00 UTC on January 4, 2027, with at least nine rounds saved")
        self.says(f"Every condition holds {tables.TARGET_STARTS:,} starts.")
        self.says(f"A round holds at most {tables.ROUND_CONDITIONS} conditions")
        self.says(f"the middle 95 percent of {reading.DRAWS:,} draws")

    def test_the_page_states_the_starts_of_the_first_cycle(self):
        starts = (84_551, 88_512, 89_008)
        self.says("{:,}, {:,} and {:,} starts, ".format(*starts) + f"{sum(starts):,} in all")
        self.says(f"A condition would hold {sum(starts) * 3 / 120:,.0f} starts on average after nine rounds")

    def test_the_page_states_the_places_of_an_interval_of_independent_samples(self):
        after_nine, at_target = self.places(6552, 0.001), self.places(tables.TARGET_STARTS, 0.001)
        self.assertEqual((after_nine, at_target), ((13, 2), (18, 4)))
        self.says("from the 13th largest value to the 2nd largest")
        self.says("it would run from the 18th to the 4th")
        for count, (low, high) in ((6552, after_nine), (tables.TARGET_STARTS, at_target)):
            shares = [100 * (count - place + 1) / count for place in (low, high)]
            self.says("with {:.2f} to {:.2f} percent".format(*shares))

    def test_the_page_states_how_many_values_an_upper_end_needs(self):
        for share, words in ((0.001, "A p99.9 from fewer than {:,} values has no upper end"),
                             (0.01, "nor has a p99 from fewer than {:,}")):
            least = next(count for count in range(1, 10_000) if (1 - share) ** count <= 0.025)
            self.assertEqual([self.places(count, share)[1] for count in (least - 1, least)], [None, 1])
            self.says(words.format(least))
        self.says("that needs at least 3,688 independent samples")

    def pooled_condition(self, *runs):
        """One condition from runs given as round, seed, pass lengths and flags."""
        return {**dict(zip(tables.KEYS, (8, 4, None, "poisson", 0.9))), "runs": [
            {"round": number, "seed": seed, "requests": 100, "worker": dict.fromkeys(tables.WORKER_KEYS, 0),
             "arrival_lateness_ms": {"mean": 0.1, "p95": 0.2, "max": 0.3},
             "utilization_memory_clock_before": "7, 4000, 210", "utilization_memory_clock_after": "60, 4100, 2700",
             "samples": [[0, length, None, 0, 4, flags] for length in passes]} for number, seed, passes, flags in runs]}

    def test_the_page_states_how_the_tool_averages_a_metric(self):
        # Nine adopted passes of 1 ms in the first run, one of 5 ms in the second and none in the third.
        condition = self.pooled_condition((0, 11, [1000] * 9, ADOPTED), (1, 11, [5000], ADOPTED), (2, 11, [9000], 0))
        self.assertEqual(tables.summarise(condition)["measured"]["mean_adopted_age_ms"],
                         {"mean": 3.0, "low": 1.0, "high": 5.0, "runs": 2})
        self.says("and every run has the same weight. A run without a value is left out")

    def test_the_page_states_how_the_tool_estimates_the_full_pass(self):
        stopped = reading.runs_tool.STOPPED
        condition = self.pooled_condition((0, 11, [2000] * 2, 0), (1, 11, [1000], 0), (1, 58, [1000, 4000], stopped))
        pooled, _ = reading.pass_lengths([condition], [condition])
        # One of five passes completed at 1 ms, ahead of the one stopped there. Two of the other three
        # completed at 2 ms and take two thirds of the rest, and what is left is put at 4 ms.
        self.assertAlmostEqual(pooled["mean_ms"], 0.2 * 1 + 0.8 * (2 / 3 * 2 + 1 / 3 * 4))
        self.says("the passes of all rounds together, so a condition with more passes weighs more")
        self.says("At equal lengths a completed pass counts before a stopped one.")
        self.says("is put at the length of that stopped pass. That step can only lower the mean")

    def test_the_page_states_how_the_tool_reads_a_percentile(self):
        # The mean of the two medians would be 3 ms.
        condition = self.pooled_condition((0, 11, [1000] * 9, ADOPTED), (0, 58, [5000], ADOPTED))
        found = reading.tails(condition, reading.adopted_ages)
        self.assertEqual((found["p50"], found["p99"]["value"], found["p99"]["seeds"]), (1000, 5000, [1000, 5000]))
        self.says("from the values of all its runs together, so a run with more values weighs more")
        self.says("The value of a seed is read in the same way from the runs of that seed.")
        self.assertEqual([reading.runs_tool.percentile(range(1, count + 1), 990) for count in (100, 101)], [99, 100])
        self.says("the smallest value with at least 99 percent of the values at or below it")

    def test_the_page_states_how_the_tool_draws_runs(self):
        # Only a draw of one run alone reads 1 ms here, whichever seed that run has.
        groups = [[value] * 2000 for value in (1000, 2000, 3000)]
        self.assertEqual(reading.drawn_interval(groups, 990, "seed"), (1000, 3000))
        self.says("without regard to the seed, so it can hold several runs of one seed and none of another")
        self.assertEqual(reading.drawn_interval([[5], [], [], [7]], 990, "again"), (5, None))
        self.says("a draw that holds no value at all is made again")
        ends = [reading.runs_tool.percentile(range(1, reading.DRAWS + 1), side)
                for side in (reading.SIDE_PER_MILLE, 1000 - reading.SIDE_PER_MILLE)]
        self.says("from the {}th to the {:,}th of the {:,} drawn percentiles".format(*ends, reading.DRAWS))
        self.assertIsNone(reading.drawn_interval([[1, 2, 3], []], 990, "one"))
        self.says("There is no interval when fewer than two runs hold a value.")
        predictions = json.loads(tables.PREDICTIONS.read_text(encoding="utf-8"))
        turns = tables.LEAST_ROUNDS * tables.ROUND_CONDITIONS / len(predictions["rows"])
        self.assertEqual(turns * len(predictions["settings"]["seeds"]), 9)
        self.says("a condition can have as few as nine runs")


if __name__ == "__main__":
    unittest.main()
