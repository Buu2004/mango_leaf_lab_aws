# Performance experiment scripts

Tools for the Lambda memory experiment described in [`../README.md`](../README.md).

The team decided that each member deploys the same service in their **own AWS
account**. These scripts therefore run the whole experiment against your own
deployment, including changing Lambda memory and switching the SQS mapping.
Only `run_round.py` changes AWS; every other script is read-only.

## Setup (once per machine)

```powershell
cd experiments/performance/scripts
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
aws configure --profile mango-leaf-lab     # IAM admin user's access key, region ap-southeast-2
```

## Every new terminal

```powershell
cd experiments/performance/scripts
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # only if scripts are blocked
. .\env.ps1
```

`env.ps1` adds the AWS CLI to `PATH`, sets `AWS_PROFILE=mango-leaf-lab` and
`AWS_DEFAULT_REGION=ap-southeast-2`, activates `.venv`, and defines
`$ACCOUNT`, `$ARTIFACTS`, `$MAP` (SQS mapping UUID) and `$DIGEST` (deployed
worker image digest). It prints the worker's memory and mapping state.

The local website runs in a **second** terminal and must stay open:

```powershell
cd experiments/performance/local_site
python -m http.server 8000     # open http://localhost:8000 (not 127.0.0.1)
```

## Deployment in your own account (reference)

Done once on 2026-12-03 in Member 2's own account (`ap-southeast-2`). Stack names
must match exactly: resource names and these scripts derive from them.

| Step | What | Command (from the repo root) |
|---|---|---|
| 1 | Artifacts bucket | `aws s3 mb "s3://$ARTIFACTS"` |
| 2 | Main stack `mango-leaf-lab` | `aws cloudformation package --template-file template.yaml --s3-bucket $ARTIFACTS --s3-prefix sam --output-template-file "$env:TEMP\mango-packaged.yaml"` then `aws cloudformation deploy --template-file "$env:TEMP\mango-packaged.yaml" --stack-name mango-leaf-lab --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND` |
| 3 | Model weights | `aws s3 cp <weights.h5> "s3://mango-leaf-lab-model-$ACCOUNT-ap-southeast-2/models/efficientnetb0-mango-diseases-weights.h5"` (SHA-256 `ea8d791c…f8d725b219`) |
| 4 | Worker source | `git archive --format=zip -o "$env:TEMP\worker-source.zip" HEAD buildspec.yml backend/worker ml` then upload to `s3://$ARTIFACTS/build/worker-source.zip` |
| 5 | Build stack `mango-leaf-lab-worker-build` | `aws cloudformation deploy --template-file infra/worker-build.yaml --stack-name mango-leaf-lab-worker-build --parameter-overrides SourceBucketName=$ARTIFACTS --capabilities CAPABILITY_IAM`, then `aws codebuild start-build --project-name mango-leaf-lab-worker-build` |
| 6 | Runtime stack `mango-leaf-lab-worker-runtime` | deploy `infra/worker-runtime.yaml` with `WorkerImageUri=<repo>@<digest>` (pinned by digest), the data/model bucket names, `PredictionsTableName=mango-leaf-lab-predictions` and the upload queue ARN |
| 7 | Local website | copy of `website/` in `../local_site/` (git-ignored) with `config.js` generated from the main stack outputs, `callbackPath: "/callback"` |

Recorded baseline: worker code `f4939f3`, image digest
`sha256:9da672004b0175f9ab68cf8c9216634852ef4c8685d680ba4ada466a91830637`,
3,008 MB, timeout 120 s, x86_64. CloudFront (`infra/frontend-hosting.yaml`)
is not needed: the template only allows `http://localhost:8000` callbacks and CORS.

**Warm-up after a fresh deployment.** The very first cold start after the
worker image was deployed took ~104 s (TensorFlow import while Lambda pulled
the 596 MB image). Later cold starts took 10–23 s. If you redeploy the image,
run one throw-away upload before P1 so that this one-off cost does not land
in the measurements.

## Workflow

### 0. Once: fix the test image set

The full dataset lives in `experiments/performance/pictures_archive/`
(8 class folders, git-ignored). Draw 2 images per class with a fixed seed:

```powershell
python select_images.py --per-class 2 --seed 42
python make_manifest.py ..\dataset\evaluation_images --labels ..\results\evaluation_selection.csv
```

`select_images.py` copies 16 images to `dataset/evaluation_images/` as
`image_001.jpg` … `image_016.jpg` (git-ignored) and records their origin in
`results/evaluation_selection.csv`. `make_manifest.py` writes
`results/dataset_manifest.csv` with size, dimensions, MD5 and SHA-256 per
image. Upload the images **with these file names**: the worker's DynamoDB
record keeps the original file name, which is how prediction IDs are mapped
back to `image_id` (the S3 ETag/MD5 is checked as a second confirmation).

### 1. One round per memory setting (P1 3008 → P5 512)

```powershell
python run_round.py --run-id P1 --memory 3008
python run_round.py --run-id P2 --memory 2048
python run_round.py --run-id P3 --memory 1536
python run_round.py --run-id P4 --memory 1024
python run_round.py --run-id P5 --memory 512
```

Each round:

1. checks that the mapping is disabled, the queue is empty and the image
   digest and timeout are unchanged (stops without changing anything if not);
2. sets the memory **and** changes the function description, so every round
   starts from fresh execution environments and cold starts are comparable;
3. enables the SQS mapping;
4. asks you to upload `image_001.jpg` (smoke test) and waits for `COMPLETED`;
5. asks you to upload `image_002.jpg` … `image_016.jpg` in one batch and waits
   for all of them, so every test image is uploaded exactly once per round;
