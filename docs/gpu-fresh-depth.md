# Queue depth with a measured launch cost

The [queue depth runs](gpu-queue-depth.md) of November 28, 2026 missed 596 of 960 predicted cells by more than 25 percent. The model behind those predictions treated a launch as taking no time, and passes inside the worker ran longer than it assumed. A new set of runs, with new arrival seeds, tests two later predictions against the real worker. This page fixes when those runs end and how they will be read. It holds no result.

## State of the runs

The runs come in rounds, and each round is saved when it ends. Three rounds ran between 13:09 UTC on December 24 and 04:09 UTC on December 25, 2026, before the second prediction and the rules on this page were written. Together they cover each of the 120 conditions once. Until then only their start counts, arrival lateness, card readings, failures and longest pass had been looked at. The start count of a condition is its computed share times the requests, so that one metric had been seen as a count. None had been set beside a prediction. The rounds hold 84,551, 88,512 and 89,008 starts, 262,071 in all, and a condition has between 712 and 3,000 of them. More rounds follow until the rule below ends the runs, and a condition that holds 10,000 starts does not run again.

## When the runs end

The runs end at the first of two points.

1. Every condition holds 10,000 starts.
2. A round that completes a cycle finishes at or after 00:00 UTC on January 4, 2027, with at least nine rounds saved. A cycle is complete when every condition still short of 10,000 starts has had one more turn.

A round holds at most 40 conditions, so the first cycles take three rounds each and give every condition the same number of turns. At the counts of the first cycle, 49 conditions would still be short after 12 rounds. From then on a cycle can take fewer than three rounds, and one round can hold turns of two cycles, so some conditions can end one turn ahead of others.

The rule was written on December 25, 2026, after the first three rounds and before any round had been set beside a prediction. Until then the runs were to go on until every condition held 10,000 starts. At the counts of the first cycle that would take about 24 rounds, and each one waits for a time when little else runs on the machine.

