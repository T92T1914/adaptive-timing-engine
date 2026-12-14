# Why are passes longer inside the worker? Protocol

In the [queue depth runs](gpu-queue-depth.md#passes-inside-the-worker-were-longer) the median completed pass inside the worker was longer than the card time of back to back passes in all 120 conditions. I could not say why. This page fixes how I test the candidate causes, before I have run any of them. It holds no result yet.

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

`base` and `thread` also run under a free threaded 3.14t build, to take the interpreter lock out. The `torch` index I install from lists a `cp314t` wheel for Windows with CUDA 13.0. The machine has no 3.14t interpreter yet, so those two runs wait. The two builds cannot share one process, so their rounds are not interleaved with each other. The GIL runs here use Python 3.11.8, so setting them beside 3.14t would change the interpreter version and the `torch` wheel along with the lock. That pair needs a 3.14 GIL build beside it before a difference can be laid on the lock. The predictions for 3.14t reuse the call costs measured on 3.11.8.

## Order and samples

The run takes 20 rounds. Each round runs one block of every chunk size and condition in a new shuffled order, after 5 warmup passes that are not kept. This is the randomized multiple interleaved trials design of [Abedi and Brecht (2017)](https://doi.org/10.1145/3030207.3030229), which spreads a drift in the machine over all conditions. Each condition ends with 10,000 passes, so its p99.9 rests on the slowest 10.

A sample is the host time from before the first launch to the return of the closing synchronize. The card time between an event before the pass and one after it is kept beside it. The card's utilization, memory and core clock are read before and after every block.

The receipt records the card, driver, driver model, `torch` build, Python build, whether the GIL is on, whether Windows gives the high resolution timer that `time.sleep` asks for, and the configured hardware accelerated GPU scheduling value from the registry. All of it is read and nothing is changed.

## Predictions

[`factor_costs.py`](../examples/gpu_queue_study/factor_costs.py) measured the host time of each single call: a launch, an event record, an event query, a generation read, one wake of the arrival thread, an idle synchronize and a graph replay. It times no pass. The wake it timed is the append and notify alone, not the return from sleep or taking the interpreter lock back. [`gpu_factor_predictions.py`](../tools/gpu_factor_predictions.py) walks a pass with those costs and the mean chunk times of the [depth chunk time run](evidence/gpu-depth-chunk-times.json), and lists its assumptions. The result is [`gpu-factor-predictions.json`](evidence/gpu-factor-predictions.json).

The main assumption is that the card starts each launched chunk at once. A launch cost 34 to 198 microseconds, an event record 12 to 14, an event query about 1.3 and a generation read about 0.9. Each is shorter than the chunk the card is busy with, so the model hides them all behind the card's own work. It predicts that no condition moves the median pass by more than 0.001 ms from `base`, which sits between 2.29 and 2.32 ms. The graph prediction does not use the measured replay cost of about 6 microseconds. The first chunk time already holds an ordinary launch from idle, so that prediction is likely a little high.

## How I will read it

1. A condition's measured median more than 25 percent from its predicted pass is a miss. On a pass of 2.3 ms that takes about 0.58 ms, so an effect smaller than that will not show as a miss. The next rule is where it shows.
2. A factor's effect is its median minus the `base` median of the same chunk size, set beside the predicted difference, with p99 and p99.9 next to it.
3. `factor_run.py` refuses to start until the prediction file is committed and on `origin/main`.
4. A miss gets a reason only when a measurement shows it. Otherwise it reads not explained.

The quick mode of `factor_run.py` swaps in a tiny model to check that the harness runs. It times nothing of the calculation under study.

## Limits

One card, one machine, one model and generated arrivals, on Windows under WDDM with a working desktop. The conditions run outside the worker, so a factor that only appears inside the worker's own thread would not show here. Nothing here is preemption or a latency bound.
