# Performance experiment scripts

Tools for the Lambda memory experiment described in [`../README.md`](../README.md).

**Every AWS call in these scripts is read-only.** Changing Lambda memory and
enabling or disabling the SQS mapping stays with the coordinator.

## Setup

```powershell
cd experiments/performance/scripts
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

The AWS scripts use the `mango-leaf-lab` profile and `ap-southeast-2` by
default. Pass `--profile` / `--region` to override.

### AWS permissions needed (read-only)

| Script | Actions |
|---|---|
| `preflight.py` | `lambda:GetFunctionConfiguration`, `lambda:GetFunction`, `lambda:ListEventSourceMappings`, `sqs:GetQueueUrl`, `sqs:GetQueueAttributes` |
| `fetch_logs.py` | `logs:StartQuery`, `logs:GetQueryResults`, `logs:DescribeLogStreams` |
| `fetch_predictions.py` | `lambda:GetFunctionConfiguration`, `dynamodb:GetItem`, `s3:GetObject` (for `HeadObject`) on `uploads/*` |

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
image, and prints a dataset fingerprint to use as `dataset_version`.
Upload the images later **with the same file names**:
the worker's DynamoDB record keeps the original file name, which is how
prediction IDs are mapped back to `image_id` (the S3 ETag/MD5 is checked as
a second confirmation).

### 1. Per memory setting (P1 3008 → P5 512)

| Step | Who | Command / action |
|---|---|---|
| a | Member 2 | `python preflight.py --run-id P2 --phase before` — environment clean? |
| b | Coordinator | Update memory, wait for `function-updated` |
| c | Member 2 | `python preflight.py --run-id P2 --phase snapshot --expect-memory 2048` |
| d | Coordinator | Enable the SQS mapping |
| e | Member 2 | Write down the UTC start time, upload the smoke image (`image_001.jpg`), then all 16 images |
| f | Member 2 | Confirm all reach `COMPLETED` on the History page, note the UTC end time |
| g | Coordinator | Disable the mapping |
| h | Member 2 | `python preflight.py --run-id P2 --phase after` — queue empty, mapping disabled |

Then add the run to `results/runs.csv`:

```csv
run_id,memory_mb,start_utc,end_utc,git_sha,image_digest,dataset_version,include,notes
P2,2048,2026-12-05T06:00:00Z,2026-12-05T06:20:00Z,49c2741,sha256:...,sha256:cd956c25d642,yes,
```

`include=no` keeps a run out of the tables (for example an aborted attempt).

### 2. Export evidence (wait ~5 minutes for CloudWatch first)

```powershell
python fetch_logs.py --run-id P2
python fetch_predictions.py --run-id P2
```

If an image never completed, its ID is not in the logs. Add it from the
website's History page: `python fetch_predictions.py --run-id P2 --ids <id1>,<id2>`.

Cross-check the number of REPORT lines with the Lambda **Invocations** metric
for the same window before analysing.

### 3. Build tables and figures

```powershell
python build_tables.py
python make_figures.py
```

## Output files

| File | Content |
|---|---|
| `results/runs.csv` | One row per run: memory, UTC window, git SHA, image digest |
| `results/dataset_manifest.csv` | Fixed test image set with checksums |
| `results/configs/*.json` | Lambda / mapping / queue snapshots before and after each run |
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
| cold | First invocation in a log stream created during the run but no separate Init Duration, e.g. suppressed init (`first_in_new_stream`) |
| cold | First invocation after a timeout or crash in the same stream (`after_env_reset`) |
| warm | Later invocation in the same log stream (`later_in_stream`) |
| unknown | First invocation of a stream that existed before the run |

Each Lambda execution environment writes to its own log stream, which is why
the log stream is used as the environment identity.

**Status (per invocation):** `COMPLETED`, `DUPLICATE_SKIPPED` (already
completed record), `TIMEOUT`, `OOM`, `CRASH`, `ERROR` (handled exception
reported through `batchItemFailures`), `NO_PREDICTION` (e.g. an S3 test event).

**memory_summary.csv**

- `mean_latency_ms`, `p50_ms`, `p95_ms`: handler duration of **warm, completed**
  invocations only. With about 15 warm samples per setting, p95 is close to the maximum and
  is a weak estimate.
- `cold_mean_duration_ms`: handler duration of cold invocations. It includes
  downloading and loading the model weights, because `get_model()` runs lazily
  inside the handler.
- `cold_mean_init_ms`: platform init (mostly importing TensorFlow), only for
  cold starts that reported it.
- `model_load_est_ms` = `cold_mean_duration_ms − p50_ms`. An **estimate** of
  model-loading overhead, not a direct measurement.
- `gb_seconds_per_success` = Σ (memory/1024 × billed ms/1000) over **all**
  invocations of the setting, including cold starts, retries and failures,
  divided by the number of completed predictions.
- `e2e_p50_ms`, `e2e_p95_ms`: DynamoDB `completedAt` − S3 `LastModified`.
  S3 `LastModified` has one-second resolution, so these carry ±1 s error.
- `headroom_pct` = 1 − peak memory used / configured memory.
