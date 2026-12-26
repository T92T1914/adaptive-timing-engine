# Why are passes longer inside the worker? Protocol

In the [queue depth runs](gpu-queue-depth.md#passes-inside-the-worker-were-longer) the median completed pass inside the worker was longer than the card time of back to back passes in all 120 conditions. The cause was not known. This page fixed how the candidate causes would be tested before any of them ran. It holds no result. The saved runs are listed under [The runs](#the-runs).

## What changes

Every condition starts from one plain pass: launch every chunk, then synchronize. Each changes one thing. The calculation and the chunk sizes of 1, 2, 4 and 8 blocks are the ones from the [first study](gpu-queue-study.md).

| Condition | The one change | Candidate cause it tests |
|---|---|---|
| `base` | none | the reference |
| `record` | an event is recorded after every launch | the cost of making events |
| `query` | the depth pass with every chunk queued, an event query before a launch and an event after it | a query can make the Windows display driver (WDDM) send queued work early |
| `read` | the worker's generation is read before every launch but the first, and it never goes stale | the generation reads |
| `thread` | a second Python thread sleeps to Poisson arrivals at load 1.5 and notifies a condition | the interpreter shared with the arrival thread |
| `graph` | the same chunks captured once as a CUDA graph and replayed | a floor with one launch and no Python between chunks |

The graph is only an instrument. A graph cannot stop between chunks, so it is no mode of the engine. One worker thread is parked in every condition, `base` included, because `read` needs a worker to read. It is never given a request.

`base` and `thread` also run under a free threaded 3.14t build, to take the interpreter lock out. The `torch` index this study installs from lists a `cp314t` wheel for Windows with CUDA 13.0. When this page was written the machine had no 3.14t interpreter. Those two runs came later. The two builds cannot share one process, so their rounds are not interleaved with each other. The main GIL run uses Python 3.11.8, so setting it beside 3.14t would change the interpreter version and the `torch` wheel along with the lock. A 3.14 GIL run is needed beside it before a difference can be laid on the lock, and [The runs](#the-runs) lists one on 3.14.11. The predictions for 3.14t reuse the call costs measured on 3.11.8.

## Order and samples

The run takes 20 rounds. Each round runs one block of every chunk size and condition in a new shuffled order, after 5 warmup passes that are not kept. This is the randomized multiple interleaved trials design of [Abedi and Brecht (2017)](https://doi.org/10.1145/3030207.3030229), which spreads a drift in the machine over all conditions. Each condition ends with 10,000 passes, so its p99.9 rests on the slowest 10.

A sample is the host time from before the first launch to the return of the closing synchronize. The card time between an event before the pass and one after it is kept beside it. The card's utilization, memory and core clock are read before and after every block.

The receipt records the card, driver, driver model, `torch` build, Python build, whether the GIL is on, whether Windows gives the high resolution timer that `time.sleep` asks for, and the configured hardware accelerated GPU scheduling value from the registry. All of it is read and nothing is changed.

## Predictions

[`factor_costs.py`](../examples/gpu_queue_study/factor_costs.py) measured the host time of each single call: a launch, an event record, an event query, a generation read, one wake of the arrival thread, an idle synchronize and a graph replay. It times no pass. The wake it timed is the append and notify alone, not the return from sleep or taking the interpreter lock back. [`gpu_factor_predictions.py`](../tools/gpu_factor_predictions.py) walks a pass with those costs and the mean chunk times of the [depth chunk time run](evidence/gpu-depth-chunk-times.json), and lists its assumptions. The result is [`gpu-factor-predictions.json`](evidence/gpu-factor-predictions.json).

The main assumption is that the card starts each launched chunk at once. A launch cost 34 to 198 microseconds, an event record 12 to 14, an event query about 1.3 and a generation read about 0.9. Each is shorter than the chunk the card is busy with, so the model hides them all behind the card's own work. It predicts that no condition moves the median pass by more than 0.001 ms from `base`, which sits between 2.29 and 2.32 ms. The graph prediction does not use the measured replay cost of about 6 microseconds. The first chunk time already holds an ordinary launch from idle, so that prediction is likely a little high.

## How the runs will be read

1. A condition's measured median more than 25 percent from its predicted pass is a miss. On a pass of 2.3 ms that takes about 0.58 ms, so an effect smaller than that will not show as a miss. The next rule is where it shows.
2. A factor's effect is its median minus the `base` median of the same chunk size, set beside the predicted difference, with p99 and p99.9 next to it.
3. `factor_run.py` refuses to start until the prediction file is committed and on `origin/main`.
4. A miss gets a reason only when a measurement shows it. Otherwise it reads not explained.

The quick mode of `factor_run.py` swaps in a tiny model to check that the harness runs. It times nothing of the calculation under study.

## Limits

One card, one machine, one model and generated arrivals, on Windows under WDDM with a working desktop. The conditions run outside the worker, so a factor that only appears inside the worker's own thread would not show here. Nothing here is preemption or a latency bound.

## The runs

The three runs took place from 08:11 to 08:38 UTC on December 16, 2026, at revision `24dfc9a`. The predictions they answer were committed at `8490f2c`, at 04:57 UTC on December 14. Each build ran in its own process, one after the other, on the same card.

| Build | Python | Conditions | Results |
|---|---|---|---|
| GIL | 3.11.8 | all six | [`gpu-factor-runs.json`](evidence/gpu-factor-runs.json) |
| Free threaded | 3.14.11 | `base` and `thread` | [`gpu-factor-runs-free-threaded.json`](evidence/gpu-factor-runs-free-threaded.json) |
| GIL | 3.14.11 | all six | [`gpu-factor-runs-gil-314.json`](evidence/gpu-factor-runs-gil-314.json) |

The two 3.14.11 builds come from the `python` and `python-freethreaded` packages on NuGet that the [Python documentation for Windows](https://docs.python.org/3.14/using/windows.html) lists. Each package matched the SHA512 hash that the NuGet catalog publishes for it.

| Package | SHA512 in the NuGet catalog |
|---|---|
| `python` 3.14.11 | `wulgx7C++1DVsQaHcx2HDs3WkJWf0K4jYTh2MS/lmgPX0ch/pt4VFS5YV2CnMq5zLQ/RUjbpwvZUeUooBaS3OQ==` |
| `python-freethreaded` 3.14.11 | `T4HznPoeFbxBr0wb61VSIR2mLozRadBt20kViprAqhZeQ2XR4Pc77Y6/JzCYT69214amiZBGSxVXZzwPc95msg==` |

Both were unpacked from the package archives into a folder of their own, with no installer run. `torch` 2.14.1 for CUDA 13.0 came from the same PyTorch index as the 3.11.8 environment, as its `cp314` and `cp314t` wheels. The 3.14.11 GIL build runs every GIL condition, so the free threaded pair can be compared with the Python release and the `torch` release held the same. Its predictions are the GIL rows, which come from call costs measured on 3.11.8.

Each results file names the prediction commit, the time its run started and the card's readings before and after every block. The samples file beside it keeps every timed pass. The [results page](gpu-pass-factor-results.md) reads the runs against the predictions.
