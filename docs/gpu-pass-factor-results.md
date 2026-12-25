# Pass time by factor

The [queue depth runs](gpu-queue-depth.md#passes-inside-the-worker-were-longer) found that the median completed pass inside the worker was longer than the card time of back to back passes. The [protocol](gpu-pass-factors.md) fixed how four candidate causes, a free threaded build and a CUDA graph floor would be tested, one change at a time, and its predictions were committed before any sample. This page sets the three saved runs beside them.

No one change accounts for the longer passes. The largest effect on a median pass was 0.118 ms, and it came from the CUDA graph, which removes time. The largest addition was 0.093 ms. The tests ran outside the worker.

```sh
python tools/gpu_factor_run_tables.py
python tools/render_factor_figure.py --check
```

Both commands need only the standard library and no GPU. The first prints the three tables on this page from the saved files.

![Median pass time by condition and chunk size, predicted and measured](gpu-pass-factors-obscur-wide.png)

There is also a [narrow edition](gpu-pass-factors-obscur.png), and both editions have an SVG: [wide](gpu-pass-factors-obscur-wide.svg) and [narrow](gpu-pass-factors-obscur.svg).

## Against the predictions

The protocol calls a measured median more than 25 percent from its prediction a miss. None of the 56 rows misses. The furthest is 10.3 percent above. Every median is above its prediction, by 6.0 to 8.6 percent for `base` and by 1.7 to 3.6 percent for `graph`. Why they sit above is not explained.

The rule compares a median with its prediction and not with `base`, and every `base` median already sat above its prediction. An added effect would have needed 0.38 to 0.44 ms to become a miss, and a removed one 0.72 to 0.77 ms. The protocol reads smaller effects as a condition's value minus the `base` value of the same chunk size in the same run. The predictions put every one of those differences at 0.001 ms or less on the median.

The last column of the first table pairs each condition with `base` inside each of the 20 rounds, which counts how often its round median was the higher one. A count near 10 is what no effect would look like. It was added when the runs were read and is not part of the protocol.

## What moves the median

The rows of this section cover the two builds with the interpreter lock, Python 3.11.8 and 3.14.11. A pass has 32, 16, 8 and 4 chunks at 1, 2, 4 and 8 blocks per chunk.

1. `graph` was 0.098 to 0.118 ms below `base` at every chunk size in both builds, and was the slower one in at most 1 round of 20. Its card time was lower too, by 0.091 to 0.103 ms. The gap is about the same with 4 launches as with 32. It was predicted to be zero, and the difference is not explained.
2. `record` added 0.079 and 0.083 ms with 32 chunks, 0.038 to 0.042 ms with 16 and 0.022 to 0.025 ms with 8. With 4 chunks the two builds disagree in sign, at -0.007 and +0.027 ms. It was predicted to be hidden behind the card's work, and the added time is not explained.
3. `query` includes the event records of `record`, so the two effects must not be added. The medians of `query` and `record` differ by at most 0.014 ms in either direction, so the event queries show no further cost on the median.
4. `read` and `thread` stayed within 0.022 ms of `base`.

## The free threaded build

Taking the interpreter lock out changed little here. With the Python release and the `torch` release held the same, the free threaded medians of `base` and `thread` are within 0.017 ms of the build with the lock. The p99 values are within 0.042 ms and the p99.9 values within 0.144 ms. The two builds ran one after the other and not in shared rounds.

## The tail

In the builds with the lock, p99 sits 1.11 to 1.22 ms above the median for `base` and 1.11 to 1.16 ms above it for `graph`. The graph replay has one launch and no Python between chunks, and it keeps a tail of about the same length. Its p99 is 0.063 to 0.204 ms below that of `base` and its p99.9 is 0.028 to 0.456 ms below, which is partly the shift already in the median. So no host factor measured here explains the tail.

These runs also cannot separate the path that submits work to the card under the Windows display driver (WDDM), the card itself and other programs on the working desktop. Telling the first two apart needs a profiler. None was run, because this study uses no profiler that asks for administrator rights or the GPU counter permission. All three receipts record hardware accelerated GPU scheduling as on. Nothing was changed to test the other setting.

A p99.9 rests on the slowest 10 passes of 10,000. The differences from `base` at p99.9 run from -0.456 to +0.318 ms, and one condition can be above in one build and below in the other.

## What this says about the depth runs

The [queue depth page](gpu-queue-depth.md#why-the-misses-happen) has two groups of misses.

1. 470 cells are not explained. They stay that way. The depth page gives 3.828 ms as the median of every completed pass in the worker, against back to back passes of 2.314 to 3.080 ms on the host. No single change above comes near that difference. Its replay with longer passes is still an observation and gives no cell a reason.
2. 126 cells carry the mark `A`, where the model treats a launch as taking no time and the runs stopped passes. They keep the mark. These runs do not time a launch inside a pass. The [call costs](evidence/gpu-factor-costs.json) measured before them put one launch at a median of 34 to 198 microseconds by chunk size, so the assumption does not hold for a single call either.

The fresh depth conditions that use a measured launch cost have predictions committed and no results yet.

## Limits

One card, one machine, one model and generated arrivals, on Windows under WDDM with a working desktop. The card was an NVIDIA GeForce RTX 4090 with driver 621.47, CUDA 13.0 and `torch` 2.14.1. The depth runs these results are set against used driver 621.40.

Each condition ran outside the worker and changed one thing, so a cause that needs the worker's own thread, or two changes together, would not show. The arrival thread of `thread` sleeps with `time.sleep`. The [Python documentation](https://docs.python.org/3.14/library/time.html#time.sleep) says that on Windows 10 and newer it uses a high resolution timer, and all three receipts record that Windows gives one.

Nothing here is preemption or a latency bound.

## Effect of each factor

Each effect is the condition minus `base`, for the same chunk size in the same run. The free threaded run has only `base` and `thread`.

| Run | Chunk blocks | Condition | Predicted effect on the median (ms) | Effect on the median (ms) | Effect on p99 (ms) | Effect on p99.9 (ms) | Rounds slower than base, of 20 |
|---|---|---|---|---|---|---|---|
| 3.11.8 GIL | 1 | `record` | 0.000 | +0.079 | +0.018 | -0.067 | 15 |
| 3.11.8 GIL | 1 | `query` | 0.000 | +0.072 | -0.002 | -0.152 | 17 |
| 3.11.8 GIL | 1 | `read` | 0.000 | -0.003 | -0.088 | -0.330 | 13 |
| 3.11.8 GIL | 1 | `thread` | +0.001 | -0.022 | -0.110 | -0.428 | 9 |
| 3.11.8 GIL | 1 | `graph` | 0.000 | -0.118 | -0.204 | -0.456 | 0 |
| 3.11.8 GIL | 2 | `record` | 0.000 | +0.042 | +0.067 | +0.186 | 18 |
| 3.11.8 GIL | 2 | `query` | 0.000 | +0.052 | +0.073 | +0.085 | 18 |
| 3.11.8 GIL | 2 | `read` | 0.000 | +0.021 | +0.065 | +0.019 | 15 |
| 3.11.8 GIL | 2 | `thread` | +0.001 | +0.015 | +0.037 | +0.066 | 14 |
| 3.11.8 GIL | 2 | `graph` | 0.000 | -0.099 | -0.071 | -0.056 | 0 |
| 3.11.8 GIL | 4 | `record` | 0.000 | +0.022 | +0.017 | -0.002 | 14 |
| 3.11.8 GIL | 4 | `query` | 0.000 | +0.017 | +0.002 | -0.032 | 10 |
| 3.11.8 GIL | 4 | `read` | 0.000 | +0.002 | -0.019 | -0.053 | 13 |
| 3.11.8 GIL | 4 | `thread` | +0.001 | +0.008 | -0.014 | +0.085 | 12 |
| 3.11.8 GIL | 4 | `graph` | 0.000 | -0.109 | -0.066 | -0.107 | 0 |
| 3.11.8 GIL | 8 | `record` | 0.000 | -0.007 | -0.011 | -0.057 | 9 |
| 3.11.8 GIL | 8 | `query` | 0.000 | -0.009 | -0.043 | -0.029 | 6 |
| 3.11.8 GIL | 8 | `read` | 0.000 | -0.004 | -0.012 | -0.116 | 8 |
| 3.11.8 GIL | 8 | `thread` | +0.001 | 0.000 | -0.004 | +0.019 | 10 |
| 3.11.8 GIL | 8 | `graph` | 0.000 | -0.113 | -0.111 | -0.067 | 1 |
| 3.14.11 free threaded | 1 | `thread` | 0.000 | -0.004 | 0.000 | 0.000 | 10 |
| 3.14.11 free threaded | 2 | `thread` | 0.000 | -0.006 | -0.028 | -0.067 | 8 |
| 3.14.11 free threaded | 4 | `thread` | 0.000 | +0.005 | +0.003 | +0.041 | 10 |
| 3.14.11 free threaded | 8 | `thread` | 0.000 | -0.015 | +0.005 | +0.061 | 6 |
| 3.14.11 GIL | 1 | `record` | 0.000 | +0.083 | +0.087 | +0.245 | 19 |
| 3.14.11 GIL | 1 | `query` | 0.000 | +0.093 | +0.156 | +0.318 | 19 |
| 3.14.11 GIL | 1 | `read` | 0.000 | +0.010 | -0.002 | +0.144 | 12 |
| 3.14.11 GIL | 1 | `thread` | +0.001 | +0.021 | +0.010 | -0.010 | 14 |
| 3.14.11 GIL | 1 | `graph` | 0.000 | -0.101 | -0.097 | -0.028 | 0 |
| 3.14.11 GIL | 2 | `record` | 0.000 | +0.038 | +0.027 | +0.091 | 15 |
| 3.14.11 GIL | 2 | `query` | 0.000 | +0.038 | +0.049 | +0.030 | 17 |
| 3.14.11 GIL | 2 | `read` | 0.000 | +0.004 | -0.033 | +0.130 | 12 |
| 3.14.11 GIL | 2 | `thread` | +0.001 | -0.002 | -0.038 | -0.116 | 10 |
| 3.14.11 GIL | 2 | `graph` | 0.000 | -0.104 | -0.130 | -0.128 | 0 |
| 3.14.11 GIL | 4 | `record` | 0.000 | +0.025 | +0.010 | +0.055 | 14 |
| 3.14.11 GIL | 4 | `query` | 0.000 | +0.033 | +0.047 | +0.030 | 16 |
| 3.14.11 GIL | 4 | `read` | 0.000 | +0.004 | -0.002 | -0.031 | 9 |
| 3.14.11 GIL | 4 | `thread` | +0.001 | +0.006 | -0.003 | +0.004 | 13 |
| 3.14.11 GIL | 4 | `graph` | 0.000 | -0.101 | -0.063 | -0.045 | 0 |
| 3.14.11 GIL | 8 | `record` | 0.000 | +0.027 | -0.019 | +0.018 | 15 |
| 3.14.11 GIL | 8 | `query` | 0.000 | +0.013 | +0.005 | +0.071 | 11 |
| 3.14.11 GIL | 8 | `read` | 0.000 | +0.005 | -0.038 | -0.064 | 10 |
| 3.14.11 GIL | 8 | `thread` | +0.001 | +0.014 | -0.035 | -0.079 | 13 |
| 3.14.11 GIL | 8 | `graph` | 0.000 | -0.098 | -0.086 | -0.122 | 1 |

## Free threaded against the lock

Free threaded minus the build with the lock, both on Python 3.14.11.

| Chunk blocks | Condition | Median difference (ms) | p99 difference (ms) | p99.9 difference (ms) |
|---|---|---|---|---|
| 1 | `base` | +0.015 | -0.004 | +0.038 |
| 1 | `thread` | -0.010 | -0.014 | +0.048 |
| 2 | `base` | 0.000 | -0.024 | -0.021 |
| 2 | `thread` | -0.005 | -0.015 | +0.028 |
| 4 | `base` | +0.008 | -0.001 | -0.023 |
| 4 | `thread` | +0.006 | +0.005 | +0.014 |
| 8 | `base` | +0.012 | -0.042 | -0.144 |
| 8 | `thread` | -0.017 | -0.001 | -0.004 |

## Every row

| Run | Chunk blocks | Condition | Predicted pass (ms) | Median (ms) | Median against predicted | p99 (ms) | p99.9 (ms) | Passes |
|---|---|---|---|---|---|---|---|---|
| 3.11.8 GIL | 1 | `base` | 2.321 | 2.482 | +6.9% | 3.698 | 4.409 | 10,000 |
| 3.11.8 GIL | 1 | `record` | 2.321 | 2.561 | +10.3% | 3.716 | 4.342 | 10,000 |
| 3.11.8 GIL | 1 | `query` | 2.321 | 2.555 | +10.1% | 3.696 | 4.257 | 10,000 |
| 3.11.8 GIL | 1 | `read` | 2.321 | 2.480 | +6.8% | 3.610 | 4.079 | 10,000 |
| 3.11.8 GIL | 1 | `thread` | 2.322 | 2.461 | +6.0% | 3.588 | 3.980 | 10,000 |
| 3.11.8 GIL | 1 | `graph` | 2.321 | 2.365 | +1.9% | 3.494 | 3.953 | 10,000 |
| 3.11.8 GIL | 2 | `base` | 2.304 | 2.467 | +7.1% | 3.573 | 3.945 | 10,000 |
| 3.11.8 GIL | 2 | `record` | 2.304 | 2.509 | +8.9% | 3.640 | 4.131 | 10,000 |
| 3.11.8 GIL | 2 | `query` | 2.304 | 2.519 | +9.3% | 3.646 | 4.030 | 10,000 |
| 3.11.8 GIL | 2 | `read` | 2.304 | 2.487 | +8.0% | 3.638 | 3.964 | 10,000 |
| 3.11.8 GIL | 2 | `thread` | 2.305 | 2.481 | +7.7% | 3.610 | 4.011 | 10,000 |
| 3.11.8 GIL | 2 | `graph` | 2.304 | 2.367 | +2.7% | 3.502 | 3.889 | 10,000 |
| 3.11.8 GIL | 4 | `base` | 2.298 | 2.473 | +7.6% | 3.591 | 4.005 | 10,000 |
| 3.11.8 GIL | 4 | `record` | 2.298 | 2.494 | +8.6% | 3.607 | 4.004 | 10,000 |
| 3.11.8 GIL | 4 | `query` | 2.298 | 2.490 | +8.4% | 3.592 | 3.973 | 10,000 |
| 3.11.8 GIL | 4 | `read` | 2.298 | 2.475 | +7.7% | 3.572 | 3.953 | 10,000 |
| 3.11.8 GIL | 4 | `thread` | 2.299 | 2.481 | +7.9% | 3.576 | 4.091 | 10,000 |
| 3.11.8 GIL | 4 | `graph` | 2.298 | 2.364 | +2.9% | 3.525 | 3.898 | 10,000 |
| 3.11.8 GIL | 8 | `base` | 2.285 | 2.481 | +8.6% | 3.619 | 4.047 | 10,000 |
| 3.11.8 GIL | 8 | `record` | 2.285 | 2.474 | +8.3% | 3.608 | 3.990 | 10,000 |
| 3.11.8 GIL | 8 | `query` | 2.285 | 2.472 | +8.2% | 3.576 | 4.018 | 10,000 |
| 3.11.8 GIL | 8 | `read` | 2.285 | 2.478 | +8.4% | 3.607 | 3.931 | 10,000 |
| 3.11.8 GIL | 8 | `thread` | 2.286 | 2.482 | +8.6% | 3.615 | 4.065 | 10,000 |
| 3.11.8 GIL | 8 | `graph` | 2.285 | 2.368 | +3.6% | 3.508 | 3.980 | 10,000 |
| 3.14.11 free threaded | 1 | `base` | 2.321 | 2.476 | +6.7% | 3.595 | 3.975 | 10,000 |
| 3.14.11 free threaded | 1 | `thread` | 2.321 | 2.472 | +6.5% | 3.596 | 3.976 | 10,000 |
| 3.14.11 free threaded | 2 | `base` | 2.304 | 2.478 | +7.6% | 3.591 | 4.010 | 10,000 |
| 3.14.11 free threaded | 2 | `thread` | 2.304 | 2.472 | +7.3% | 3.562 | 3.942 | 10,000 |
| 3.14.11 free threaded | 4 | `base` | 2.298 | 2.479 | +7.9% | 3.584 | 3.944 | 10,000 |
| 3.14.11 free threaded | 4 | `thread` | 2.298 | 2.484 | +8.1% | 3.587 | 3.985 | 10,000 |
| 3.14.11 free threaded | 8 | `base` | 2.285 | 2.478 | +8.4% | 3.561 | 3.895 | 10,000 |
| 3.14.11 free threaded | 8 | `thread` | 2.285 | 2.463 | +7.8% | 3.567 | 3.956 | 10,000 |
| 3.14.11 GIL | 1 | `base` | 2.321 | 2.461 | +6.0% | 3.600 | 3.937 | 10,000 |
| 3.14.11 GIL | 1 | `record` | 2.321 | 2.544 | +9.6% | 3.686 | 4.182 | 10,000 |
| 3.14.11 GIL | 1 | `query` | 2.321 | 2.554 | +10.0% | 3.755 | 4.255 | 10,000 |
| 3.14.11 GIL | 1 | `read` | 2.321 | 2.471 | +6.4% | 3.598 | 4.082 | 10,000 |
| 3.14.11 GIL | 1 | `thread` | 2.322 | 2.482 | +6.9% | 3.610 | 3.928 | 10,000 |
| 3.14.11 GIL | 1 | `graph` | 2.321 | 2.361 | +1.7% | 3.503 | 3.910 | 10,000 |
| 3.14.11 GIL | 2 | `base` | 2.304 | 2.479 | +7.6% | 3.615 | 4.030 | 10,000 |
| 3.14.11 GIL | 2 | `record` | 2.304 | 2.517 | +9.2% | 3.641 | 4.122 | 10,000 |
| 3.14.11 GIL | 2 | `query` | 2.304 | 2.517 | +9.2% | 3.664 | 4.061 | 10,000 |
| 3.14.11 GIL | 2 | `read` | 2.304 | 2.483 | +7.8% | 3.582 | 4.161 | 10,000 |
| 3.14.11 GIL | 2 | `thread` | 2.305 | 2.477 | +7.5% | 3.577 | 3.915 | 10,000 |
| 3.14.11 GIL | 2 | `graph` | 2.304 | 2.375 | +3.1% | 3.485 | 3.902 | 10,000 |
| 3.14.11 GIL | 4 | `base` | 2.298 | 2.471 | +7.6% | 3.585 | 3.966 | 10,000 |
| 3.14.11 GIL | 4 | `record` | 2.298 | 2.497 | +8.7% | 3.595 | 4.021 | 10,000 |
| 3.14.11 GIL | 4 | `query` | 2.298 | 2.504 | +9.0% | 3.632 | 3.996 | 10,000 |
| 3.14.11 GIL | 4 | `read` | 2.298 | 2.475 | +7.7% | 3.584 | 3.935 | 10,000 |
| 3.14.11 GIL | 4 | `thread` | 2.299 | 2.478 | +7.8% | 3.582 | 3.970 | 10,000 |
| 3.14.11 GIL | 4 | `graph` | 2.298 | 2.370 | +3.2% | 3.522 | 3.921 | 10,000 |
| 3.14.11 GIL | 8 | `base` | 2.285 | 2.466 | +7.9% | 3.603 | 4.039 | 10,000 |
| 3.14.11 GIL | 8 | `record` | 2.285 | 2.493 | +9.1% | 3.584 | 4.057 | 10,000 |
| 3.14.11 GIL | 8 | `query` | 2.285 | 2.479 | +8.5% | 3.608 | 4.110 | 10,000 |
| 3.14.11 GIL | 8 | `read` | 2.285 | 2.471 | +8.1% | 3.565 | 3.975 | 10,000 |
| 3.14.11 GIL | 8 | `thread` | 2.286 | 2.479 | +8.5% | 3.568 | 3.960 | 10,000 |
| 3.14.11 GIL | 8 | `graph` | 2.285 | 2.368 | +3.6% | 3.518 | 3.917 | 10,000 |
