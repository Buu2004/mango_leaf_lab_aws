# Part A Cloud Cost Analysis: Presentation Notes (for Henry's talk)

## One-sentence conclusion
At our usage level (0 to 100,000 predictions per month), Lambda is 7 to 140 times cheaper than EC2 or a container. EC2 only becomes cheaper above about 1.57 million predictions per month (an average of 36 per minute, around the clock).

## 1. What we compared (only the place where the model runs changes; all other services stay the same)
- A: Lambda (serverless, pay per use), at 1,024 MB (Alex's recommendation) and 3,008 MB (the original setting)
- B: EC2 t3.medium, always on
- C: EC2 in a private subnet, with a NAT Gateway
- D: Fargate container (the container option the instructor mentioned), 1 vCPU / 2 GB, always on

## 2. Cost per 1,000 predictions (Alex's measured GB-seconds × official Sydney prices)
| Lambda memory | Cost per 1,000 predictions |
|---|---:|
| 3,008 MB (original setting) | 0.067 USD |
| 1,024 MB (recommended) | 0.028 USD (58% cheaper) |
| 512 MB | 0.027 USD (but twice as slow, with only 0.6% of memory left free) |

For the whole system (including S3, API Gateway, DynamoDB, etc.) the cost is about 0.058 USD per 1,000 predictions.

## 3. Monthly cost when idle (no traffic)
- About 0.06 USD/month, mainly ECR storage for the container image
- If the SQS trigger stays enabled, Lambda polls the queue in the background, adding about 0.26 USD (0 within the free tier)
- EC2 costs 44 USD/month even with no traffic, and 87 USD/month with a NAT Gateway

## 4. Monthly cost at four usage levels (USD, list prices, excluding the free tier)
| Predictions per month | Lambda 1,024 MB | EC2 | EC2 + NAT | Fargate |
|---:|---:|---:|---:|---:|
| 0 | 0.32 | 44.23 | 87.30 | 46.98 |
| 1,000 | 0.38 | 44.26 | 87.39 | 47.01 |
| 10,000 | 0.91 | 44.53 | 88.19 | 47.28 |
| 100,000 | 6.15 | 47.26 | 96.21 | 50.02 |

## 5. Three findings worth presenting
1. **Choosing the right Lambda memory size matters**: at the original 3,008 MB, EC2 becomes cheaper at 660,000 predictions per month; at 1,024 MB the break-even point rises to 1.57 million.
2. **NAT Gateway is expensive**: it charges 0.059 USD per GB, so downloading one 1 MB image through the NAT costs more than running one inference on Lambda. "EC2 + NAT" therefore never becomes cheaper than Lambda.
3. **Cold starts account for about 85% of Lambda cost**: one cold start costs about as much as 40 warm invocations.

## 6. Questions the instructor may ask
- **"Is the worker Lambda really always free?"** No. Each account has a free allowance of 400,000 GB-seconds per month, which covers about 240,000 predictions at 1,024 MB; beyond that, the cost is 0.028 USD per 1,000 predictions.
- **"Why t3.medium for EC2?"** The model uses at most about 870 MB of memory, and 4 GB leaves headroom for the operating system; the code is single-threaded, so more CPUs would not make it faster.
- **"What are the advantages of EC2?"** No cold starts (a Lambda cold start at 1,024 MB takes about 11 seconds), and it can run larger models (Part B).
- **"Are these numbers measured or estimated?"** Lambda compute time was measured by Alex; prices are AWS list prices; usage for EC2/Fargate and the other services is estimated. Every item is labelled in the report.

## 7. Actual bill (RQ1)
- Cost Explorer for Alex's account (performance experiment), 2026-12-03 to 12-05: **0.00 USD in total**, and 0 for Lambda as well.
- This is consistent with the model: 80 inferences used 179 GB-seconds in total, about 0.003 USD at list price, far below the free allowance of 400,000 GB-seconds per month.
- A bill of 0 does not mean the services are free; it means that usage stayed within the free tier.
