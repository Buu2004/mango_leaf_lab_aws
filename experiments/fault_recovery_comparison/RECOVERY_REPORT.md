# Mango Leaf Lab — Fault Recovery Experiment

## 1. Research objective and hypothesis

The original objective was to evaluate whether the AWS SQS–Lambda inference pipeline could recover from temporary worker failures without losing prediction requests.

- **RQ1.** Does the system successfully recover from an injected temporary failure?
- **RQ2.** How many processing attempts are required?
- **RQ3.** How long does recovery take?
- **RQ4.** What happens when failures persist beyond the retry limit?

The hypothesis was that automatic retries would allow predictions with temporary failures to reach `COMPLETED`, whereas persistent failures would produce a `FAILED` record and send the message to the SQS dead-letter queue (DLQ). These were testable expectations under the lab configuration.

## 2. Architecture and recovery mechanism

```text
Primary       S3 → SQS → Worker Lambda → DynamoDB
                    └─ Receive limit exhausted → SQS DLQ

Alternative   S3 → Worker Lambda (async) → DynamoDB
                    └─ Retries exhausted → S3 on-failure destination
```

With SQS, a failed message becomes eligible for redelivery after the visibility timeout. Native Lambda schedules retries internally for asynchronous invocation errors. The **120 s execution timeout** limits one invocation. The **600 s DynamoDB lease** reserves a prediction for its claimant. Conditional claims and writes limit concurrent updates and protect completed results. A handled error can release its lease. A worker terminated by the runtime can leave the lease active. [SQS event-source configuration](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html) · [Native async retry behavior](https://docs.aws.amazon.com/lambda/latest/dg/invocation-async-error-handling.html)

AWS-managed services provide a regional infrastructure layer designed for availability across Availability Zones. This experiment exercised application behavior after worker errors. Physical Availability Zone failover was outside the test scope. [AWS Availability Zone isolation](https://docs.aws.amazon.com/whitepapers/latest/aws-fault-isolation-boundaries/availability-zones.html)

## 3. Methodology

Tests ran in a personal AWS lab. The injected exceptions were restricted to selected prediction IDs. Automatic retries required no manual reinvocation or image re-upload. A separate, explicitly labeled event replay tested duplicate delivery. The nominal configuration is below. [SQS configuration snapshot](../fault_recovery/results/baseline_verification.json) · [Comparative configuration snapshot](results/configuration_snapshots.json)

| Setting | Primary SQS | Native Lambda alternative |
|---|---|---|
| Region | Sydney, `ap-southeast-2` | Same |
| Model and runtime | EfficientNetB0 H5, TensorFlow/Keras, x86_64 | Same |
| Worker memory / execution timeout | 3,008 MiB / 120 s | Same |
| DynamoDB processing lease | 600 s | 600 s |
| Visibility / maximum receipts | 720 s / 5 total receives | N/A |
| Native async retry budget | N/A | 2 retries after initial invocation |
| Failure destination | SQS DLQ | S3 on-failure bucket |
| Input and workload | One prediction per F0–F3 scenario; five single-fault comparison samples | The repeated comparison reused the same image bytes as SQS and injected one failure per sample |

**Metrics.** Completion rate is completed predictions divided by submitted predictions. Attempts are observed worker processing or claimed attempts. Retry count is the number of redeliveries after the initial attempt. Recovery time runs from the first injected failure to the DynamoDB `completedAt`, using UTC. Retry waiting time runs from the first failure to the first retry start. End-to-end latency runs from the S3 event to DynamoDB completion when both timestamps exist. DLQ rate is the share of submitted predictions with an observed matching DLQ message. Time to `FAILED` is measured separately.

## 4. Primary SQS experiment

Each row represents one prediction. DLQ counts reflect observed deliveries.

| Scenario | Faults | Attempts / retries | Expected outcome | Observed outcome | Time | Completion | DLQ |
|---|---:|---:|---|---|---|---:|---:|
| F0 — Baseline | 0 | 1 / 0 | `COMPLETED` | `COMPLETED` | ~7.80 s from worker attempt to completion log | 1/1 | 0/1 observed |
| F1 — Transient | 1 | 2 / 1 | `COMPLETED` | `COMPLETED` | 724.89 s recovery | 1/1 | 0/1 observed |
| F2 — Repeated transient | 2 | 3 / 2 | `COMPLETED` | `COMPLETED` | 1,449.36 s recovery | 1/1 | 0/1 observed |
| F3 — Persistent | 5 | 5 / 4 | `FAILED` + DLQ | `FAILED` + matching DLQ message | 2,884.98 s to `FAILED` | 0/1 | 1/1 |

F0 has worker-log timing and lacks an end-to-end timestamp pair. F1 waited **720.44 s** for its first retry, consistent with the configured 720-second visibility timeout and the original experiment design. F3 reached `FAILED` after its fifth receive. The archived DLQ message matches its S3 object key. The timestamp of the later DLQ observation does not establish when the message arrived. [SQS results and evidence](../fault_recovery/report.md) · [UTC run CSV](../fault_recovery/results/recovery_runs.csv)

Two supplementary observations remain separate. A prediction recovered on receive **11** after **7,209.04 s** when the receive threshold was raised from 5 to 11 for ten injected faults. A naturally occurring timeout recovered on receive **3**, approximately **1,319 s after the timeout log**. The second delivery encountered an active processing lease. The natural timeout was uncontrolled and its reference timestamp has one-second precision. [Archived extended and timeout observations](../fault_recovery/report_extended_archive.md)

## 5. Additional Native Lambda comparison

| Metric | Native Lambda | SQS-based Lambda |
|---|---:|---:|
| Samples | 5 | 5 |
| Automatically recovered | 5/5 | 5/5 |
| Median recovery | **59.39 s** | **729.13 s** |
| Recovery range | 54.41–67.39 s | 712.07–749.44 s |
| Median retry wait | 59.17 s | 724.74 s |
| Recovered within 120 s | 5/5 | 0/5 |

The SQS median was **12.28×** the native median. Native Lambda reduced median recovery time by **91.86%** under these settings. The 120-second recovery target was added for this comparison. [Individual measurements](results/raw_results.csv) · [Aggregates](results/aggregated_results.csv)

The earlier native smoke cohort is separate. A0 completed on its first invocation. A1 recovered after one fault in **58.41 s**. A2 recovered after two faults in **195.64 s**. A3 failed after three invocations. DynamoDB recorded `FAILED` after **186.36 s**, and the S3 destination captured `RetriesExhausted`. [Native smoke report](../fault_recovery_native/REPORT.md) · [Smoke measurements](../fault_recovery_native/results.csv)

## 6. Hard timeout and duplicate delivery

**Hard timeout.** CloudWatch recorded a true 120-second timeout. Both retries reached the worker before the lease expired at 07:35:21 UTC. Only the first invocation acquired a claim. The retry logs show a JSON serialization error when the worker tried to log the DynamoDB `Decimal` lease value on the no-claim path. The evidence supports lease contention and separately identifies the logging error that made the retry invocations fail. It does not isolate the lease as the sole cause of retry exhaustion. The S3 destination captured three invocations with `RetriesExhausted`. DynamoDB remained `PROCESSING` during observation. [CloudWatch log archive](evidence/26120316487aeeb/cloudwatch-all.json) · [Hard-timeout summary](evidence/26120316487aeeb/A-HardTimeout/summary.json) · [S3 destination record](evidence/26120316487aeeb/A-HardTimeout/destination.json)

**Duplicate delivery.** The worker skipped a replay of the same S3 event after completion. The result fingerprint stayed unchanged, and one prediction record matched the object key. Concurrent delivery was unverified. [Result integrity evidence](evidence/26120316487aeeb/A-Duplicate/result-integrity.json) · [Replay summary](evidence/26120316487aeeb/A-Duplicate/summary.json)

## 7. Research findings

| Question | Finding and supporting result | Hypothesis |
|---|---|---|
| RQ1 · Can temporary faults recover? | SQS F1 and F2 returned `COMPLETED`. Both architectures recovered 5/5 repeated single-fault samples. [SQS CSV](../fault_recovery/results/recovery_runs.csv) · [Comparison CSV](results/aggregated_results.csv) | Supported |
| RQ2 · How many attempts? | F1 required two attempts and F2 required three. F3 exhausted its five receives. [SQS CSV](../fault_recovery/results/recovery_runs.csv) | Automatic retries observed |
| RQ3 · How long? | F1 recovered in 724.89 s and F2 in 1,449.36 s. Retry waits dominate the comparison medians. [SQS CSV](../fault_recovery/results/recovery_runs.csv) · [Measured comparison](results/raw_results.csv) | Recovery observed, with configuration-dependent latency |
| RQ4 · What happens beyond the limit? | F3 reached `FAILED` in 2,884.98 s and its message was found in the DLQ. Native A3 reached `FAILED`, while the hard timeout left `PROCESSING` despite S3 failure capture. [SQS evidence](../fault_recovery/report.md) · [Native smoke report](../fault_recovery_native/REPORT.md) · [Timeout evidence](evidence/26120316487aeeb/A-HardTimeout/summary.json) | Supported for the injected SQS persistent failure |

## 8. Architectural trade-offs

| Criterion | Native Lambda | SQS-based Lambda |
|---|---|---|
| Temporary faults | 5/5 recovered | 5/5 recovered |
| Recovery latency | 59.39 s median | 729.13 s median |
| Retry flexibility | Managed asynchronous scheduling, retry count and event age | Configurable visibility, receive threshold, retention and DLQ redrive |
| Queue management | Internal async queue | Explicit buffering, queue visibility and consumer concurrency controls |
| Persistent faults | S3 failure record. Prediction status depends on worker behavior | F3 recorded `FAILED` and reached the DLQ |
| Hard timeout | Controlled timeout exhausted retries and left `PROCESSING` | One naturally occurring timeout recovered on receive 3 under different conditions |
| Architecture complexity | Fewer queue resources | Dedicated queue, mapping and DLQ |
| User experience | All five comparison samples completed within the 180 s polling window proxy | No comparison sample met that window. Results can be checked later through History |

Native retry suits simpler workloads with a tight recovery target for transient exceptions. SQS remains useful when buffering, concurrency control, retention and redrive matter. The 180-second comparison uses S3-event-to-DynamoDB latency. Browser polling adds its own delay. The experiment provides no basis for claiming billing savings. [Comparative report](REPORT.md)

## 9. Limitations

The primary scenarios had one prediction each, and the repeated comparison had five per architecture. Injected exceptions, cold-start variability, a single image and the settings of the personal lab limit generalization. Hard-timeout recovery failed in the native run, concurrent duplicate delivery was unverified, and physical Availability Zone failover was outside scope. The results establish neither a production recovery SLA nor production reliability.

## 10. Conclusion

The original Member 1 objective was fulfilled within the tested SQS conditions. Temporary faults recovered automatically, and the persistent F3 fault produced a `FAILED` record and matching DLQ message. Native Lambda recovered substantially faster for the tested exceptions, while its hard-timeout failure exposed a gap between capturing an exhausted invocation and updating the prediction state. The two architectures offer different latency and queue-control trade-offs.
