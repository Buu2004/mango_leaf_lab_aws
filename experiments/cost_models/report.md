# Member 3 — AWS Cost Analysis (Part A)

**Owner:** Member 3 (Henry)
**Status:** Part A complete with measured Lambda data and Member 2's Cost Explorer export; the coordinator account's export is optional. Part B (model comparison) is complete: see [partB/report_partB.md](partB/report_partB.md).
**Region / currency / prices:** `ap-southeast-2` (Sydney), USD, AWS on-demand list prices retrieved 2026-12-05 from the AWS Price List API (details in `results/pricing_assumptions.md`).

Every number is labelled as **measured** (from Member 2's Lambda runs), **list price** (published AWS price) or **estimated** (an assumption listed in section 9). All tables and figures are produced by `scripts/cost_model.py` and `scripts/make_figures.py` from Member 2's `memory_summary.csv` and `performance_runs.csv` (branch `experiment/performance`, commit `6df04a0`).

## 1. Summary

| Question | Answer |
|---|---|
| RQ1 Actual AWS cost | Member 2's account, 2026-12-03 to 12-05: **0.00 USD billed** (Cost Explorer). Modeled list-price cost of the 80 measured invocations: 179 GB-s ≈ 0.003 USD, covered by the always-free allowance. |
| RQ2 Cost per 1,000 predictions | Inference Lambda alone: **0.028 USD** at 1,024 MB, 0.067 USD at the 3,008 MB baseline (measured GB-s, 1 cold start in 8). Whole serverless system, variable part: **≈ 0.058 USD** per 1,000 at 1,024 MB (list price, no free tier). |
| RQ3 Idle monthly cost | **≈ 0.06 USD/month** (ECR image storage) with the SQS trigger disabled; **≈ 0.32 USD/month** if the SQS trigger is left enabled (idle queue polling, estimated). Lambda compute at idle is 0. |
| RQ4 When is EC2 cheaper? | Only above **≈ 1.57 million predictions per month** (≈ 36 per minute, around the clock) for EC2 t3.medium in a public subnet, ≈ 1.67 M for a Fargate container, ≈ 3.25 M for EC2 behind a NAT gateway with an S3 gateway endpoint, and **never** for EC2 behind a NAT gateway that downloads images through the NAT. No break-even inside the 0–100,000 range. |

**Conclusion.** For this project's workload (0–100,000 predictions per month) serverless Lambda is 7× to 140× cheaper than any always-on alternative, because an always-on server costs 44–87 USD per month even when nobody uses it. Reducing Lambda memory from 3,008 MB to 1,024 MB (Member 2's recommendation) cuts the inference cost by 58 % and moves the EC2 break-even from 0.66 M to 1.57 M predictions per month.

## 2. Architectures compared

The professor asked to compare Lambda, a container service and EC2. To keep the comparison fair, **only the inference worker changes**; the website (CloudFront + S3), Cognito, API Gateway + API Lambda, S3 uploads, SQS and DynamoDB are identical in every design.

| ID | Inference runs on | Always on? | Extra infrastructure |
|---|---|---|---|
| A1 | Lambda container image, 1,024 MB (recommended by Member 2) | no, pay per request | none |
| A2 | Lambda container image, 3,008 MB (repository baseline) | no | none |
| B | EC2 t3.medium (2 vCPU, 4 GiB) in a public subnet, polling SQS | yes, 730 h | 20 GB gp3 EBS, public IPv4 |
| C | Same EC2 in a private subnet | yes | + NAT gateway (730 h + 0.059 USD/GB processed), NAT Elastic IP |
| C2 | As C, plus a free S3 gateway endpoint | yes | images no longer pass through NAT |
| D | ECS Fargate task, 1 vCPU / 2 GB (the "container" option) | yes, 730 h | public IPv4 |

Why t3.medium: the model peaks at ~870 MB (Member 2), so 4 GiB leaves room for the OS and TensorFlow; the worker is single-threaded, so more vCPUs would not make one prediction faster. t3.small (2 GiB) is a cheaper sensitivity case (section 6). Why 1 vCPU for Fargate: Lambda reaches one full vCPU at 1,769 MB, and Member 2 showed the single-threaded model gains nothing beyond that.

Not included: a load balancer (not needed, because EC2/Fargate read from SQS instead of receiving HTTP traffic), auto scaling, high availability (a second instance would double B, C and D), and operations work (patching, monitoring).

## 3. Actual billed cost (RQ1)

