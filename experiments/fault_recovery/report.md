# Mango Leaf Lab — SQS Fault Recovery Results

This companion report documents the primary SQS experiment. The [final recovery report](../fault_recovery_comparison/RECOVERY_REPORT.md) answers the four Member 1 research questions and compares SQS with native Lambda. Tests ran in the personal AWS Sydney lab.

## Results

| Scenario | Injected faults | Attempts / retries | Observed result | Time | Completion | DLQ observed |
|---|---:|---:|---|---|---|---:|
| F0 · Baseline | 0 | 1 / 0 | COMPLETED | ~7.80 s from first attempt to the completion log | 1/1 | 0/1 |
| F1 · Transient | 1 | 2 / 1 | COMPLETED | 724.89 s recovery | 1/1 | 0/1 |
| F2 · Repeated transient | 2 | 3 / 2 | COMPLETED | 1,449.36 s recovery | 1/1 | 0/1 |
| F3 · Persistent | 5 | 5 / 4 | FAILED and matching DLQ message | 2,884.98 s to FAILED | 0/1 | 1/1 |

The original configuration used 720 s SQS visibility, five total receives, 3,008 MiB worker memory, a 120 s Lambda timeout and a 600 s DynamoDB lease. F1 waited 720.44 s for its first retry, consistent with the configured visibility timeout. Recovery time uses the first injected failure and DynamoDB completion timestamp in UTC. F0 has a worker completion log and lacks a separate archived DynamoDB record. The F3 DLQ body matches the prediction's S3 key. The time the collector saw it does not establish when SQS moved the message. [UTC results](results/recovery_runs.csv) · [Configuration snapshot](results/baseline_verification.json)

The separate ten-fault run recovered after 7,209.04 s on receive 11 with the threshold temporarily raised from 5 to 11. The naturally occurring timeout recovered on receive 3 approximately 1,319 s after the timeout log. The second receive occurred before lease expiry and failed to claim the prediction. These observations are separate from F0–F3. [Extended report archive](report_extended_archive.md) · [Extended attempt log CSV](results/ten_fault_attempts.csv)

## Evidence index

Raw evidence paths refer to the local lab archive.

| Evidence | Source |
|---|---|
| F0 completion and natural timeout | [Worker logs](../../lab-private/timeout-recovery-5801207e/worker-logs.txt) · [Timeout DynamoDB record](../../lab-private/timeout-recovery-5801207e/final-record.json) |
| F1 injection, retry and result | [Worker logs](../../lab-private/F1-a0e65fc0/worker-logs.json) · [DynamoDB record](../../lab-private/F1-a0e65fc0/final-record.json) |
| F2 two faults then recovery | [Worker logs](../../lab-private/f2-f3-recovery/20261130T132700Z-F2-b5b8bec9/worker-logs.json) · [DynamoDB record](../../lab-private/f2-f3-recovery/20261130T132700Z-F2-b5b8bec9/prediction.json) |
| F3 persistent failure and DLQ | [Worker logs](../../lab-private/f2-f3-recovery/20261130T162039Z-F3-aa4b4830/worker-logs.json) · [DynamoDB record](../../lab-private/f2-f3-recovery/20261130T162039Z-F3-aa4b4830/prediction.json) · [DLQ observation](../../lab-private/f2-f3-recovery/20261130T162039Z-F3-aa4b4830/dlq-observation-1796203193983.json) |
| Configuration restoration | [Baseline snapshot](results/baseline_verification.json) · [F2 restore state](../../lab-private/f2-f3-recovery/20261130T132700Z-F2-b5b8bec9/state.json) · [F3 restore state](../../lab-private/f2-f3-recovery/20261130T162039Z-F3-aa4b4830/state.json) |
| Native and comparison data | [Native smoke CSV](../fault_recovery_native/results.csv) · [Repeated comparison CSV](../fault_recovery_comparison/results/raw_results.csv) |
| Reproduction and validation | [Original lab instructions](README.md) · [Artifact generator](scripts/build_final_artifacts.py) · [Offline unit-test results](results/local_validation.txt) |

Regenerate the consolidated CSV and presentation figures from the archived evidence with Python 3 and Matplotlib. From the repository root, run:

```sh
python3 experiments/fault_recovery/scripts/build_final_artifacts.py
```

[Recovery timeline](figures/recovery_timeline.png) · [Completion rate](figures/completion_rate.png) · [Retries versus outcome time](figures/retry_vs_recovery.png) · [Native vs. SQS medians](figures/native_vs_sqs_median_recovery.png) · [Architecture comparison](figures/architecture_comparison.png)
