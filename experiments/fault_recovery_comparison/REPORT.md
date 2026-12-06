# Phase 2 — Comparative Fault Recovery Validation

Run status **COMPLETE**.

## 1. Objective

Compare automatic recovery after one controlled worker exception without a manual retry or user re-upload. The primary target is completion within 120 seconds after the first injected fault. Run the true-timeout and controlled duplicate cases separately.

## 2. Architectures

```mermaid
flowchart LR
  SA[Private S3 intake A] --> LA[Lambda async worker]
  LA --> DA[DynamoDB A]
  LA --> FA[S3 on-failure destination]
  SB[Private S3 intake B] --> Q[SQS Standard]
  Q -->|Batch 1, concurrency at most 2| LB[Lambda worker]
  LB --> DB[DynamoDB B]
  Q --> DLQ[SQS dead-letter queue]
```

## 3. Controlled configuration

Same reference image digest, TensorFlow/Keras EfficientNetB0, H5 object fingerprint and image bytes. Both workers use x86_64, Sydney, 3,008 MiB and a 120-second timeout. Option A has two function-error retries and a 3,600-second maximum event age. Option B has 720-second visibility, five receives, batch size one and mapping concurrency two. Both retain the 600-second processing lease and token-guarded writes. Work proceeds in bounded waves with at most two active single-fault predictions per architecture and gates on both baselines. No inference traffic from the shared team environment is involved.

The previous smoke measurements were A 58.407968 s vs B 724.888733 s for one fault, and A 195.644472 s vs B 1,449.363366 s for two faults. These values are context and remain outside Phase 2 statistics.

## 4. Repeated single-fault results

| Option | Submitted | Completed / rate | Verified recovered / rate | Mean s | Median s | Min / max s | Sample SD s | ≤120 s % | Observed GB-s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 5/5 | 5 (100.000%) | 5 (100.000%) | 60.808 | 59.387 | 54.410 / 67.389 | 5.123 | 100.000 | 3.930 |
| B | 5/5 | 5 (100.000%) | 5 (100.000%) | 728.287 | 729.132 | 712.066 / 749.436 | 13.754 | 0.000 | 247.393 |

Recovery time is DynamoDB completion minus the first fault timestamp. Retry waiting and reprocessing time are recorded separately. Rates use submitted predictions for completion and observed intentionally failed predictions for recovery and the target. Raw rows retain unsubmitted, failed and incomplete cases. Sample standard deviation requires at least two verified measurements.

| Case | Stage | DynamoDB | Recovery s | Finding |
|---|---|---|---:|---|
| A-Baseline | VERIFIED | COMPLETED | Unavailable | VERIFIED |
| B-Baseline | VERIFIED | COMPLETED | Unavailable | VERIFIED |
| A1-R01 | VERIFIED | COMPLETED | 59.387 | VERIFIED |
| B1-R01 | VERIFIED | COMPLETED | 729.204 | VERIFIED |
| A1-R02 | VERIFIED | COMPLETED | 54.410 | VERIFIED |
| B1-R02 | VERIFIED | COMPLETED | 749.436 | VERIFIED |
| A1-R03 | VERIFIED | COMPLETED | 67.389 | VERIFIED |
| B1-R03 | VERIFIED | COMPLETED | 729.132 | VERIFIED |
| A1-R04 | VERIFIED | COMPLETED | 64.425 | VERIFIED |
| B1-R04 | VERIFIED | COMPLETED | 712.066 | VERIFIED |
| A1-R05 | VERIFIED | COMPLETED | 58.431 | VERIFIED |
| B1-R05 | VERIFIED | COMPLETED | 721.599 | VERIFIED |
| A-HardTimeout | FINDING | PROCESSING | Unavailable | TIMEOUT_FAILURE_CAPTURED |
| A-Duplicate | FINDING | COMPLETED | Unavailable | DUPLICATE_POST_COMPLETION_ONLY |

## 5. Hard-timeout finding

**TIMEOUT_FAILURE_CAPTURED**. Platform timeout observed: True. Same-request retries acknowledged while the lease was active: 0. Final DynamoDB status: PROCESSING. Failure destination evidence: aws/lambda/async/mango-fr-phat-cmp-26120316487aeeb-a/2026/12/06/2026-12-06T07.30.42-7a303e22-7402-4d2b-957e-38992f4d9d33.

An abruptly terminated worker cannot execute its lease-release code. The same async request can be acknowledged when a retry sees a still-active lease. In that case the platform may have no further function-error retry to schedule and no exhausted-retry destination record. The runner observes through lease expiry before classifying this outcome. A future separate experiment can test a shorter, bounded lease or deliberately returning an error for a lease collision, with persistence and redrive policy reviewed together.

## 6. Controlled duplicate finding

**DUPLICATE_POST_COMPLETION_ONLY**. Recognized duplicate skips: 1. Replay observed during a live claim: False. Replays use the same recorded S3 event in a labelled synthetic envelope. A delayed replay that arrives after completion cannot establish concurrent protection on AWS, even when it shows post-completion idempotency. The collector checks one successful claim and the terminal record rather than treating identical output labels as proof.

## 7. Latency and worker usage

Median absolute difference in seconds **669.745**, speedup B/A **12.278**, reduction **91.855%** when both medians exist. The 180-second comparison uses event-to-DynamoDB E2E and excludes initial browser work and the next polling tick. No frontend configuration changes are part of this test.

Each completed CloudWatch REPORT contributes billed duration × 3,008 / 1,024 to observed GB-seconds after converting to seconds. Matched usage is distinct from this planning budget and from AWS account charges or credits. No account bill has been attributed.

## 8. Limitations

Five samples per architecture are a small comparison and do not support a production reliability claim or tail percentile estimates. Lambda temperature is classified as cold when an Init Duration is reported, warm when a preceding successful handler on the same execution stream is observed with no intervening reset evidence, and unknown otherwise. The classification is observational. Timing reflects this AWS region, queue settings, selected image and periods of local observation. Reported concurrency does not exercise or measure physical Availability Zone failover.

## 9. Architectural trade-offs

Native async retry removes the external queue from the path and exposes an async failure destination. SQS adds visibility, DLQ/redrive and explicit queue state that can be monitored. Mapping concurrency and delivery bounds differ by design. A valid timed-out invocation followed by a lease-blocked acknowledgement indicates a correctness limitation independent of single-fault latency gains.

## 10. Recommendation

CONDITIONAL GO for short recoverable exceptions. Validate hard-timeout handling, concurrent delivery and production load before replacing SQS.

## Evidence

See results/raw_results.csv, results/invocations.csv, results/aggregated_results.csv, results/architecture_comparison.csv, results/configuration_snapshots.json and figures/. Raw evidence stays under evidence/ for each run; sensitive IDs and S3 event details should be redacted before sharing. No measured value is imputed for a missing or incomplete observation.
