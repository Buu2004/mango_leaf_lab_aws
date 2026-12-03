# Lambda Memory Performance Experiment — Report

**Owner:** Member 2
**Status:** Draft — no measurements collected yet. Every `TBD` must be
replaced with a measured value or an explicitly labelled estimate.

## 1. Research questions and hypotheses

- RQ1: How does Lambda memory allocation affect inference latency?
- RQ2: What is the difference between cold-start and warm-start behavior?
- RQ3: Which configurations provide enough memory for reliable TensorFlow inference?
- RQ4: Which configuration provides the lowest cost while meeting the latency target?

**H1.** More memory gives proportionally more CPU, so handler latency should
fall as memory rises.

**H1a (refinement from the code).** The worker image pins TensorFlow and
OpenMP to one thread (`OMP_NUM_THREADS=1`, `TF_NUM_INTRAOP_THREADS=1`,
`TF_NUM_INTEROP_THREADS=1` in `backend/worker/Dockerfile`). Lambda reaches one
full vCPU at about 1,769 MB, so latency improvements are expected to flatten
above roughly that point, while GB-seconds keep rising with memory.

**H2.** A cold invocation is much slower than a warm one because it includes
platform init (importing TensorFlow) and, inside the handler, downloading and
loading the model weights (`get_model()` is lazy and cached).

**H3.** The smallest setting (512 MB) may fail from insufficient memory or
from exceeding the init phase limit.

## 2. Latency target (agreed before data collection)

| Item | Value | Agreed with / date |
|---|---|---|
| Warm handler latency target (p50 / p95) | TBD | TBD |
| Required completion rate | TBD | TBD |
| Minimum peak-memory headroom | TBD | TBD |

## 3. Configuration

### Controlled variables

| Property | Value |
|---|---|
| Function | `mango-leaf-lab-worker` |
| Region | ap-southeast-2 |
| Architecture | x86_64 |
| Timeout | 120 s |
| Worker image digest | TBD (from `results/configs/`) |
| Git commit | TBD |
| SQS batch size / max concurrency | 1 / 2 |
| Model | EfficientNetB0, 224 × 224 RGB, 8 classes |
| Threads | 1 (OMP / TF intra-op / inter-op) |

### Memory settings tested

| Run | Memory (MB) | UTC window | Smoke test | Notes |
|---|---:|---|---|---|
| P1 | 3,008 | TBD | TBD | |
| P2 | 2,048 | TBD | TBD | |
| P3 | 1,536 | TBD | TBD | |
| P4 | 1,024 | TBD | TBD | |
| P5 | 512 | TBD | TBD | |

## 4. Dataset and sample

- Images: 16 (2 per class, seed 42) drawn from the local 4,000-image, 8-class dataset; source and licence TBD
- Image properties: JPEG RGB, 240–320 px per side, 15–55 KB. Much smaller than typical phone photos, so decode/resize time is likely understated
- Dataset version: TBD (fingerprint from `make_manifest.py`)
- Manifest: `results/dataset_manifest.csv`
- Selection record: `results/evaluation_selection.csv`
- Per setting: 1 smoke-test image (`image_001`) + 16 fresh prediction requests (new prediction IDs every run)

## 5. Method

### Measurement sources

| Measure | Source |
|---|---|
| Handler duration, billed duration, max memory, init duration | Lambda `REPORT` lines (CloudWatch Logs Insights) |
| Invocation ↔ prediction mapping | Worker log line `Prediction <id> completed`, joined on request ID |
| Execution environment identity | CloudWatch log stream |
| End-to-end latency | DynamoDB `completedAt` − S3 object `LastModified` |
| Environment state before/after | `preflight.py` snapshots in `results/configs/` |

### Cold/warm classification

See `scripts/README.md`. An invocation is cold when the REPORT carries an
Init Duration, when it is the first invocation in a log stream created during
the run, or the first after a timeout/crash in that stream. Later invocations
in the same stream are warm. Anything else is `unknown` and reported separately.

### Cost metric

GB-seconds per successful prediction = Σ(memory/1024 × billed ms/1000) over all
invocations of the setting, including cold starts, retries and failures,
divided by completed predictions. Billed duration is taken from AWS, not
recomputed from handler duration.

## 6. Results

### Summary

TBD — insert `results/memory_summary.csv`.

### Figures

![Warm handler latency by memory](figures/latency_vs_memory.png)

![Cold vs warm](figures/cold_vs_warm.png)

![GB-seconds per successful prediction](figures/cost_vs_memory.png)

![Configured vs peak memory](figures/memory_utilization.png)

### Failures

TBD — settings that failed, the evidence (REPORT status, error type, init
report) and whether the failure was memory-related.

## 7. Recommendation

TBD. Apply the selection rule from the guide in order:

1. Completes the controlled workload.
2. Meets the agreed latency target.
3. Has sufficient peak-memory headroom.
4. Lowest GB-seconds per successful prediction among the remaining settings.

## 8. Limitations and possible bias

- 16 images per setting: p95 is close to the sample maximum and is a weak estimate.
- With maximum concurrency 2, each setting produces only about 2 cold starts.
- Model-loading time is estimated (cold − warm), not instrumented.
- S3 `LastModified` has one-second resolution, so end-to-end latency carries ±1 s error.
- Results reflect the single-threaded worker image. A multi-threaded build
  might benefit from larger memory settings; that is outside this experiment.
- Measurements come from one Region and one time window; Lambda performance
  can vary between executions.

## 9. Reproduction

See `scripts/README.md`. Every figure is generated by `scripts/make_figures.py`
from `results/performance_runs.csv` and `results/memory_summary.csv`.
