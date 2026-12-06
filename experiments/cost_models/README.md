# Member 3 — AWS Cost and AI Model Comparison

**Owner:** Team Member 3  
**Focus:** Cloud costs, serverless versus EC2, AI model performance, and cost–accuracy–compute trade-offs.

[Main Repository](https://github.com/Buu2004/mango_leaf_lab_aws) | [Live Website](https://d15q1s5d81kerr.cloudfront.net/)

## Results (Member 3)

| | Report | Talking points | Figures | Reproduce |
|---|---|---|---|---|
| Part A: AWS cost | [report.md](report.md) | [presentation_notes_partA.md](presentation_notes_partA.md) | [figures/](figures/) | `python -I scripts/cost_model.py experiments/cost_models` then `scripts/make_figures.py` |
| Part B: model comparison | [partB/report_partB.md](partB/report_partB.md) | [partB/presentation_notes_partB.md](partB/presentation_notes_partB.md) | [partB/figures/](partB/figures/) | Kaggle notebook [partB/mango_model_comparison.ipynb](partB/mango_model_comparison.ipynb), steps in [partB/kaggle_run_guide.md](partB/kaggle_run_guide.md) |

Model weights are not committed; see [models/MANIFEST.md](models/MANIFEST.md).

## 1. Research Objective

Determine whether the Mango Leaf Lab serverless architecture is cost-effective for variable inference workloads and identify an AI model that offers a favorable balance of predictive quality, inference speed, and compute requirements.

This assignment contains **two connected analyses**:

- **Part A:** AWS infrastructure cost comparison.
- **Part B:** AI model performance and resource comparison.

The final output should combine both analyses to make an evidence-based deployment recommendation.

## 2. Research Questions

### Infrastructure cost

- RQ1: What are the actual AWS costs incurred during project development and experiments?
- RQ2: What is the estimated cost per 1,000 successful predictions?
- RQ3: What is the monthly idle cost of the serverless architecture?
- RQ4: At what workload volume, if any, does an EC2-based alternative become more cost-effective?

### AI model comparison

- RQ5: How do candidate architectures compare in accuracy and macro F1-score?
- RQ6: How do model size and memory consumption affect inference latency?
- RQ7: Does a smaller model offer lower inference cost while retaining acceptable accuracy?

### Hypotheses

Serverless inference should provide relatively low compute cost when idle and costs that grow with usage.

Smaller AI architectures may reduce inference resource requirements, but may trade off predictive performance.

These are research hypotheses. The results must be measured or calculated, not assumed.

## 3. Prepare Your Branch

```powershell
git clone https://github.com/Buu2004/mango_leaf_lab_aws.git
cd mango_leaf_lab_aws
git switch -c experiment/cost-models
```

Create:

```text
experiments/cost_models/
    README.md
    scripts/
    results/
    figures/
    models/
    report.md
```

Do not commit large trained weight files into the repository. Use external storage and provide a manifest describing the model artifacts.

## 4. Understand the Existing Architecture

Review:

- [`template.yaml`](../../template.yaml)
- [`infra/worker-runtime.yaml`](../../infra/worker-runtime.yaml)
- [`infra/worker-build.yaml`](../../infra/worker-build.yaml)
- [`infra/frontend-hosting.yaml`](../../infra/frontend-hosting.yaml)
- [`ml/model.py`](../../ml/model.py)
- [`backend/worker/inference.py`](../../backend/worker/inference.py)
- [`website/app.js`](../../website/app.js)

Important baseline properties:

| Parameter | Value |
|---|---|
| AWS Region | ap-southeast-2 |
| Inference model | EfficientNetB0 |
| Baseline Lambda memory | 3,008 MB |
| Lambda architecture | x86_64 |
| Lambda concurrency limit for SQS mapping | 2 |
| Inference invocation type | SQS-triggered |
| Storage | S3 and DynamoDB |
| Website | CloudFront + private S3 |

The model weights are stored privately and are not part of the Git repository.

## 5. Part A — AWS Cost Analysis

### Step A1: Obtain actual AWS billing data

Ask the coordinator to export Cost Explorer data or provide a read-only billing identity with appropriate permissions.

Open:

https://console.aws.amazon.com/costmanagement/home

Navigate to:

**Cost Explorer → Cost and Usage**

Use the experiment's actual date range.

Recommended settings:

- Group by **Service**.
- Granularity: Daily.
- Metric: Unblended cost for an initial comparison.
- Export the results to CSV.
- Record the report generation time.

Cost Explorer data may be delayed or subsequently adjusted.

### Step A2: Include the relevant services

Review all services involved in the deployment.

| Service | Cost to investigate |
|---|---|
| Lambda | Compute and invocation requests |
| S3 | Storage, PUT/GET requests, data transfer |
| DynamoDB | Read/write requests and storage |
| SQS | Queue API requests |
| API Gateway | HTTP API requests |
| CloudWatch | Logs, metric queries, alarms, storage |
| CloudFront | Content delivery and requests |
| ECR | Container image storage |
| CodeBuild | Container builds |
| Cognito | Applicable user-based charges, if any |

Some services may show zero charges because of usage thresholds, allowances, or credits.

Do not omit a service solely because its observed invoice is zero.

Separate development/build costs from normal inference serving costs.

### Step A3: Distinguish three cost concepts

Report the following separately.

**Actual billed cost:** Charges reported by AWS for the observed period.

**Modeled usage cost:** What the same measured workload would cost at the selected published prices before credits or discounts.

**Out-of-pocket cost:** Charges remaining after applicable credits, allowances, or discounts.

A project with AWS credits can have low out-of-pocket costs even when it consumes billable resources.

Use the same currency, Region, and date for all pricing assumptions.

## 6. Calculate Lambda Cost per 1,000 Predictions

Collect Member 2's measured memory configurations and billed duration data.

For invocation \(i\):

\[
G_i =
\frac{M_i}{1024}
\times
\frac{t_i}{1000}
\]

where:

- \(M_i\) is allocated memory in MB.
- \(t_i\) is billed duration in milliseconds.
- \(G_i\) is GB-seconds.

For a batch of \(N\) successful predictions, calculate:

\[
\overline{G}_{\mathrm{prediction}} =
\frac{\sum_{\mathrm{all\ invocations}} G_i}
{N}
\]

Include invocations associated with retries and duplicates when they belong to the measured batch.

Estimate:

\[
C_{1000,\mathrm{Lambda}} =
1000 \cdot \overline{G}_{\mathrm{prediction}}
\cdot P_{\mathrm{GBs}}
+
N_{\mathrm{requests,1000}}P_{\mathrm{request}}
\]

Use the applicable AWS Lambda pricing tier, architecture, and Region.

Add the measured or estimated costs for other AWS services:

\[
C_{1000,\mathrm{total}} =
C_{1000,\mathrm{Lambda}}
+
C_{\mathrm{S3}}
+
C_{\mathrm{DynamoDB}}
+
C_{\mathrm{SQS}}
+
C_{\mathrm{API}}
+
C_{\mathrm{logging}}
+
C_{\mathrm{other}}
\]

Explain how fixed monthly costs are allocated, or report variable and fixed costs separately.

**Important:** Lambda requests and images are not necessarily one-to-one, because retries and duplicate event delivery can produce additional invocations.

Avoid extrapolating from an incomplete CloudWatch log sample.

## 7. Estimate Monthly Costs

Compare four workload scenarios:

| Scenario | Monthly predictions |
|---|---:|
| Idle | 0 |
| Small | 1,000 |
| Medium | 10,000 |
| Large | 100,000 |

Use:

\[
C_{\mathrm{month}}(N) =
C_{\mathrm{fixed}}
+
N \cdot C_{\mathrm{variable/prediction}}
\]

The fixed-cost term should include applicable storage, logs, container images, monitoring, and other retained infrastructure.

At zero predictions, Lambda inference compute should be near zero in an on-demand, non-provisioned configuration, but the **complete system's idle cost is not necessarily zero**.

A static website, container images, and stored records may continue to incur charges.

Record assumptions for:

- Typical image size.
- S3 upload retention.
- Average predictions per user.
- CloudFront traffic.
- Log retention.
- Retry frequency.
- Model storage size.

## 8. Compare Lambda Versus EC2/NAT

Use the official AWS Pricing Calculator:

https://calculator.aws/

### Architecture A — Existing serverless system

CloudFront, API Gateway, S3, DynamoDB, SQS, and Lambda.

Most inference compute is paid on demand.

### Architecture B — EC2 without a NAT gateway

A continuously running EC2 instance provides model inference.

Use a configuration with sufficient CPU and RAM to run the model successfully.

Include:

- EC2 instance hours.
- EBS storage.
- Required network transfer.
- Logging and supporting services.
- Any additional API or load-balancing infrastructure included in the proposed architecture.

### Architecture C — EC2 with NAT gateway

A private-subnet EC2 design requiring NAT access.

Include all Architecture B costs, plus:

- NAT gateway hourly charges.
- NAT data processing.
- Relevant data transfer and networking charges.

A NAT gateway is not universally required for EC2. It is one architectural option.

Use the same regional price assumptions and monthly operating period, approximately 730 hours for a continuously running instance.

### Important fairness rule

Compare architectures providing comparable service functionality and capacity.

Do not compare the complete serverless application against only an EC2 instance price while ignoring equivalent storage, authentication, networking, or operational components.

If the alternatives are simplified, document precisely what is excluded.

### Monthly cost scenarios

Calculate costs for:

```text
0 predictions/month
1,000 predictions/month
10,000 predictions/month
100,000 predictions/month
```

If a serverless and EC2 monthly cost curve intersects, calculate the break-even prediction volume.

If no intersection occurs in the evaluated range, state that explicitly.

## 9. Part B — AI Model Comparison

### Step B1: Establish the baseline

The existing model is EfficientNetB0.

Review:

```text
ml/model.py
ml/predict.py
backend/worker/inference.py
```

Baseline input:

```text
224 × 224 × 3 RGB image
```

Baseline output:

```text
Eight disease classes
```

The classification categories are:

1. Anthracnose
2. Bacterial Canker
3. Cutting Weevil
4. Die Back
5. Gall Midge
6. Healthy
7. Powdery Mildew
8. Sooty Mould

The current model contains an EfficientNetB0 backbone and a custom eight-class classification head.

The existing weights are available through the project coordinator, not through GitHub.

### Step B2: Choose candidate models

Recommended starting comparison:

| Model | Role |
|---|---|
| EfficientNetB0 | Deployed baseline |
| MobileNetV2 | Lightweight CNN alternative |
| MobileNetV3Small | Smaller mobile-oriented alternative |

These are proposed architectures, not currently verified trained alternatives in the repository.

If time is limited, begin by comparing EfficientNetB0 with one properly trained alternative.

### Step B3: Prepare a fair evaluation

Use a single agreed dataset.

Requirements:

- Same eight class labels and output order.
- Same fixed training/validation/test split.
- Same final test images.
- Same input spatial resolution when feasible.
- Comparable training procedures and reported hyperparameters.
- Fixed random seeds.
- Explicit documentation of pretrained initialization.
- No test-set tuning.

If the dataset includes multiple images of the same leaf or tree, prevent those related images from leaking across training and testing splits where the metadata permits.

Record class distributions and verify that all eight classes are represented.

**Model preprocessing must remain architecture-specific and correct.**

EfficientNetB0 in this repository receives RGB pixel values in the range expected by its Keras implementation. Other architectures may require their own preprocessing transforms.

Do not divide all models' inputs by 255 indiscriminately.

### Step B4: Train and evaluate alternatives

If trained alternative weights do not exist, they must be trained before making accuracy claims.

For each model:

1. Build the architecture.
2. Attach an eight-class classification head.
3. Train on the agreed training split.
4. Select checkpoints using validation data.
5. Evaluate once on the held-out test split.
6. Record the model artifact version.
7. Measure inference resource usage.

Use the same training hardware or document differences.

Training may be performed locally or on an approved external compute service. Training costs should be reported separately from inference costs.

Do not deploy experimental model images into the shared production Lambda without coordinator approval.

## 10. Model Quality Metrics

Calculate:

### Accuracy

\[
\mathrm{Accuracy} =
\frac{N_{\mathrm{correct}}}{N_{\mathrm{test}}}
\]

### Per-class precision

\[
P_k =
\frac{TP_k}{TP_k+FP_k}
\]

### Per-class recall

\[
R_k =
\frac{TP_k}{TP_k+FN_k}
\]

### Macro F1-score

\[
F1_{\mathrm{macro}} =
\frac{1}{K}
\sum_{k=1}^{K}
\frac{2P_kR_k}{P_k+R_k}
\]

where \(K=8\).

Also calculate:

- Confusion matrix.
- Per-class F1-score.
- Model parameter count.
- Serialized model size.
- Mean and p95 inference latency.
- Peak memory use.
- Throughput where measured.

Macro F1 is particularly helpful when the evaluation set is imbalanced.

Include confidence intervals or variation over repeated runs when feasible.

## 11. Compute Resource Comparison

Benchmark each candidate on a documented environment.

Record:

```text
Model name:
Model revision:
Framework version:
CPU model:
RAM:
GPU, if present:
Batch size:
Input resolution:
Warm-up iterations:
Measured iterations:
```

Do not include model loading in the steady-state inference latency unless explicitly measuring end-to-end initialization.

Record both:

- Model-load/initialization time.
- Warm forward-pass latency.

For fair comparison, use the same hardware and number of test iterations.

### AWS deployment comparison

If an alternative model is deployed to Lambda during an approved test window, measure its real Lambda billed duration and memory usage.

Otherwise, identify its cost as an **estimate**, not a measured AWS Lambda cost.

A local CPU benchmark alone does not establish AWS Lambda runtime cost.

## 12. Combine Accuracy, Performance, and Cost

The final comparison table should look like:

| Model | Accuracy | Macro F1 | Model MB | Latency ms | Peak RAM MB | Estimated cost/1k |
|---|---:|---:|---:|---:|---:|---:|
| EfficientNetB0 | TBD | TBD | TBD | TBD | TBD | TBD |
| MobileNetV2 | TBD | TBD | TBD | TBD | TBD | TBD |
| MobileNetV3Small | TBD | TBD | TBD | TBD | TBD | TBD |

Replace `TBD` with measurements or justified estimates.

For the final recommendation, establish explicit constraints, for example:

```text
Macro F1 >= team-approved threshold
Latency <= team-approved target
Successful inference at selected memory setting
Minimum estimated cost among feasible candidates
```

Thresholds must be agreed upon before making the recommendation.

There may be no single model that is best in every dimension. Identify the Pareto trade-offs.

## 13. Results Files

Store:

```text
results/
    aws_cost_explorer.csv
    serverless_cost_model.csv
    ec2_cost_model.csv
    model_comparison.csv
    model_inference_runs.csv
    pricing_assumptions.md
    dataset_manifest.md
```

Suggested fields for `model_comparison.csv`:

```csv
model,revision,test_samples,accuracy,macro_f1,parameters,model_size_mb,latency_p50_ms,latency_p95_ms,peak_memory_mb,cost_per_1000_usd,cost_source
```

For `pricing_assumptions.md`, record the AWS price URLs, Region, currency, retrieval date, and all architectural assumptions.

Do not use actual account credits as the basis for claiming that a service has zero underlying cost.

## 14. Required Figures

Produce at least five figures:

1. Monthly cost versus prediction volume.
2. AWS service cost breakdown.
3. Serverless versus EC2/NAT comparison.
4. AI model accuracy versus inference latency.
5. AI model macro F1 versus estimated inference cost.

A sixth useful figure is model size versus peak memory.

Every graph must identify whether the inputs are measured, estimated, or mixed.

## 15. Coordination with Member 2

Member 2 provides:

- Lambda memory configurations.
- Billed duration measurements.
- Successful image counts.
- Retry/invocation information.
- Memory usage.
- Cold/warm execution information.

Use those measurements in the cost model.

Do not independently modify the shared Lambda while Member 2 is benchmarking.

Member 3 can complete Cost Explorer analysis, EC2/NAT estimates, model training, and local model benchmarks while waiting for Member 2's AWS results.

## 16. Deliverables

Submit:

```text
experiments/cost_models/
    README.md
    scripts/
    results/
    figures/
        monthly_cost.png
        service_breakdown.png
        serverless_vs_ec2.png
        accuracy_vs_latency.png
        accuracy_vs_cost.png
    report.md
```

### Required report contents

**Part A — Cloud Cost**

- Actual AWS billing data.
- Usage-based cost model.
- Monthly idle cost.
- Monthly workload scenarios.
- EC2/NAT architecture assumptions.
- Break-even analysis.
- Limitations.

**Part B — AI Model Comparison**

- Dataset and preprocessing.
- Candidate model descriptions.
- Training protocol.
- Classification results.
- Resource and latency benchmarks.
- Cost estimates.
- Recommended model.

### Acceptance Criteria

- Actual Cost Explorer values and hypothetical prices are clearly separated.
- All modeled prices use the correct Region and architecture.
- Zero-usage cost is calculated.
- EC2/NAT costs include necessary supporting infrastructure.
- At least two trained models are evaluated for accuracy if model comparison is claimed.
- Alternative model benchmarks specify their hardware.
- Every figure can be reproduced.
- The final recommendation explains the accuracy–cost–compute trade-off.

## 17. References

- [AWS Cost Explorer](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-what-is.html)
- [AWS Pricing Calculator](https://calculator.aws/)
- [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/)
- [Amazon EC2 pricing](https://aws.amazon.com/ec2/pricing/)
- [Amazon VPC pricing](https://aws.amazon.com/vpc/pricing/)
- [EfficientNet](https://arxiv.org/abs/1905.11946)
- [MobileNetV2](https://arxiv.org/abs/1801.04381)
- [MobileNetV3](https://arxiv.org/abs/1905.02244)