6. **always disables the mapping**, also after a failure or Ctrl+C;
7. checks the environment again and appends the run to `results/runs.csv`
   (UTC window, git SHA, image digest, dataset fingerprint).

A round stops as soon as one of its predictions becomes `RETRYING` or
`FAILED`. Following the guide, no more images are uploaded at that setting:
the failure is the result. Upload only when the script asks, and only through
the local website.

**After a failed round** the failed message is still in the queue and only
becomes visible again after the 720 s visibility timeout. Before the next
round, process it at 3,008 MB (outside any run window):

```powershell
python run_round.py --drain        # waits until the queue is empty, then disables the mapping
```

A prediction completed by `--drain` is reported as `COMPLETED_AFTER_RUN` and
does not count as a success of its round.

**At the end:**

```powershell
python run_round.py --restore      # 3008 MB, mapping disabled, final snapshot
```

### 2. Export evidence: after ~5 minutes, and within 7 days

```powershell
python fetch_logs.py --run-id P1
python fetch_predictions.py --run-id P1
```

Wait about 5 minutes after a round so that CloudWatch has delivered all log
lines. Do it **within 7 days**: the data bucket deletes uploads after 7 days,
and `fetch_predictions.py` needs each object's upload time.

If an image never completed, its ID is not in the logs. Add it from the
website's History page: `python fetch_predictions.py --run-id P1 --ids <id1>,<id2>`.

Cross-check the number of REPORT lines with the Lambda **Invocations** metric
for the same window before analysing.

### 3. Build tables and figures

```powershell
python build_tables.py
python make_figures.py
```

`preflight.py` can still be used on its own for a read-only snapshot:
`python preflight.py --run-id X --phase snapshot`.

## Output files

| File | Content |
|---|---|
| `results/runs.csv` | One row per run: memory, UTC window, git SHA, image digest, dataset version |
| `results/dataset_manifest.csv` | Fixed test image set with checksums |
| `results/evaluation_selection.csv` | Origin of each test image in the full dataset |
| `results/configs/*.json` | Lambda / mapping / queue snapshots before, during and after each run |
| `results/raw/<run>_reports.csv` | Lambda REPORT lines (duration, billed, memory, init) |
| `results/raw/<run>_events.csv` | Worker log lines linking request IDs to prediction IDs, failures, INIT telemetry |
| `results/raw/<run>_streams.csv` | Log stream creation times (new stream = new execution environment) |
| `results/raw/<run>_predictions.csv` | DynamoDB status and timestamps, S3 upload time |
| `results/performance_runs.csv` | One row per invocation |
| `results/memory_summary.csv` | One row per memory setting |
| `figures/*.png` | The four required figures |

The raw exports keep only parsed fields. S3 keys, which contain Cognito user
IDs, are not saved.

## Definitions used by `build_tables.py`

**Cold / warm (per invocation):**

| Class | Evidence |
|---|---|
| cold | REPORT has an `Init Duration` (`init_duration`) |
| cold | The stream logged `INIT_REPORT … Status: timeout`: the init phase hit Lambda's 10 s limit and was re-run inside the invocation, a suppressed init (`init_timeout`) |
| cold | First invocation in a log stream created during the run, without any init evidence (`first_in_new_stream`) |
| cold | First invocation after a timeout or crash in the same stream (`after_env_reset`) |
| warm | Later invocation in the same log stream (`later_in_stream`) |
| unknown | First invocation of a stream that existed before the run |

Each Lambda execution environment writes to its own log stream, which is why
the log stream is used as the environment identity.

`init_status` per invocation: `ok` (init finished within 10 s), `timeout`
(the init attempt timed out and was re-run in the handler), `timeout_then_ok`,
or empty for warm invocations.

**Status (per invocation):** `COMPLETED`, `DUPLICATE_SKIPPED` (already
completed record), `TIMEOUT`, `OOM`, `CRASH`, `ERROR` (handled exception
reported through `batchItemFailures`), `NO_PREDICTION` (e.g. an S3 test event).

**memory_summary.csv**

- `mean_latency_ms`, `p50_ms`, `p95_ms`: handler duration of **warm, completed**
  invocations only. With about 15 warm samples per setting, p95 is close to
  the maximum and is a weak estimate.
- `n_completed`, `success_rate`: predictions completed **within** the run
  window (+2 min). Later completions, e.g. by `--drain`, do not count.
- `cold_mean_duration_ms`: handler duration of cold invocations. It includes
  downloading and loading the model weights (`get_model()` runs lazily inside
  the handler) and, after an init timeout, the re-run of the init code.
- `cold_mean_init_ms`: platform init (mostly importing TensorFlow), only for
  cold starts whose init finished within 10 s.
- `n_init_timeouts`: cold starts whose init attempt hit the 10 s limit.
- `cold_mean_total_ms`: mean of `init_timeout_ms + init_ms + duration_ms`
  over cold invocations: the time an environment needed to produce its first
  result.
- `model_load_est_ms` = mean handler duration of cold starts with
  `init_status = ok` − warm `p50_ms`. An **estimate** of model-loading
  overhead, not a direct measurement.
- `gb_seconds_per_success` = Σ (memory/1024 × billed ms/1000) over **all**
  invocations of the setting, including cold starts, retries and failures,
  divided by the number of completed predictions. Billed duration already
  includes a normally completed init.
- `e2e_p50_ms`, `e2e_p95_ms`: DynamoDB `completedAt` − S3 `LastModified`.
  S3 `LastModified` has one-second resolution, so these carry ±1 s error.
- `headroom_pct` = 1 − peak memory used / configured memory.
