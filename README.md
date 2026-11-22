# Mango Leaf Lab AWS

**An AI-powered mango leaf disease screening application built with TensorFlow and AWS serverless services.**

[Live Website](https://d15q1s5d81kerr.cloudfront.net/) | [GitHub Repository](https://github.com/Buu2004/mango_leaf_lab_aws)

## 1. Project Overview

Mango Leaf Lab is an academic cloud computing and machine learning project that provides an end-to-end workflow for classifying mango leaf diseases from images.

Authenticated users can upload multiple leaf photographs, view individual predictions with confidence scores, and review their prediction history.

The application combines:

- TensorFlow/Keras for image classification.
- Amazon Cognito for user authentication.
- Amazon API Gateway and AWS Lambda for the backend API.
- Amazon S3 for image, model, and website storage.
- Amazon SQS for asynchronous inference processing.
- Amazon DynamoDB for prediction records.
- Amazon ECR and CodeBuild for containerized inference deployment.
- Amazon CloudFront for public HTTPS hosting.
- Amazon CloudWatch for monitoring.

**Project goal:** Evaluate the reliability, performance, and cost efficiency of AI inference in a serverless cloud architecture.

The application is an experimental screening tool. Its predictions are not laboratory-confirmed plant disease diagnoses.

## 2. Live Application

**Website:** https://d15q1s5d81kerr.cloudfront.net/

### User workflow

1. Open the website.
2. Sign in through Amazon Cognito.
3. Select or drag and drop mango leaf images.
4. Preview the selected images.
5. Submit the images for AI inference.
6. View the predicted category, model score, and top-three predictions.
7. Open History to review earlier analyses.

The public landing page is accessible without authentication. Analysis and history require a signed-in user.

The interface currently supports up to 20 selected images per batch, with at most two concurrent frontend requests. Individual files are limited to 5 MiB by the frontend.

**Important:** Inference processing depends on the Lambda–SQS event-source mapping being enabled. The project may leave this mapping disabled outside scheduled experiments to control AWS usage.

## 3. System Architecture

```text
                         PUBLIC WEBSITE
                  Amazon CloudFront (HTTPS)
                              |
                       Private S3 Website
                              |
                           Browser
                              |
                Amazon Cognito Authentication
                              |
                        API Gateway
                              |
                          API Lambda
                         /          \
                        /            \
              Presigned S3 POST     DynamoDB
                        |          Prediction Records
                   S3 Data Bucket         ^
                        |                 |
                S3 ObjectCreated         |
                        |                 |
                     SQS Queue            |
                        |                 |
                 Inference Lambda --------+
                        |
                 TensorFlow Model
                        |
                Private S3 Model Bucket

SQS Queue ---> Dead-Letter Queue
                (after retry limit)

CodeBuild ---> Amazon ECR ---> Inference Lambda
```

### Main processing workflow

1. The API creates a prediction record with status `PENDING_UPLOAD`.
2. The API returns a presigned S3 POST.
3. The browser uploads the image directly to S3.
4. S3 sends an object-created event to SQS.
5. Lambda consumes the event, retrieves the image and model weights, and performs inference.
6. Lambda stores the prediction result in DynamoDB.
7. The browser polls the API and displays the result.

Prediction states include:

`PENDING_UPLOAD`, `PROCESSING`, `RETRYING`, `COMPLETED`, and `FAILED`.

## 4. AI Model

The deployed baseline uses **EfficientNetB0**.

| Property | Configuration |
|---|---|
| Framework | TensorFlow / Keras |
| Backbone | EfficientNetB0 |
| Input | 224 × 224 RGB |
| Classification head | Batch normalization, Dense(256), Dropout(0.45), Dense(8) |
| Output | Eight-class softmax |
| Deployment | AWS Lambda container image |
| Model weights | Private Amazon S3 bucket |

The eight classification categories are:

1. Anthracnose
2. Bacterial Canker
3. Cutting Weevil
4. Die Back
5. Gall Midge
6. Healthy
7. Powdery Mildew
8. Sooty Mould

The deployed model reconstructs its Keras architecture and loads trained H5 weights from private S3 storage.

The current EfficientNet preprocessing receives resized RGB pixel values without an additional manual division by 255. Alternative architectures must use their own correct preprocessing.

**Model weights are not stored in this Git repository.** Access to the original weights must be arranged through the project coordinator.

## 5. AWS Infrastructure

| AWS resource | Purpose |
|---|---|
| `mango-leaf-lab` | Main SAM application stack |
| `mango-leaf-lab-worker-build` | CodeBuild and ECR infrastructure |
| `mango-leaf-lab-worker-runtime` | TensorFlow inference Lambda |
| `mango-leaf-lab-frontend-hosting` | CloudFront HTTPS hosting |
| `mango-leaf-lab-worker` | Inference Lambda function |
| `mango-leaf-lab-predictions` | DynamoDB prediction table |
| `mango-leaf-lab-uploads` | SQS processing queue |
| `mango-leaf-lab-uploads-dlq` | Dead-letter queue |

**AWS Region:** `ap-southeast-2` (Sydney)

### Reference inference configuration

| Parameter | Value |
|---|---:|
| Lambda memory | 3,008 MB |
| Lambda timeout | 120 seconds |
| SQS batch size | 1 |
| Maximum SQS mapping concurrency | 2 |
| SQS visibility timeout | 720 seconds |
| Maximum receive count | 5 |
| SQS message retention | 4 days |
| Architecture | x86_64 |

These are the repository's baseline values, not experimental results.

### Deployment safety

The existing AWS deployment is shared by the team. Teammates must not recreate or delete infrastructure independently.

**The main `template.yaml` must be reconciled with the live CloudFront Cognito callback and API/S3 CORS configuration before another SAM deployment.** Some public-site settings were added after the initial infrastructure deployment.

The source of truth for a running experiment is the recorded AWS configuration and deployed container image digest, not the Git branch alone.

## 6. Repository Structure

```text
backend/
    api/                  Backend API source
    worker/               Lambda worker, inference, Dockerfile

frontend/                 Earlier frontend implementation
website/                  Current public scientific frontend

ml/
    model.py              EfficientNetB0 architecture
    predict.py            Local inference

infra/
    worker-build.yaml     CodeBuild and ECR stack
    worker-runtime.yaml   Inference worker stack
    frontend-hosting.yaml CloudFront hosting stack

scripts/
    test_batch.py         Controlled batch validation
    reconcile_uploads.py  Historical upload reconciliation

tests/                    Worker validation and recovery tests

experiments/
    fault_recovery/       Member 1
    performance/          Member 2
    cost_models/          Member 3

reports/                  Integrated final report
template.yaml             Main SAM infrastructure
buildspec.yml             Remote container build instructions
mango_frontend_connect.py Frontend authentication/CORS setup utility
```

Some helper scripts were originally written for earlier folder layouts or specific test IDs. Review their assumptions before reuse.

## 7. Getting Started

### Clone the repository

```powershell
git clone https://github.com/Buu2004/mango_leaf_lab_aws.git
cd mango_leaf_lab_aws
```

### Recommended tools

- Git and a GitHub account.
- Python and a virtual environment.
- AWS CLI v2 for authorized AWS operations.
- An editor such as VS Code.
- A browser for accessing the public website.

For local Python setup:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Install dependencies for your assigned experiment rather than installing the full TensorFlow environment unnecessarily.

The worker container is built remotely using AWS CodeBuild. Local Docker is not required for ordinary project collaboration.

### AWS authentication

Team members must use their own authorized AWS identities. The coordinator controls permission assignments.

To check an authorized AWS CLI session:

```powershell
aws sts get-caller-identity --profile mango-leaf-lab
```

Replace the profile name if your assigned profile is different.

Do not commit AWS access keys, session tokens, environment secrets, or credentials.

## 8. Research Experiments

The project includes three main experiment groups.

| Member | Experiment | Research objective |
|---|---|---|
| 1 | Fault recovery | Evaluate automatic retries, failure recovery, and reliability |
| 2 | Performance | Determine an optimal Lambda memory configuration and measure cold/warm behavior |
| 3 | Cost and models | Compare AWS operating costs and AI model accuracy–compute trade-offs |
| Coordinator | Integration | Maintain a reproducible baseline and integrate the final report |

Detailed instructions:

- [Member 1 — Fault Recovery](experiments/fault_recovery/README.md)
- [Member 2 — Performance](experiments/performance/README.md)
- [Member 3 — Cost and AI Models](experiments/cost_models/README.md)

### Shared evaluation requirements

Each experiment must record:

- Research objective and hypothesis.
- Git commit SHA.
- Experiment ID and UTC timestamps.
- AWS Region and resource configuration.
- Deployed Lambda image digest, when applicable.
- Dataset or test-image version.
- Number of samples and successful predictions.
- Raw measurements and calculation methods.
- Figures, conclusions, and limitations.

All experimental results must distinguish **measured values** from **estimates**.

## 9. Collaboration Rules

Each teammate works in a separate branch:

```text
main
├── experiment/fault-recovery
├── experiment/performance
└── experiment/cost-models
```

Standard workflow:

```powershell
git switch main
git pull origin main
git switch -c experiment/YOUR-TASK
```

After completing a contribution:

```powershell
git add experiments/YOUR-TASK
git commit -m "Add experiment methodology and results"
git push -u origin experiment/YOUR-TASK
```

Open a pull request targeting `main`.

Do not push experimental modifications directly to `main`.

**Shared AWS rule:** Only one experiment may change the inference Lambda configuration or consume the shared queue at a time. Reserve a test window with the coordinator.

After each experiment, restore the approved baseline and verify the SQS event-source mapping is disabled.

## 10. Reproducibility and Dataset Policy

Use the same agreed test-image set for controlled comparisons.

Do not commit raw datasets, user images, trained model weights, private prediction records, or large generated artifacts without explicit approval.

Use reproducible image identifiers and record the source, license, split, and version of each evaluation dataset.

Images used for performance comparisons should be the same across memory configurations. Images used for model accuracy comparisons must have ground-truth labels and a consistent evaluation split.

## 11. Current Project Status

| Component | Status |
|---|---|
| Public HTTPS website | Deployed |
| Cognito authentication | Integrated |
| Image upload and history | Implemented |
| TensorFlow inference | Operational |
| SQS and DLQ | Configured |
| Controlled inference batch | Previously validated |
| Fault-recovery experiment | Assigned |
| Memory optimization experiment | Assigned |
| Cost and model comparison | Assigned |
| Final scientific report | In progress |

Earlier validation demonstrated 13/13 successful predictions in a controlled batch. This is a functional baseline, not a full-scale reliability or load-test claim.

## 12. Final Report

The final report will contain:

1. Introduction and project objectives.
2. Architecture and implementation.
3. Fault recovery and reliability.
4. Lambda performance optimization.
5. AWS infrastructure cost analysis.
6. AI model accuracy–latency–cost comparison.
7. Discussion and limitations.
8. Conclusion and future improvements.

Every reported result must be supported by measurements, experiment settings, and reproducible scripts.

## 13. References

- [AWS Lambda documentation](https://docs.aws.amazon.com/lambda/)
- [Amazon SQS documentation](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/welcome.html)
- [AWS CloudWatch documentation](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/WhatIsCloudWatch.html)
- [AWS Cost Explorer](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-what-is.html)
- [TensorFlow](https://www.tensorflow.org/)
- [EfficientNet paper](https://arxiv.org/abs/1905.11946)

## License

See the repository's `LICENSE` file (Apache-2.0).
