# Member 2 — AWS Lambda Performance Optimization

**Owner:** Team Member 2  
**Focus:** Memory allocation, cold/warm inference latency, initialization overhead, and execution efficiency.

[Main Repository](https://github.com/Buu2004/mango_leaf_lab_aws) | [Live Website](https://d15q1s5d81kerr.cloudfront.net/)

## 1. Research Objective

Determine the most appropriate AWS Lambda memory configuration for running the Mango Leaf Lab EfficientNetB0 inference model.

### Research questions

- RQ1: How does Lambda memory allocation affect inference latency?
- RQ2: What is the difference between cold-start and warm-start behavior?
- RQ3: Which configurations provide enough memory for reliable TensorFlow inference?
- RQ4: Which configuration provides the lowest cost while meeting a predefined latency target?

### Hypothesis

Allocating additional memory should generally improve inference performance because AWS Lambda allocates CPU resources in proportion to memory.

However, additional memory increases the GB-second rate of compute consumption. The fastest configuration may not be the cheapest.

The experiment must identify the best measured trade-off rather than assume higher memory is always better.

## 2. Reference System

Read:

- [`ml/model.py`](../../ml/model.py)
- [`ml/predict.py`](../../ml/predict.py)
- [`backend/worker/inference.py`](../../backend/worker/inference.py)
- [`backend/worker/handler.py`](../../backend/worker/handler.py)
- [`infra/worker-runtime.yaml`](../../infra/worker-runtime.yaml)
- [`scripts/test_batch.py`](../../scripts/test_batch.py)

### Current deployed baseline

| Property | Value |
|---|---|
| Function | `mango-leaf-lab-worker` |
| Model | EfficientNetB0 |
| Input | 224 × 224 RGB |
| Baseline memory | 3,008 MB |
| Function timeout | 120 seconds |
| Architecture | x86_64 |
| SQS batch size | 1 |
| Maximum SQS concurrency | 2 |
| AWS Region | ap-southeast-2 |

The reference implementation downloads model weights from private S3 storage and caches the loaded model within the Lambda execution environment.

**Important distinction:** The first prediction in an execution environment can incur model loading time inside the handler. This is not necessarily identical to Lambda's platform `Init Duration`.

## 3. Prepare Your Branch

```powershell
git clone https://github.com/Buu2004/mango_leaf_lab_aws.git
cd mango_leaf_lab_aws
git switch -c experiment/performance
```

Create:

```text
experiments/performance/
    README.md
    scripts/
    results/
    figures/
    report.md
```

Do not modify the shared worker without the coordinator's approval.

## 4. Experimental Variables

### Independent variable: Lambda memory

Test:

| Experiment | Memory |
|---|---:|
| P1 | 3,008 MB |
| P2 | 2,048 MB |
| P3 | 1,536 MB |
| P4 | 1,024 MB |
| P5 | 512 MB |

The descending order allows you to establish successful higher-memory baselines before testing configurations more likely to fail.

### Controlled variables

Keep the following constant:

- Model architecture and weights.
- Image dataset.
- Lambda architecture.
- Function timeout.
- Worker image digest.
- SQS batch size.
- Maximum concurrency.
- Inference preprocessing.
- AWS Region.

Every successful memory configuration should use the same image set.

Do not replace the model or change the inference algorithm during the memory sweep.

### Recommended sample size

For each memory setting:

1. Run one smoke-test image.
2. Continue only if the function completes successfully.
3. Run at least ten fresh prediction requests for an initial comparison.
4. Repeat more runs if time and AWS credits permit.

A single failed smoke test at 512 MB is useful evidence, but investigate whether the failure was actually memory-related.

Ten images provide a preliminary comparison, not a statistically strong estimate of p95 latency. Use larger samples or report the uncertainty clearly.

## 5. Define the Latency Target First

Agree with the coordinator on the primary service-level objective before collecting data.

Example:

```text
Warm handler latency target: <= 10 seconds
Successful completion rate: 100% for the controlled test set
```

The 10-second value is an example to be approved by the team, not an existing project requirement.

Also evaluate end-to-end latency separately, because SQS waiting time, Lambda initialization, model loading, and frontend polling all affect the user experience.

## 6. Prepare Test Images

Use an agreed representative image collection with fixed identifiers.

Recommended dataset organization outside Git:

```text
evaluation_images/
    image_001.jpg
    image_002.jpg
    ...
    image_010.jpg
```

Record image dimensions, file sizes, disease classes when known, and a dataset version or checksum manifest.

**Each run must create fresh prediction IDs.** The existing worker is intentionally idempotent and skips records that are already `COMPLETED`.

The public website can be used to create new prediction requests. Team members do not need to redeploy it.

## 7. Run an Authorized Memory Experiment

This phase uses the shared AWS Lambda function and requires an exclusive test window.

### Step 1 — Verify AWS access

```powershell
aws sts get-caller-identity --profile mango-leaf-lab
```

Use your own assigned AWS profile if it differs.

### Step 2 — Record the original configuration

```powershell
aws lambda get-function-configuration --function-name mango-leaf-lab-worker --query "[MemorySize,Timeout,LastUpdateStatus]" --output table --region ap-southeast-2 --profile mango-leaf-lab
```

Ask the coordinator to record the deployed image digest and mapping state as well.

### Step 3 — Check for competing experiments

Confirm:

- Member 1 has completed fault-recovery testing.
- Fault injection is disabled.
- The SQS mapping is disabled before configuration changes.
- No other teammate is uploading test images.
- The SQS queue has no unresolved experiment backlog.
- The Lambda worker image matches the approved baseline.

### Step 4 — Change Lambda memory

The coordinator may execute the following after verifying the shared environment:

```powershell
aws lambda update-function-configuration --function-name mango-leaf-lab-worker --memory-size 2048 --region ap-southeast-2 --profile mango-leaf-lab
```

Wait for completion:

```powershell
aws lambda wait function-updated --function-name mango-leaf-lab-worker --region ap-southeast-2 --profile mango-leaf-lab
```

Verify:

```powershell
aws lambda get-function-configuration --function-name mango-leaf-lab-worker --query "[MemorySize,Timeout,LastUpdateStatus]" --output table --region ap-southeast-2 --profile mango-leaf-lab
```

Repeat the procedure for each approved memory setting.

Direct updates to a CloudFormation-managed Lambda temporarily create configuration drift. Do not update the worker runtime CloudFormation stack during these experiments.

### Step 5 — Enable processing

During the assigned test window, the coordinator enables the SQS event-source mapping.

After the mapping reaches `Enabled`, upload the agreed images through the public website.

Record the experiment start and end timestamps in UTC.

### Step 6 — Capture prediction outcomes

For every image, record the newly generated prediction ID and final status.

Confirm that all intended records reach `COMPLETED`.

If the function fails or times out:

- Preserve the CloudWatch evidence.
- Do not upload more test images at that memory setting.
- Do not reset DynamoDB records.
- Notify the coordinator to inspect the SQS backlog and restore a safe configuration.

### Step 7 — Finish the test

The coordinator disables the mapping after all intended test requests have been accounted for.

Move to the next memory setting only after confirming that no previous test messages can contaminate the next run.

## 8. Collect CloudWatch Measurements

Open AWS Console:

**CloudWatch → Logs → Logs Insights**

Select:

```text
/aws/lambda/mango-leaf-lab-worker
```

Use a narrow time range covering only the current experiment.

### Query 1 — Individual execution reports

```sql
filter @type = "REPORT"
| fields @timestamp,
         @requestId,
         @duration,
         @billedDuration,
         @memorySize,
         @maxMemoryUsed,
         @initDuration
| sort @timestamp asc
```

Collect the report rows and check that their counts are consistent with Lambda `Invocations` metrics.

### Query 2 — Summary statistics

```sql
filter @type = "REPORT"
| stats
    count(*) as invocations,
    avg(@duration) as avgDurationMs,
    max(@duration) as maxDurationMs,
    avg(@billedDuration) as avgBilledMs,
    max(@maxMemoryUsed) as peakMemoryMB
```

The query reports Lambda execution-level measurements, not necessarily unique images. Retries and duplicate events can produce additional invocations.

CloudWatch logging and result availability may be delayed. Verify the number of records before calculating an average.

### Initialization telemetry

For cold starts, examine both `REPORT` records and relevant `INIT_REPORT` messages.

A successful initialization does not always emit a standalone `INIT_REPORT`. Suppressed initialization can also complicate interpretation.

Therefore:

- Do not label an invocation cold solely because it was first in a test.
- Identify initialization evidence from logs or telemetry.
- Keep unknown cases separate.
- Record the model-loading overhead as a separate issue when possible.

For a better distinction, a proposed code instrumentation task is to log timestamps around the worker's lazy `get_model()` call. Obtain coordinator approval before modifying the worker image.

## 9. Latency Definitions

Keep these measurements separate.

### Handler duration

Time spent executing the Lambda handler, excluding separately reported platform initialization.

### Initialization duration

Time spent initializing a Lambda execution environment, as reported by AWS telemetry.

### Model initialization or loading

Time required to download/load model weights and initialize TensorFlow inference inside the handler.

### End-to-end latency

\[
T_{\mathrm{end-to-end}} =
t_{\mathrm{completed}} -
t_{\mathrm{upload\ finished}}
\]

The upload-finished timestamp must be recorded explicitly if possible. DynamoDB `createdAt` is created before image upload and should not automatically be treated as upload completion time.

### Billing duration

Use Lambda `Billed Duration` or the appropriate AWS billing telemetry for the invocation.

Do not substitute total handler duration for exact billable duration.

## 10. Cost–Performance Calculation

The billable compute usage for an invocation is:

\[
G_i =
\frac{M_{\mathrm{MB}}}{1024}
\times
\frac{t_{\mathrm{billed,ms}}}{1000}
\]

where \(G_i\) is in GB-seconds.

The experiment should compare mean billable GB-seconds **per successful image**, including failed attempts and retries attributable to that image.

A function with fewer billed milliseconds but more memory may consume either fewer or more GB-seconds.

Record both latency and compute consumption.

## 11. Data Format

Save `results/performance_runs.csv` with fields such as:

```csv
run_id,memory_mb,git_sha,image_id,prediction_id,lambda_request_id,cold_classification,duration_ms,init_ms,billed_ms,max_memory_mb,status
```

One image may produce multiple Lambda invocations; preserve those as separate execution records and maintain a mapping between invocation IDs and prediction IDs where instrumented logs permit it.

Also create:

```text
results/memory_summary.csv
```

With columns:

```csv
memory_mb,n_images,n_invocations,n_completed,success_rate,mean_latency_ms,p50_ms,p95_ms,peak_memory_mb,gb_seconds_per_success
```

Use actual numeric measurements. Leave unknown values empty rather than inventing them.

## 12. Required Figures

Create at least four figures.

### Figure 1 — Memory versus handler latency

X-axis: Lambda memory in MB.

Y-axis: p50/p95 handler duration in milliseconds.

### Figure 2 — Cold versus warm duration

Compare explicitly classified cold and warm executions.

Show initialization and/or model-loading overhead separately where measured.

### Figure 3 — Memory versus compute cost

X-axis: Lambda memory.

Y-axis: GB-seconds per successful inference.

### Figure 4 — Memory utilization

Compare configured memory with maximum observed memory usage.

Highlight configurations with out-of-memory failures or timeouts.

## 13. Selecting the Optimal Memory

The recommended configuration must:

1. Successfully complete the controlled test workload.
2. Meet the agreed latency target.
3. Provide sufficient peak-memory headroom.
4. Minimize estimated cost per successful prediction among configurations that meet the requirements.

Do not automatically select 3,008 MB or 512 MB.

If multiple configurations satisfy the target and have similar cost, discuss reliability and cold-start behavior.

If a setting fails because of memory or timeout, report that failure as an experimental result.

## 14. Cleanup

At the end of the experiment:

1. Restore Lambda memory to 3,008 MB unless the coordinator has formally approved a new baseline.
2. Confirm the worker image remains unchanged.
3. Confirm the mapping is disabled.
4. Inspect the SQS and DLQ state.
5. Save the relevant CloudWatch exports.
6. Record the final AWS configuration.
7. Notify Member 3 that cost and performance measurements are ready.

Do not edit the main CloudFormation template merely to match an experimental memory setting.

## 15. Deliverables

Submit:

```text
experiments/performance/
    README.md
    scripts/
    results/performance_runs.csv
    results/memory_summary.csv
    figures/latency_vs_memory.png
    figures/cold_vs_warm.png
    figures/cost_vs_memory.png
    figures/memory_utilization.png
    report.md
```

### Report requirements

`report.md` must contain:

- Research questions and hypotheses.
- Memory configuration table.
- Dataset and sample descriptions.
- Cold/warm classification methodology.
- Raw and summarized results.
- Latency and cost figures.
- Recommended memory setting.
- Limitations and possible measurement bias.

### Acceptance Criteria

- At least three successful memory configurations are compared, if feasible.
- All five planned settings are attempted or omissions are justified.
- Measurements use the same dataset and model.
- Cold and warm measurements are not conflated.
- Every figure can be reproduced from a CSV file.
- The shared Lambda baseline is restored after testing.

## 16. References

- [Configure Lambda memory](https://docs.aws.amazon.com/lambda/latest/dg/configuration-memory.html)
- [Lambda execution environment lifecycle](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtime-environment.html)
- [Lambda CloudWatch logs](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-cloudwatchlogs-view.html)
- [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/)
