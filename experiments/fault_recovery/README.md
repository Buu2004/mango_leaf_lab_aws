# Member 1 — Fault Recovery and Reliability Evaluation

**Final results** are in the [English recovery report](../fault_recovery_comparison/RECOVERY_REPORT.md) and the [SQS F0–F3 companion report](report.md). The [extended run archive](report_extended_archive.md) preserves the earlier ten-fault experiment.

**Owner:** Team Member 1  
**Focus:** Automatic retries, fault tolerance, recovery time, and dead-letter handling.

**Dựng một AWS lab riêng từ đầu:** [Hướng dẫn tiếng Việt](AWS_SETUP_VI.md).
Đã có file `model_mango_disease.h5`: xem [checklist những việc cần làm](BAT_DAU_TU_DAY_VI.md).
Hướng dẫn này dùng tên tài nguyên riêng, build image thử nghiệm và chạy F0–F3.
Worker local đã có cơ chế fault injection mặc định tắt; không suy ra image đang chạy trên AWS đã được cập nhật.

[Main Repository](https://github.com/Buu2004/mango_leaf_lab_aws) | [Live Website](https://d15q1s5d81kerr.cloudfront.net/)

## 1. Research Objective

Evaluate whether the existing AWS SQS–Lambda inference pipeline can recover from temporary failures without losing prediction requests.

### Research questions

- RQ1: Does the system successfully recover from an injected temporary failure?
- RQ2: How many processing attempts are required?
- RQ3: How long does recovery take?
- RQ4: What happens when failures persist beyond the retry limit?

### Hypothesis

Temporary failures should be retried automatically, allowing the prediction to reach `COMPLETED`. Persistent failures should ultimately produce a `FAILED` prediction record and move the associated message to the dead-letter queue.

These are hypotheses to test, not guaranteed outcomes.

## 2. Understand the Existing System

Start by studying:

- [`backend/worker/handler.py`](../../backend/worker/handler.py)
- [`infra/worker-runtime.yaml`](../../infra/worker-runtime.yaml)
- [`template.yaml`](../../template.yaml)
- [`tests/test_worker.py`](../../tests/test_worker.py)
- [`tests/test_worker_recovery.py`](../../tests/test_worker_recovery.py)
- [`tests/test_worker_validation.py`](../../tests/test_worker_validation.py)

### Current retry behavior

The worker receives S3 object-created events through SQS.

It uses DynamoDB to claim prediction records with a processing token and lease.

After successful inference, it updates the record to `COMPLETED`.

When processing fails inside the inference error-handling path, it updates the record to `RETRYING` or `FAILED` and returns the SQS message ID in `batchItemFailures`.

The Lambda event-source mapping enables `ReportBatchItemFailures`.

Current reference settings:

| Property | Value |
|---|---|
| Visibility timeout | 720 seconds |
| Maximum receive count | 5 |
| Lambda timeout | 120 seconds |
| SQS batch size | 1 |
| Maximum concurrency | 2 |
| Processing lease | 600 seconds |
| SQS retention | 4 days |

A failed message becomes eligible for redelivery after its visibility timeout. Actual redelivery timing is not guaranteed.

**Important:** A handled SQS item failure may not increment Lambda's standard `Errors` metric. Use worker logs, SQS receive counts, DynamoDB states, and DLQ metrics as evidence.

## 3. Prepare Your Branch

Clone the repository:

```powershell
git clone https://github.com/Buu2004/mango_leaf_lab_aws.git
cd mango_leaf_lab_aws
git switch -c experiment/fault-recovery
```

Work primarily in:

```text
experiments/fault_recovery/
    README.md
    scripts/
    results/
    figures/
    report.md
```

Create the directories if missing.

Do not push experiment code to `main` directly.

## 4. Phase A — Local Fault Simulation

Start with deterministic unit tests. This phase does not require AWS access.

Use a compatible Python environment containing the worker's Python dependencies.

Run:

```powershell
python -m unittest discover -s tests -v
```

If imports fail, install the necessary dependencies from the worker requirements in a suitable environment. Do not change TensorFlow versions without documenting the change.

Existing tests already cover:

- Successful inference.
- Retryable inference failure.
- Final failure at the maximum receive count.
- Partial batch failure reporting.
- Duplicate completed predictions.
- Processing lease recovery.

### Additional fault-injection unit tests

The local source now includes these cases in `tests/test_worker_fault_injection.py`.
For control-flow testing without installing TensorFlow, run
`python experiments/fault_recovery/scripts/run_unit_tests.py` with boto3 installed.
This runner mocks the ML boundary and does not validate actual model inference.

Create `experiments/fault_recovery/scripts/` test utilities or add new tests under `tests/`.

Include tests for:

1. First attempt fails; second attempt completes.
2. First two attempts fail; third attempt completes.
3. All allowed attempts fail; the last state is `FAILED`.
4. A duplicate message for a completed prediction does not rerun inference.
5. Only the selected test prediction receives an injected failure.

Mock AWS clients and TensorFlow inference; unit tests must not access live production resources.

Save a short test summary with passing counts and command output.

## 5. Phase B — Design Controlled Fault Injection

The current deployed worker does not expose a production fault-injection switch.

The local worker now includes a **test-only mechanism** using the environment variables below.
Build and deploy that source into an isolated lab to use it; this does not update the shared deployed image.

The mechanism must be:

- Disabled by default.
- Restricted to explicitly approved prediction IDs.
- Deterministic by SQS receive count.
- Logged with UTC timestamps.
- Unable to affect unrelated predictions.
- Removed or disabled after experimentation.

Suggested environment variables:

```text
MANGO_FAULT_TEST_ENABLED=0
MANGO_FAULT_TEST_PREDICTION_IDS=
MANGO_FAULT_TEST_FAIL_ATTEMPTS=0
```

Suggested helper:

```python
def should_fail_for_test(prediction_id, receive_count):
    import os

    if os.getenv("MANGO_FAULT_TEST_ENABLED") != "1":
        return False

    allowed = {
        item.strip()
        for item in os.getenv(
            "MANGO_FAULT_TEST_PREDICTION_IDS", ""
        ).split(",")
        if item.strip()
    }

    fail_attempts = int(
        os.getenv("MANGO_FAULT_TEST_FAIL_ATTEMPTS", "0")
    )

    return (
        prediction_id in allowed
        and receive_count <= fail_attempts
    )
```

Apply the check in `process_upload()` **inside its existing `try` block after `claim_prediction()` succeeds and before actual inference**.

For an approved test image:

```python
if should_fail_for_test(prediction_id, receive_count):
    logger.warning(
        "FAULT_TEST prediction=%s receive_count=%s",
        prediction_id,
        receive_count,
    )
    raise RuntimeError("InjectedTransientFailure")
```

This ensures the deliberate exception uses the existing retry/error-handling path.

Do not inject failures before the DynamoDB claim unless separately testing claim failures, because those failures follow a different code path.

Do not modify SQS messages manually or send fabricated events to the live queue.

## 6. Phase C — Live AWS Experiment

**Only run this phase during an approved AWS test window.**

The project coordinator owns live deployments and recovery.

The current inference image is built with CodeBuild and stored in ECR. The repository's `buildspec.yml` currently contains a fixed production image tag.

For live fault tests:

1. Submit your fault-injection code for coordinator review.
2. Build a separate experimental image with a unique tag.
3. Preserve the currently deployed image digest for rollback.
4. Deploy the test image only after the coordinator approves.
5. Keep the fault-injection flag disabled until the intended test case is ready.

Do not overwrite the existing `step8-6` image tag.

### Read-only environment checks

With your authorized AWS CLI profile:

```powershell
aws sts get-caller-identity --profile mango-leaf-lab
```

```powershell
aws lambda get-function-configuration --function-name mango-leaf-lab-worker --query "[MemorySize,Timeout,LastUpdateStatus]" --output table --region ap-southeast-2 --profile mango-leaf-lab
```

Get the SQS mapping:

```powershell
aws cloudformation describe-stack-resource --stack-name mango-leaf-lab-worker-runtime --logical-resource-id WorkerQueueMapping --query "StackResourceDetail.PhysicalResourceId" --output text --region ap-southeast-2 --profile mango-leaf-lab
```

The mapping should be disabled before setting up controlled test images.

### Creating a test request

1. Sign in to the public website.
2. Upload one small test image while the worker mapping is disabled.
3. Record the newly created prediction ID.
4. Verify the object exists in S3 and the DynamoDB record is `PENDING_UPLOAD`.
5. Have the coordinator allowlist that exact prediction ID.
6. Confirm the intended test image and configuration.
7. Enable processing through the coordinator.
8. Monitor the prediction until completion or the expected failure outcome.

Use new prediction IDs for every test. Do not reset completed records to force a retry.

## 7. Test Matrix

| Test | Injected failures | Expected outcome | Priority |
|---|---:|---|---|
| F0: Baseline | 0 | `COMPLETED` on normal processing | Required |
| F1: Transient | First attempt | `RETRYING` then `COMPLETED` | Required |
| F2: Repeated transient | First two attempts | Eventually `COMPLETED` | Recommended |
| F3: Persistent | All attempts | `FAILED` and DLQ arrival | Recommended |

Start with F0 and F1.

Because the queue visibility timeout is 720 seconds, real retries can take more than 12 minutes per retry cycle. F2 and F3 may require substantially longer monitoring.

If there is insufficient testing time, implement F2 and F3 as unit tests and clearly mark the live experiments as not performed.

**Do not shorten the shared queue visibility timeout without coordinator approval.**

## 8. Metrics and Calculations

Collect timestamps in UTC.

### Completion rate

\[
R_{\mathrm{completion}} =
\frac{N_{\mathrm{completed}}}{N_{\mathrm{submitted}}}
\times 100\%
\]

Calculate this separately for each failure scenario.

### Retry count

\[
N_{\mathrm{retries}} =
\max(0, N_{\mathrm{attempts}} - 1)
\]

### Recovery time

\[
T_{\mathrm{recovery}} =
t_{\mathrm{completed}} -
t_{\mathrm{first\ injected\ failure}}
\]

Also report total time from successful S3 upload to prediction completion when upload timestamps are available.

### DLQ rate

\[
R_{\mathrm{DLQ}} =
\frac{N_{\mathrm{messages\ sent\ to\ DLQ}}}
{N_{\mathrm{submitted}}}
\times 100\%
\]

### Important measurements

Record:

- Prediction ID.
- Experiment scenario.
- Injected failure count.
- Observed SQS receive count.
- Timestamp of each processing attempt.
- DynamoDB status after each attempt.
- Final prediction status.
- Recovery duration.
- Whether the message reached the DLQ.

Example `results/recovery_runs.csv`:

```csv
run_id,scenario,prediction_id,attempts,retries,first_failure_utc,completed_utc,recovery_seconds,final_status,dlq
F0-01,baseline,REDACTED,1,0,,,0,COMPLETED,false
```

The row above is an illustrative schema, not measured evidence. Replace it with actual data.

## 9. AWS Monitoring

Use CloudWatch Logs:

```text
/aws/lambda/mango-leaf-lab-worker
```

Useful Logs Insights query:

```sql
fields @timestamp, @message, @logStream
| filter @message like /FAULT_TEST|Failed to process|completed/
| sort @timestamp asc
| limit 200
```

Also inspect the SQS queue and DLQ's approximate message counts.

Use CloudWatch metrics and DynamoDB record transitions to cross-check the logs.

The worker's SQS partial-batch response means a test can cause retries without producing standard Lambda `Errors` metric increments.

## 10. Expected Figures

Produce at least:

1. **Recovery timeline:** Attempt 1 → retry interval → Attempt 2 → completion.
2. **Completion rate by scenario:** Baseline versus transient and persistent failures.
3. **Retry/recovery comparison:** Retry count versus recovery time.

Use measured timestamps, with error bars or ranges if repeated trials are available.

## 11. Cleanup and Rollback

The coordinator must verify:

- The original approved worker image digest is restored.
- All fault-injection environment settings are disabled or removed.
- Lambda memory and timeout match the shared baseline.
- The SQS event-source mapping is disabled.
- The queue and DLQ are inspected.
- Test-specific records and any unresolved messages are documented.

Do not purge the production SQS queue or DLQ merely to obtain empty metrics.

Do not modify unrelated DynamoDB records.

## 12. Required Deliverables

Submit:

```text
experiments/fault_recovery/
    README.md
    scripts/
    results/recovery_runs.csv
    figures/recovery_timeline.png
    figures/completion_rate.png
    report.md
```

`report.md` should contain:

- Objective and hypothesis.
- Explanation of the existing retry mechanism.
- Fault-injection design.
- Test setup and configuration.
- Results and calculations.
- Discussion of retry behavior and limitations.
- Conclusion.

### Acceptance Criteria

- All existing unit tests still pass.
- At least one baseline and one transient-failure experiment are documented.
- The retry mechanism is supported by evidence, not only expected statuses.
- Recovery time is measured with UTC timestamps.
- Any untested scenarios are identified.
- The live worker is restored after testing.
- The pull request includes reproducible instructions and figures.

## 13. References

- [AWS Lambda SQS error handling](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html)
- [Lambda with SQS](https://docs.aws.amazon.com/lambda/latest/dg/with-sqs.html)
- [Reporting SQS partial batch failures](https://docs.aws.amazon.com/lambda/latest/dg/example_serverless_SQS_Lambda_batch_item_failures_section.html)
- [Amazon SQS documentation](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/welcome.html)
