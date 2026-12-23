# Adaptive Timing Engine

[![CI](https://github.com/T92T1914/adaptive-timing-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/T92T1914/adaptive-timing-engine/actions/workflows/ci.yml)

An older calculation can finish correctly after its input has changed. Adaptive Timing Engine records that completion without letting it replace the current answer. It keeps planning, physical execution and adoption of the result separate, with bounded background work and an offline trace explorer.

The default package uses Python 3.11 or newer with no runtime dependencies. Its historical workload studies are synthetic. Optional real execution and installed consumers have their own contracts and evidence.

The request mailbox is generalized from a larger private application. The event model, executor and experiment around it are independent of that application. Everything needed to run this version is here. The offline experiment's workloads and parameters are synthetic, so those results describe the simulation rather than validated human performance.

[Run revised inputs](#analyze-local-revisions) · [Simulation and saved traces](#run-it) · [Measured examples](#measured-examples) · [Architecture](#architecture) · [Design decisions](docs/design-decisions.md)

[Explore the browser demo](https://t92t1914.github.io/adaptive-timing-engine/) · [Open in Codespaces](https://codespaces.new/T92T1914/adaptive-timing-engine)

Reading in another language? [Translation help](https://github.com/T92T1914/T92T1914/blob/main/TRANSLATION.md).

## Run it

```sh
git clone https://github.com/T92T1914/adaptive-timing-engine.git
cd adaptive-timing-engine
python -m adaptive_timing demo
python -m unittest discover -s tests -v
```

Open `reports/demo.html` in a browser. It is a self contained trace explorer: choose a workload, disable an individual mechanism, switch the paired seed, zoom into a time interval, and export the selected trace. It works offline and makes no network requests.

The [current explorer](https://t92t1914.github.io/adaptive-timing-engine/explorer.html) presents the saved traces with Auto, Clair and Obscur appearances. Download its HTML file to keep using it offline. Switching appearance preserves the workload, policy, seed and visible time window. Planned, constrained and rejected tasks use different marks as well as colors. Inter uses installed local faces with a system fallback, without downloading fonts.

The [committed demonstration](docs/evidence/demo.html) remains an unchanged historical artifact. [Results](docs/evidence/results.md), [summary JSON](docs/evidence/results.json), and [compressed full traces](docs/evidence/traces.json.gz) are available without running the project. To render those same values with the current presentation, without running another experiment:

```sh
python tools/render_saved_viewer.py --output reports/retained
```

Open `reports/retained/explorer.html`. Its provenance records the trace archive hash, renderer identity and theme source. The retained experiment did not record an evaluated Git revision, so that field remains unknown. A new rendering does not supply missing experimental provenance. See [the presentation contract](docs/presentation.md) for font, data and verification boundaries.

```sh
python -m adaptive_timing benchmark --events 240 --output reports/comparison
python examples/replanning.py
pip install .
adaptive-timing demo --events 120
```

Installation is optional when running from a checkout. The wheel includes the viewer template and its presentation resources. CI checks standard CPython 3.11 through 3.15 on Ubuntu, Windows and macOS, plus the free threaded builds of 3.14 and 3.15 on the same three systems, including the source suite, wheel resources, a fresh installed consumer for revised analysis and passive receipt inspection. The runner for caller manifests has source regressions in that matrix. It also passed a fresh installed qualification on Windows CPython 3.11.8 on November 27, 2026, and the [record of that run](docs/evidence/revision-file-install.json) names the revision, the wheel and the saved receipt. `python tools/check_revision_file_install.py --output record.json` repeats it. Separate browser checks used only in development exercise the generated viewer.

## Measured examples

<a href="docs/visual-example.md">
  <picture>
    <source media="(min-width: 1024px)" srcset="docs/adaptive-timing-obscur-wide.png">
    <img src="docs/adaptive-timing-obscur.png" alt="Recorded worker example: 101 submitted requests produce two calculations, 99 waiting requests are replaced and one stale result is rejected. The retained result is payload 100, revision 101. Spacing shows event order, not elapsed time." width="900">
  </picture>
</a>

One calculation can run while one request waits. New requests replace the waiting request, and an obsolete result is rejected when the active calculation finishes. The diagram shows event order, not elapsed time.
[Reproduce and inspect the values](docs/visual-example.md), or open the retained
Clair [stacked](docs/adaptive-timing-clair.png) or
[wide](docs/adaptive-timing-clair-wide.png) alternate. The entry graphic remains Obscur.

The committed experiment compares 4 workloads × 4 policy variants × 3 seeds, with 240 tasks per case. Policies receive identical events and identical per event random draws. Seeds are 7, 42, and 73. All parameters and interpreter details are recorded alongside the results.

| Question | Observation at seed 42 | What it establishes |
| --- | --- | --- |
| Does load response change the trace? | In the burst workload, full policy absolute offset p95 is 34.942 ms, versus 28.060 ms with load response disabled. | The workload mechanism affects observable timing. This is not a realism score. |
| Does more variation improve admission? | Under saturation, the full policy admits 96/240 tasks, and disabling variation admits 108/240. | The variability/admission tradeoff is visible. No universal improvement is claimed. |
| Can queued planning grow without bound? | 101 requests → 2 calculations, with 99 queued requests replaced and 1 obsolete result rejected in a gated worker experiment. | One active calculation and one waiting request, and obsolete output cannot replace current work. |
| Can a valid plan still miss deadlines? | The execution experiment compares 2, 40, and 150 ms virtual polling intervals, recording admitted, dispatched, and expired tasks separately. | Planning feasibility does not guarantee execution timeliness. |

See the [complete results](docs/evidence/results.md) for every seed, including results that are less favorable. Wall clock measurements are specific to the recorded environment. Virtual polling delays are simulated inputs, not measured operating system wakeup latency. The [wall clock study](docs/wall-clock-study.md) measures planning, the reference swap, polling and adoption on one Windows computer, and again on hosted Linux and macOS runners, with one free threaded build. It is a record of those runs and gives no latency bound. The [queue model](docs/queue-model.md) predicts how many requests the worker computes and keeps, then sets the prediction beside the real worker on a virtual clock. It matches for Poisson arrivals, misses for evenly spaced and bursty ones, and names each miss. The [GPU queue study](docs/gpu-queue-study.md) puts a real calculation on an RTX 4090 under the worker, and most predictions written beforehand miss. Letting the calculation stop itself between chunks, which is not forced cancellation, lowered the stale share of busy GPU time in all 16 cells measured on a shared desktop card but did not make the kept results fresher in general. A [queue depth study](docs/gpu-queue-depth.md) keeps more chunks of that calculation queued on one CUDA stream, and its runs show fewer synchronizes at greater depth and more time spent after a newer request with every chunk queued than with one. Against predictions committed beforehand, 596 of 960 cells miss by more than 25 percent, no queued chunk is removed and nothing there is a latency bound.

### Planning as information arrives

`CausalScheduler` receives immutable announcements, updates and cancellations.
A task announced before its release is legitimately known future work. A fact
that has not arrived is absent from the planning snapshot. Updating the known
catalog invalidates old results, while issued IDs and service reservations
survive. The [information contract and API example](docs/causal-policy.md)
explain equal timestamp ordering, terminal states and delayed results.

The new [causal comparison report](https://t92t1914.github.io/adaptive-timing-engine/causal.html)
retains 24 pairs across four synthetic workloads, two delivery patterns and
three seeds. The causal policy dispatched fewer tasks in 9 pairs, the same
number in 7 and more in 8. At seed 42, steady work with revisions dispatched
100 tasks under the causal policy and 111 under the offline comparator.
Saturation also exposed cases where repeated causal replanning dispatched more
work. These are whole policy comparisons, including different information and
effort estimates. They do not establish a universal winner.

The [protocol](docs/causal-protocol.md) and implementation were committed before
the run. [Every result](docs/causal-evidence/results.md),
[summary values](docs/causal-evidence/summary.json) and
[raw traces](docs/causal-evidence/raw.json.gz) are retained. Planned entries,
distinct admissions, rejection, expiration, dispatch and cancellation remain
separate. External completion is unknown. This study does not rerun or supply
a missing evaluated revision for the original batch experiment.

### Optional real execution

The [optional CUDA application](docs/cuda-application.md) connects owned Python
submission snapshots to the runtime's reusable histogram. A single resource
owner handles repeated calls and explicit close. The runnable example checks
full outputs, cancellation requests, obsolete generations and bounded capacity.
It requires a runtime package built explicitly with CUDA support. Default imports and
simulation studies keep their existing dependencies and behavior.

The default explorer and historical comparisons remain simulations. An optional
[`RealExecutor`](docs/real-execution.md) can accept their dispatch records and
run synchronous callables. It records actual start, completion and owner
reconciliation on a separate monotonic wall clock. Cancellation requests and
stale results remain distinct from physical completion. A resource stays
reserved until its callable has returned and its result has been reconciled.

```sh
python examples/real_execution.py --output reports/real-execution.json
```

This example executes and checks two real CPU sums. It adds no runtime
dependencies and makes no throughput or real deadline claim. The
[execution contract](docs/real-execution.md) explains input ownership, bounded
submission, cooperative cancellation and the synchronization a future device
adapter must provide.

An [optional native CPU example](docs/real-execution.md#explicit-native-cpu-example)
uses the separately installed numerical runtime for reduction, tiled histograms
and a stencil. It verifies submission snapshots and actual completed results
without changing the default dependencies or historical comparisons.

### Analyze local revisions

The installed consumer runs finite local JSON revisions through the default CPU
analyzer. It admits the complete manifest before workers start, keeps physically accepted
work owned until completion and reconciliation and adopts an answer only for the current
data revision.

After cloning the repository, install the package with `python -m pip install .`.
Save this input as `revisions.json` and choose an unused receipt filename:

```json
{"schema_version": 1, "revisions": [
  {"not_before": 0, "values": [9]},
  {"not_before": 0.01, "values": [1, 2, 255, 2]}
]}
```

```sh
python -m adaptive_timing.revision_file revisions.json --output receipt.json
python -m adaptive_timing.receipt_check receipt.json --record session --json
```

If the runner reports complete work, the final current summary has count 4 and
total 260. Intermediate physical outcomes can vary with the schedule. Requested
offsets do not promise exact delivery, physical start or completion times.

The checker inspects the embedded session, while the runner wrapper records its
own outcome and requested deliveries. A consistent session can be incomplete.
Read represented completion separately from the checker's exit status.

See the [input and API contract](docs/revision-file.md),
[session lifecycle](docs/revised-work.md) and
[passive receipt checker](docs/receipt-check.md). The timeout is a soft observation
budget followed by waiting cleanup. A consistent saved receipt does not
authenticate its producer or prove that execution occurred. This adds no hard
real time or throughput guarantee.

The [lifecycle for revised work](docs/revised-work.md#recorded-lifecycle) explains a
separate retained demonstration with three revisions. Its figure shows event order,
not measured timing, and preserves the original example with 101 requests above.

## Architecture

```mermaid
flowchart LR
    A[Immutable event snapshot] --> B[Latest request mailbox]
    B --> C[Background planner]
    C --> D[Validated immutable plan]
    D --> E{Current revision?}
    E -->|yes| F[Executor on the owning thread]
    E -->|no| G[Discard obsolete result]
    F --> H[Dispatch or expiration records]
    H --> I[Trace and evidence]
```

| Component | Responsibility | Decision worth inspecting |
| --- | --- | --- |
| [`model.py`](adaptive_timing/model.py) | Timing policy, workload, recovery, resource windows | Noise is keyed by event identity, so an ablation cannot accidentally change its random inputs. |
| [`causal.py`](adaptive_timing/causal.py) | Delivered information, incremental planning and result adoption | A result must match the current immutable request and generation before it can change the session. |
| [`worker.py`](adaptive_timing/worker.py) | Latest request computation and versioned outcomes | A new request invalidates already completed pending output immediately, not only when its replacement finishes. |
| [`runtime.py`](adaptive_timing/runtime.py) | Plan adoption and incremental virtual dispatch | Issued IDs and resource reservations survive replanning, and the poll budget also counts duplicates and deferred tasks. |
| [`execution.py`](adaptive_timing/execution.py) | Optional callable execution and observed completion | A cancellation request or stale result does not release a running operation's resource. |
| [`revised_analysis.py`](adaptive_timing/revised_analysis.py) | Finite revised numeric work and current adoption | Data revisions, planning generations and physical outcomes stay separate. |
| [`revision_file.py`](adaptive_timing/revision_file.py) | Manifests supplied by the caller and runner outcomes | Admit the bounded input before workers start, and record requested offsets separately from actual deliveries. |
| [`receipt_check.py`](adaptive_timing/receipt_check.py) | Passive inspection of supported saved claims | Check internal agreement without following receipt paths, replaying work or authenticating execution. |
| [`experiment.py`](adaptive_timing/experiment.py) | Generated data and paired comparisons | Full traces accompany measurements, and execution expiration is separate from planning rejection. |
| [`tests/test_engine.py`](tests/test_engine.py) | Failure cases and independent invariants | Deterministic thread gates expose stale output races without relying on convenient sleep timing. |

An event has an immutable ID, target time, earliest start, completion deadline, service duration, and resource. A resource is a serial server, and different resources can operate concurrently. The planner processes events by target time and ID, applies the configured timing policy, and either admits an event within its feasible interval or explicitly rejects it.

## Scope and limits

* The behavioral policy uses workload dependent variation and a synthetic effort/recovery state. There are no fitted human profiles, learned model weights, or claims of human indistinguishability.
* `build_plan` is the preserved offline comparator. It knows the full input batch and uses a centered workload window. `CausalScheduler` only counts delivered outstanding work and builds effort from virtual dispatch history plus the current plan. Neither is an optimal admission algorithm.
* The causal session uses one complete delivery group per timestamp. Rejected, expired, dispatched and canceled IDs are terminal. It clears unissued work when new information arrives, which can lose opportunities while replacement planning is delayed. See the [causal contract](docs/causal-policy.md) before integrating an asynchronous caller.
* The background worker is a thread. It keeps planning out of the polling method but does not isolate CPU bound Python work from the GIL. It cannot forcibly cancel an in progress calculation.
* Polling processes at most its candidate budget. Plan validation happens during construction, before adoption. Python reference cleanup, allocation, garbage collection, locking, and OS scheduling still prevent a hard real time latency guarantee.
* The default executor returns virtual dispatch records. Service durations are assumed inputs, not measurements of a real device. The optional callable executor records actual completion separately and requires synchronous completion from every adapter. Event IDs cannot be reused during either executor session. Its issued ID set grows until that session is discarded.
* The tests and experiments demonstrate this independent implementation. They do not transfer validation or performance results from the private application.

## License

MIT. See [LICENSE](LICENSE).

## Questions and contributions

Found a problem or have a useful comparison? [Open an issue](https://github.com/T92T1914/adaptive-timing-engine/issues) with a small runnable example. The [contribution guide](CONTRIBUTING.md) covers setup, checks and the evidence to include with a change.

## Engineering skills in this project

This project studies what happens when new work arrives before the old calculation finishes. It connects concurrency, scheduling and diagnostics in a small system with an inspectable event trace.

- Concurrency: inspect the worker that replaces waiting requests and rejects obsolete results. [Inspect the work](adaptive_timing/worker.py).
- Runtime state: follow plan adoption, resource reservations and bounded dispatch. [Inspect the work](adaptive_timing/runtime.py).
- Controlled experiments: compare the same workload and seed with one mechanism disabled. [Inspect the work](docs/evidence/results.md).

These patterns are useful in backend services and interactive applications. The simulation is synthetic and does not establish hard real time guarantees or a calibrated model of human performance.

See [sharing previews](docs/sharing-preview.md) for the maintained link image and its source.