For a condition with the average count, rounds after the ninth narrow the interval of a p99.9 only a little. They repeat the arrival schedules of the earlier ones, so they add starts and no new arrival pattern. For independent samples the binomial distribution gives the 95 percent interval of a percentile as two places in the sorted sample ([Ialongo, 2018](https://doi.org/10.11613/bm.2019.010101)). A condition would hold 6,552 starts on average after nine rounds, and the interval of its p99.9 would run from the 13th largest value to the 2nd largest, with 99.82 to 99.98 percent of the sample at or below them. At 10,000 starts it would run from the 18th to the 4th, with 99.83 to 99.97 percent. The starts of one run are not independent, so the true intervals are likely wider at both counts.

With the early end some of these intervals have no upper end, because that needs at least 3,688 independent samples. At the counts of the first cycle 40 of the 120 conditions would hold fewer starts after nine rounds, and 3 after 12. An adopted age has fewer values than its condition has starts, so at least as many conditions lose the upper end there.

When the second point ends the runs, [`tools/gpu_fresh_depth_rounds.py`](../tools/gpu_fresh_depth_rounds.py) writes the results from the saved rounds. It writes nothing before that point, and it leaves out and counts any round saved after it.

## Two predictions

| Prediction | Length of a pass | File |
|---|---|---|
| Launch cost | passes timed back to back outside the worker, each with its own chunk times, 2.837 ms on the card on average and 3.024 ms on the host | [`gpu-enqueue-predictions.json`](evidence/gpu-enqueue-predictions.json) |
| Worker pass | the same passes, each stretched to a host time drawn from the November 28 runs, 4.677 ms on average | [`gpu-worker-pass-predictions.json`](evidence/gpu-worker-pass-predictions.json) |

Both use the same event model, the same launch times, the same seeds, the same loads and the same random draws of passes. The length is the one difference. The launch cost prediction uses the card time of each pass, and its lengths differ by chunk size and depth. The worker pass prediction has one distribution of lengths for all 120 conditions. The first was committed on December 18, 2026, before any of the new runs. Its assumptions are in [`tools/gpu_enqueue_predictions.py`](../tools/gpu_enqueue_predictions.py), and those the second adds are in [`tools/gpu_worker_pass_predictions.py`](../tools/gpu_worker_pass_predictions.py).

The question between them is whether the longer pass of November 28 comes back. One day earlier the worker alone did not make passes that long under Poisson arrivals. [Pass timing](evidence/gpu-pass-timing.json) then ran the same calculation in the worker with the same driver, with no depth limit and no stop, and its median pass was 2.327 to 2.426 ms. Bursty arrivals gave 2.689 to 5.460 ms, which reaches the lengths of November 28. That leaves the way the depth runs launch and stop, the arrivals, and the state of the machine that day. A longer pass that comes back would not say which of them it was, and a machine that is slow again would look the same.

### The length of a pass inside the worker

Of the 213,339 passes in the November runs, 153,029 were stopped before their last chunk. Their full length is unknown and only known to be longer than what was measured. The depth page took the median of the completed passes, 3.828 ms. That favors short passes, since a long pass is more likely to meet a newer request.

The estimate here counts a stopped pass as cut short at its measured length, with the product limit method of [Kaplan and Meier (1958)](https://doi.org/10.1080/01621459.1958.10501452). Studies of algorithm running times treat runs that hit a time limit in the same way, for example [Tornede and others (2020)](https://doi.org/10.48550/arXiv.2007.02816). The median full pass becomes 4.811 ms, with 5 percent of passes at or below 2.423 ms and 95 percent at or below 6.615 ms.

The method assumes that the moment a pass was cut short says nothing else about its length. That does not quite hold. A stopped pass ends when the chunks it already launched have finished, which takes longer in a slow pass, so slow passes are watched for longer and the estimate is pushed up. Conditions with unlike passes are pooled as well. The mean is 5.408 ms at depth 1 and between 4.556 and 4.633 ms at the other depths. How far the estimate is off in all is not known.

### The same models on the November runs

Applied to the November conditions, with their seeds and load units, the launch cost model misses 630 of 960 cells and the worker pass model 184. The lengths of the second come from those same runs, so this is hindsight and no test of it. The 630 does not isolate the launch cost either, because that model also takes its chunk times from December 18. The counts for each chunk size are in the prediction file.

## How the runs will be read

1. A cell is one metric of one condition. It is a miss when the measured mean is more than 25 percent from the predicted mean. A prediction of zero misses any measurement above zero, and a value on one side only is a miss.
2. A cell the launch cost prediction misses gets the mark `W` when the worker pass prediction is within 25 percent there. The reason it names is the length of the pass inside the worker. It does not say why a pass was that long.
3. Every other miss of the launch cost prediction is marked `?`, not explained.
4. Cells that only the worker pass prediction misses are counted beside the marks. `W` is read as a reason only if there are more `W` cells than those, over all metrics together, and rule 5 finds that the longer pass came back.
5. The full pass inside the worker is estimated from the new runs with the same method. A mean over all rounds within 25 percent of 4.677 ms and not of 3.024 ms, the back to back pass on the same host clock, says that the longer pass came back. The reverse says that it did not. The two bands overlap from 3.508 to 3.780 ms, and a mean there or outside both decides nothing.
6. Each round is also estimated alone. The rounds hold different conditions, whose passes differ, so each one is set beside the November samples of the same conditions and not beside the other rounds.
7. The 126 cells marked `A` on the depth page and its 470 cells not explained are gone over by the same condition and metric. The seeds are new, and the load unit is 2.82 to 2.89 ms where it was 2.34 to 2.38 ms, so a condition of the same name has arrivals further apart than before.
8. Start delay and adopted age are given at p50, p99 and p99.9 with their counts. An adopted age rests on the adopted passes only, which are fewer than the starts.
9. Each p99 and p99.9 gets an interval made by drawing whole runs again, because the starts of one run depend on each other. A draw takes as many runs as the condition has, some of them more than once, and the interval is the middle 95 percent of 2,000 draws. A p99.9 from fewer than 3,688 values has no upper end, nor has a p99 from fewer than 368, and the table says so.
10. The value of each arrival seed stands beside the interval. The rounds repeat the same three arrival schedules, so the runs of a condition are fewer separate cases than their number says, and the interval is likely too narrow. In simulations by [Flynn and Peters (2004)](https://doi.org/10.1186/1472-6963-4-33) intervals made by drawing whole groups, there bias corrected and for a difference of means, held the true value less often than their nominal 95 percent, and the fewer the groups the less often.

[`tools/gpu_fresh_depth_reading.py`](../tools/gpu_fresh_depth_reading.py) applies these rules and prints every table once the results file exists. Results with fewer or more rounds than the rule gives are refused. The first command below writes the second prediction again and the other reads the runs. Neither needs a GPU.

```sh
python tools/gpu_worker_pass_predictions.py --output docs/evidence/gpu-worker-pass-predictions.json
python tools/gpu_fresh_depth_reading.py
```

### What the rules leave open

The ten rules do not say how runs are pooled or how a percentile is computed. The committed tools have handled both in the same way since December 25, 2026. This list was added a day later, before any fresh round had been set beside a prediction, and it changes no rule.

1. The measured mean of a metric is the mean of its values in the runs of the condition, and every run has the same weight. A run without a value is left out, for example a run with no adopted result when the metric is the adopted age.
2. The full pass is estimated from the passes of all rounds together, so a condition with more passes weighs more. At equal lengths a completed pass counts before a stopped one. If the longest pass of all was stopped, the share of passes that the estimate puts beyond the longest completed one is put at the length of that stopped pass. That step can only lower the mean, while the slow passes described above push it up.
3. The p50, p99 and p99.9 of a condition are read from the values of all its runs together, so a run with more values weighs more. The value of a seed is read in the same way from the runs of that seed. Each is the nearest rank, so a p99 is the smallest value with at least 99 percent of the values at or below it.
4. A draw picks from all runs of the condition without regard to the seed, so it can hold several runs of one seed and none of another. A run without a value can be drawn too, and a draw that holds no value at all is made again. The interval goes from the 50th to the 1,950th of the 2,000 drawn percentiles in rising order. There is no interval when fewer than two runs hold a value.
5. The random numbers of the draws are set by the condition, the quantity and the percentile, so the same results give the same intervals every time. Another 2,000 draws can end an interval at a different measured value, because a condition can have as few as nine runs. The largest values lie far apart, so for a p99.9 that can be a large step.

## Limits

One card, one machine, one model and arrivals generated by a script, on Windows with a working desktop. The rounds are spread over days, and each repeats the same three arrival schedules of a condition, so more rounds add samples and no new arrival pattern. The November runs used driver 621.40. A stop is the calculation declining to launch more. It is not preemption, and work already queued on the card runs to its end. Nothing here is a latency bound or a measure of human performance.