### Member 2's account (performance experiment)

`results/aws_cost_explorer_member2.csv`: Cost Explorer export, daily, grouped by service, 2026-12-03 to 2026-12-05 (the account's deployment started 2026-12-03, so this covers its whole life). Exported 2026-12-05.

| Item | Value |
|---|---|
| Services listed | S3, CloudFormation, Glue, KMS, Lambda, Secrets Manager, API Gateway, Cognito, ECR, SNS, SQS, CloudWatch, CodeBuild, DynamoDB, Data Transfer |
| Total billed, whole period | **−0.0000000001 USD, i.e. 0.00 USD** |
| Non-zero lines | S3 +0.0000000032, Data Transfer −0.0000000032, DynamoDB −0.0000000001 (rounding-level entries) |
| Lambda | 0.00 USD |

**Interpretation.** The billed cost is zero, which agrees with the model: the 80 measured invocations used 179 GB-s (modeled 0.003 USD at list price), far inside the Lambda always-free allowance of 400,000 GB-s per month. CodeBuild, ECR and the other services also stayed inside their free allowances. A zero bill does **not** mean the resources are free in general (section 7): it means this usage was covered by free-tier allowances.

Caveats: Cost Explorer can lag up to 24 h, so the 2026-12-04 runs (P2–P5) may not be complete in this export, and 2026-12-05 is a partial day. Re-exporting after 2026-12-06 and adding the **Usage quantity** metric (which shows the GB-s and requests consumed even when the cost is 0) would make this evidence stronger.

### Other accounts (pending)

The public website runs in the coordinator's account; its export would show the real idle cost. To export:

1. Console → Billing and Cost Management → Cost Explorer.
2. Date range 2026-11-22 → today, granularity **Daily**, group by **Service**, metric **Unblended cost**.
3. Download CSV, save as `results/aws_cost_explorer.csv`, and record the download time.
4. Repeat with metric **Usage quantity** filtered to Lambda if possible.

Three cost concepts are reported separately, as the guide requires:

| Concept | Value |
|---|---|
| Actual billed cost | 0.00 USD in Member 2's account, 2026-12-03 to 12-05 |
| Modeled usage cost of the measured experiment | 80 invocations, 179.19 GB-s → **0.00301 USD** at list price (`results/measured_experiment_cost.csv`) |
| Out-of-pocket cost | 0.00 USD: the runs are far inside the Lambda always-free allowance (400,000 GB-s and 1 M requests per month) |

The development cost (CodeBuild image builds, the one-off 104–113 s first cold starts after deployment, test uploads) is not part of serving cost and should appear separately in the Cost Explorer table.

## 4. Lambda cost per 1,000 predictions (RQ2)

Formula from the guide: GB-s = memory (MB) / 1024 × billed duration (ms) / 1000; cost = GB-s × 0.0000166667 USD + requests × 0.0000002 USD. Member 2 measured exactly one invocation per image (no retries or duplicates).

| Memory (MB) | Warm p50 (ms, measured) | GB-s per 1,000 (1 in 8 cold, measured) | USD per 1,000, all warm | **USD per 1,000, 1 in 8 cold** | USD per 1,000, all cold |
|---:|---:|---:|---:|---:|---:|
| 3,008 | 227 | 3,996 | 0.0113 | **0.0668** | 0.455 |
| 2,048 | 233 | 2,675 | 0.0081 | **0.0448** | 0.302 |
| 1,536 | 242 | 2,107 | 0.0064 | **0.0353** | 0.238 |
| 1,024 | 271 | 1,662 | 0.0048 | **0.0279** | 0.189 |
| 512 | 521 | 1,626 | 0.0047 | **0.0273** | 0.186 |

![Lambda cost and latency by memory](figures/lambda_cost_vs_memory.png)

Observations:

- **Cold starts dominate cost.** One cold start costs about as much as 40 warm invocations. With 1 cold in 8, cold starts are ~85 % of the 1,024 MB cost. At very low, scattered traffic (every request cold) the cost per 1,000 rises to 0.19 USD; under steady traffic (all warm) it falls to 0.005 USD.
- **1,024 MB is the best value.** 512 MB saves only 2 % more but doubles latency and has 0.6 % memory headroom.

### Whole serverless system per 1,000 predictions (1,024 MB, list price)

| Service | per 1,000 predictions (USD) | Basis |
|---|---:|---|
| Lambda inference worker | 0.0279 | measured GB-s |
| S3 (POST upload, GET, 7-day storage of 1 MB image) | 0.0116 | list price, image size estimated |
| API Gateway HTTP API (4 requests) | 0.0052 | list price, request count estimated |
| CloudFront (website) | 0.0043 | estimated traffic |
| CloudWatch Logs | 0.0029 | estimated volume |
| DynamoDB on-demand (3 writes, 4 reads) | 0.0027 | request counts from the code |
| Lambda API function (4 × 256 MB × 100 ms) | 0.0025 | duration estimated |
| SQS (3 requests) | 0.0012 | from the code |
| **Total variable** | **≈ 0.058** | |

The inference worker is about half of the variable cost; the other half is supporting services that every architecture needs.

## 5. Monthly cost scenarios and idle cost (RQ3)

C_month(N) = C_fixed + N × C_variable. Lambda 1,024 MB, Cognito excluded (identical everywhere and free below 10,000 monthly active users).

| Predictions / month | List price, no free tier (USD) | After always-free allowances (USD) |
|---:|---:|---:|
| 0 (idle) | 0.32 | 0.06 |
| 1,000 | 0.38 | 0.08 |
| 10,000 | 0.91 | 0.26 |
| 100,000 | 6.15 | 2.01 |

![Serverless cost by service](figures/service_breakdown.png)

**Idle cost is not zero, but close.** Lambda compute is zero at idle. What remains: ECR image storage (0.6 GB × 0.10 = 0.06 USD), model weights and website in S3 (< 0.001 USD), and, only while the SQS trigger is enabled, Lambda's background long-polling of the queue (~650,000 SQS requests/month ≈ 0.26 USD at list price, free under the 1 M SQS always-free requests). The project keeps the trigger disabled outside experiments, so the realistic idle cost is **≈ 0.06 USD/month**.

Always-free allowances used in the right column (permanent, not the 12-month new-account offer): Lambda 400,000 GB-s and 1 M requests; SQS 1 M requests; CloudWatch Logs 5 GB ingestion; CloudFront 1 TB and 10 M requests; DynamoDB storage 25 GB; Cognito 10,000 MAU. API Gateway, S3 and ECR are charged in both columns.

## 6. Serverless vs container vs EC2 / NAT (RQ4)

Fixed monthly costs of the always-on parts (list price, 730 h):

| Item | USD / month |
|---|---:|
| EC2 t3.medium | 38.54 |
| EBS gp3 20 GB | 1.92 |
| Public IPv4 address (instance, NAT Elastic IP or Fargate task) | 3.65 |
| NAT gateway | 43.07 |
| NAT data processing | 0.059 per GB |
| Fargate 1 vCPU + 2 GB | 43.22 |

Monthly totals (list price, everything included except Cognito):

| Predictions / month | A1 Lambda 1,024 MB | A2 Lambda 3,008 MB | B EC2 | C EC2 + NAT | C2 EC2 + NAT + S3 endpoint | D Fargate |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | **0.32** | 0.32 | 44.23 | 87.30 | 87.30 | 46.98 |
| 1,000 | **0.38** | 0.42 | 44.26 | 87.39 | 87.33 | 47.01 |
| 10,000 | **0.91** | 1.29 | 44.53 | 88.19 | 87.61 | 47.28 |
| 100,000 | **6.15** | 10.04 | 47.26 | 96.21 | 90.45 | 50.02 |

![Serverless vs container vs EC2](figures/serverless_vs_ec2.png)

### Break-even

Break-even N* = (fixed cost of the alternative − fixed cost of Lambda) / (Lambda inference cost per prediction − extra variable cost of the alternative).

| Alternative | versus | Break-even predictions / month | ≈ per minute, 24/7 |
|---|---|---:|---:|
| B EC2 t3.medium | Lambda 1,024 MB | **1.57 M** | 36 |
| D Fargate 1 vCPU / 2 GB | Lambda 1,024 MB | 1.67 M | 38 |
| C2 EC2 + NAT + S3 gateway endpoint | Lambda 1,024 MB | 3.25 M | 74 |
| C EC2 + NAT, images via NAT | Lambda 1,024 MB | **never** | — |
| B EC2 t3.medium | Lambda 3,008 MB | 0.66 M | 15 |
| B EC2 t3.small (2 GiB), sensitivity | Lambda 1,024 MB | 0.89 M | 20 |

With always-free allowances, every break-even moves higher (B: 1.80 M; D: 1.90 M).

![Monthly cost vs volume](figures/monthly_cost.png)

Interpretation:

- **No intersection in the evaluated 0–100,000 range.** At 100,000 predictions per month, Lambda costs 6.15 USD and the cheapest always-on design 47 USD.
- **Design C never breaks even** because the NAT gateway charges 0.059 USD per GB processed: downloading a 1 MB image through it (0.058 USD per 1,000) costs more than running the inference on Lambda (0.028 USD per 1,000). A free S3 gateway endpoint removes this, but the 43 USD/month NAT gateway still doubles the fixed cost.
- **Choosing the right Lambda memory matters for the comparison.** At the 3,008 MB baseline, EC2 is cheaper already at 0.66 M predictions per month.
- **Capacity check for EC2.** At break-even (1.57 M/month), the CPU work is ≈ 1.57 M × 0.25 s ≈ 110 CPU-hours per month, well within the t3.medium baseline (2 vCPU × 20 % × 730 h = 292 vCPU-hours), so no burst surcharge applies. One instance can process ~4 images/s per vCPU warm.
- **Beyond cost:** Lambda scales to zero and up automatically and needs no patching; EC2/Fargate avoid cold starts (9–11 s at 1,024 MB) and allow larger models without the 10 GB / 15-minute Lambda limits. This matters for Part B (bigger models).

## 7. Answer to "Is the Worker Lambda always free?"

No, it is free only while the account stays within the always-free allowance of 400,000 GB-s and 1 M requests per month, shared by all Lambda functions in the account. At 1,024 MB with 1 cold start in 8, the inference worker uses 1.66 GB-s per prediction, so it stays free up to about **240,000 predictions per month** (≈ 100,000 at the 3,008 MB baseline), minus whatever the API function uses. Above that, it costs 0.028 USD per 1,000 predictions.

## 8. Limitations

- **EC2 and Fargate are not measured.** Their costs are list-price estimates; their latency was not measured (Member 2 measured Lambda only). If a test EC2 instance is run, its measured throughput can replace the assumption that one instance handles the load.
- **Cold-start mix.** All Lambda figures use Member 2's 1-in-8 mix. Real traffic patterns change it (section 4 gives the all-warm and all-cold bounds).
- **Small sample.** 16 images per memory setting, 1–2 cold starts each.
- **Estimated supporting usage.** Image size (1 MB), API requests per prediction (4), API Lambda duration (100 ms), log volume and website traffic are assumptions; Member 2's test images were 15–55 KB, which would make S3 cheaper.
- **List prices only.** No Savings Plans or Reserved Instances (they would lower EC2 by up to ~30–60 % but still leave break-even above 0.5 M/month), no Spot.
- **Single always-on instance.** No redundancy; a production EC2/Fargate design with two instances doubles its fixed cost.
- **RQ1 covers one account.** Member 2's export is 3 days long and may lag; the coordinator's account (public website) is not included.

## 9. Assumptions

| Assumption | Value | Source |
|---|---|---|
| Lambda GB-s per prediction | from `memory_summary.csv`, 1 cold in 8 | measured, Member 2 |
| Invocations per image | 1.0 | measured, Member 2 |
| Image size | 1 MB | estimated (frontend limit 5 MiB, test images 15–55 KB) |
| S3 upload retention | 7 days | `template.yaml` lifecycle rule |
| API requests per prediction | 4 (create, ~2 status polls at 3.5 s, history) | estimated from `website/app.js` |
| API Lambda | 256 MB, 100 ms billed | memory from `template.yaml`; duration estimated |
| DynamoDB per prediction | 3 writes, 4 strongly consistent reads, < 1 KB item | from `backend/` code |
| SQS per prediction | 3 requests (send, receive, delete) | from architecture |
| SQS idle polling (trigger enabled) | ~5 long-poll connections × 20 s | estimated |
| Log volume | 4.5 KB per prediction, 7-day retention | estimated; retention from templates |
| Website traffic | 1 visit per 8 predictions, 150 KB, 15 requests | estimated |
| ECR image | 0.6 GB | Member 2 report (596 MB) |
| Hours per month | 730 | guide |

## 10. Reproduction

```bash
python -I scripts/cost_model.py .      # writes results/*.csv
python -I scripts/make_figures.py .    # writes figures/*.png
```

Inputs: `scripts/pricing.json` (prices) and `data/performance/*.csv` (copied unchanged from `experiment/performance`, commit `6df04a0`). Change an assumption in `cost_model.py` and re-run to update every table and figure.
