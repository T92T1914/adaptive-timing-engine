# Queue depth with a measured launch cost

The [queue depth runs](gpu-queue-depth.md) of November 28, 2026 missed 596 of 960 predicted cells by more than 25 percent. The model behind those predictions treated a launch as taking no time, and passes inside the worker ran longer than it assumed. A new set of runs, with new arrival seeds, tests two later predictions against the real worker. This page fixes how those runs will be read. It holds no result.

## State of the runs

The runs come in rounds, and each round is saved when it ends. Three rounds ran between 13:09 UTC on December 24 and 04:09 UTC on December 25, 2026, before the second prediction and the rules on this page were written. Together they cover each of the 120 conditions once. Until then only their start counts, arrival lateness, card readings, failures and longest pass had been looked at. The start count of a condition is its computed share times the requests, so that one metric had been seen as a count. None had been set beside a prediction. The remaining rounds follow, and a condition stops running once it holds 10,000 starts.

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

[`tools/gpu_fresh_depth_reading.py`](../tools/gpu_fresh_depth_reading.py) applies these rules and prints every table once the results file exists. The first command below writes the second prediction again and the other reads the runs. Neither needs a GPU.

```sh
python tools/gpu_worker_pass_predictions.py --output docs/evidence/gpu-worker-pass-predictions.json
python tools/gpu_fresh_depth_reading.py
```

## Limits

One card, one machine, one model and arrivals generated by a script, on Windows with a working desktop. The rounds are spread over days, and each repeats the same three arrival schedules of a condition, so more rounds add samples and no new arrival pattern. The November runs used driver 621.40. A stop is the calculation declining to launch more. It is not preemption, and work already queued on the card runs to its end. Nothing here is a latency bound or a measure of human performance.
