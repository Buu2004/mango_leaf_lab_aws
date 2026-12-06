# Pricing assumptions

- **Region:** ap-southeast-2 (Asia Pacific, Sydney). CloudFront: Australia edge pricing.
- **Currency:** USD, on-demand list prices, before tax, credits, Savings Plans or free tier.
- **Retrieved:** 2026-12-05 from the AWS Price List API, `https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/<service>/current/ap-southeast-2/index.json` (AWSLambda published 2026-11-25, AmazonEC2 published 2026-12-03).
- **Architecture:** x86_64 for Lambda and EC2.
- **Month:** 730 hours.
- Machine-readable copy: `scripts/pricing.json`; every value used, with workload assumptions: `results/pricing_assumptions.json`.

| Service | Price item | USD | Official page |
|---|---|---:|---|
| Lambda | Compute, per GB-second (x86, first 6 B GB-s) | 0.0000166667 | https://aws.amazon.com/lambda/pricing/ |
| Lambda | Requests, per request | 0.0000002 | same |
| Lambda | Always free: 400,000 GB-s + 1 M requests / month | 0 | same |
| API Gateway | HTTP API, per request (first 300 M) | 0.00000129 | https://aws.amazon.com/api-gateway/pricing/ |
| SQS | Standard queue, per request (1 M free / month) | 0.0000004 | https://aws.amazon.com/sqs/pricing/ |
| S3 Standard | Storage per GB-month (first 50 TB) | 0.025 | https://aws.amazon.com/s3/pricing/ |
| S3 Standard | PUT/COPY/POST/LIST per request | 0.0000055 | same |
| S3 Standard | GET per request | 0.00000044 | same |
| DynamoDB on-demand | Write request unit | 0.00000071 | https://aws.amazon.com/dynamodb/pricing/on-demand/ |
| DynamoDB on-demand | Read request unit | 0.0000001425 | same |
| DynamoDB | Storage beyond 25 GB free, per GB-month | 0.285 | same |
| CloudWatch Logs | Ingestion per GB (5 GB free) | 0.67 | https://aws.amazon.com/cloudwatch/pricing/ |
| CloudWatch Logs | Storage per GB-month | 0.033 | same |
| ECR | Storage per GB-month | 0.10 | https://aws.amazon.com/ecr/pricing/ |
| CloudFront (Australia) | Data out per GB (1 TB free) | 0.114 | https://aws.amazon.com/cloudfront/pricing/ |
| CloudFront | HTTPS requests, per request (10 M free) | 0.0000012 | same |
| Cognito | User pool MAU, tier 1 (10,000 MAU free) | 0.0055 | https://aws.amazon.com/cognito/pricing/ |
| EC2 | t3.small (2 vCPU, 2 GiB) per hour | 0.0264 | https://aws.amazon.com/ec2/pricing/on-demand/ |
| EC2 | t3.medium (2 vCPU, 4 GiB) per hour | 0.0528 | same |
| EC2 | t3.large (2 vCPU, 8 GiB) per hour | 0.1056 | same |
| EC2 | t4g.medium (Arm, 2 vCPU, 4 GiB) per hour | 0.0424 | same |
| EBS | gp3 per GB-month | 0.096 | https://aws.amazon.com/ebs/pricing/ |
| VPC | Public IPv4 address in use, per hour | 0.005 | https://aws.amazon.com/vpc/pricing/ |
| VPC | NAT gateway per hour | 0.059 | same |
| VPC | NAT gateway data processed per GB | 0.059 | same |
| Fargate | per vCPU-hour (Linux x86) | 0.04856 | https://aws.amazon.com/fargate/pricing/ |
| Fargate | per GB-hour | 0.00532 | same |
| CodeBuild | general1.small per build minute (development only) | 0.005 | https://aws.amazon.com/codebuild/pricing/ |

Free-tier note: the right-hand "after always-free allowances" columns use only the permanent always-free allowances listed above. They do not use the new-account credits or 12-month offers, and they do not claim that a service has zero underlying cost.
