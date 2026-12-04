"""Combine raw exports into the two result tables required by the guide.

Usage:
    python build_tables.py

Reads results/runs.csv, results/dataset_manifest.csv and results/raw/<run>_*.csv
for every run whose `include` column is not "no", then writes:

    results/performance_runs.csv   one row per Lambda invocation
    results/memory_summary.csv     one row per memory setting

Cold/warm classification (an invocation, not an image, is cold or warm):
    cold     REPORT carries an Init Duration                (evidence: init_duration)
    cold     the stream logged an INIT_REPORT with Status: timeout, i.e. the
             init phase hit Lambda's 10 s limit and was re-run inside the
             invocation (suppressed init)                    (init_timeout)
    cold     first invocation in a log stream created during the run, without
             any init evidence                               (first_in_new_stream)
    cold     first invocation after a timeout/crash reset in the same stream
                                                            (after_env_reset)
    warm     a later invocation in the same log stream      (later_in_stream)
    unknown  first invocation of a stream that existed before the run

Latency columns in memory_summary.csv (mean/p50/p95) use WARM, COMPLETED
invocations only. Cold invocations are summarised in separate columns.

Cost is also reported per invocation type (warm_gb_s_per_invocation,
cold_gb_s_per_invocation), because the number of cold starts per round
depends on how Lambda happens to scale and would otherwise bias
gb_seconds_per_success. gb_s_per_1000_* apply those per-type means to a fixed
mix: 1 cold start in 8 requests (the 2-in-16 seen in most rounds), or every
request cold (sparse traffic).

For a cold invocation, cold_total_ms = init_timeout_ms + init_ms + duration_ms
approximates the time the execution environment spent before the result
existed: a timed-out init attempt (not part of duration), a completed
platform init, and the handler duration (which, after a timed-out init,
also contains the re-run of the init code).
"""

import csv
import math
from datetime import timedelta

import numpy as np
import pandas as pd

from common import (
    MANIFEST_CSV,
    RAW_DIR,
    RESULTS_DIR,
    load_runs,
    parse_utc,
)

STREAM_GRACE = timedelta(minutes=2)
# A prediction counts as completed in a run only if it finished before the
# run's end_utc (+ grace). Later completions (e.g. from --drain) do not count.
COMPLETION_GRACE = timedelta(minutes=2)

RUN_COLUMNS = [
    "run_id", "memory_mb", "git_sha", "image_id", "prediction_id",
    "lambda_request_id", "cold_classification", "duration_ms", "init_ms",
    "billed_ms", "max_memory_mb", "status",
    # extra columns
    "timestamp_utc", "log_stream", "cold_evidence", "init_status",
    "init_timeout_ms", "cold_total_ms", "gb_seconds",
    "e2e_ms", "md5_match", "error_type",
]

SUMMARY_COLUMNS = [
    "memory_mb", "n_images", "n_invocations", "n_completed", "success_rate",
    "mean_latency_ms", "p50_ms", "p95_ms", "peak_memory_mb",
    "gb_seconds_per_success",
    # extra columns
    "n_warm", "n_cold", "n_unknown", "n_init_timeouts", "cold_mean_duration_ms",
    "cold_mean_init_ms", "cold_mean_total_ms", "model_load_est_ms",
    "e2e_p50_ms", "e2e_p95_ms",
    "n_timeouts", "n_oom", "n_errors", "headroom_pct",
    "warm_min_ms", "warm_max_ms", "p50_ci_low_ms", "p50_ci_high_ms",
    "warm_gb_s_per_invocation", "cold_gb_s_per_invocation",
    "gb_s_per_1000_cold_1_in_8", "gb_s_per_1000_all_cold",
    "cold_e2e_mean_ms", "runs",
]

BOOTSTRAP_SAMPLES = 10_000
COLD_SHARE_MIX = 1 / 8


def read_csv(path):
    if not path.is_file():
        return pd.DataFrame()
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def to_megabytes(value):
    """Older exports stored Logs Insights memory fields in bytes (3008000000)."""
    number = to_float(value)
    if math.isnan(number):
        return value
    return str(round(number / 1_000_000)) if number > 100_000 else value


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def to_time(value):
    return parse_utc(value) if value else None


def init_attempts(events):
    """Timed-out init attempts per log stream, from INIT_REPORT lines."""
    attempts = {}
    if events.empty:
        return attempts
    for row in events[events["kind"] == "init_report"].itertuples():
        fields = dict(
            part.split("=", 1) for part in (row.detail or "").split(";") if "=" in part
        )
        if fields.get("status") == "timeout":
            attempts.setdefault(row.log_stream, []).append(to_float(fields.get("init_ms")))
    return attempts


def classify_invocations(reports, events, streams, run_start):
    reports = reports.copy()
    timed_out = init_attempts(events)
    reports["ts"] = reports["timestamp_utc"].map(to_time)
    reports = reports.sort_values("ts").reset_index(drop=True)

    created = {
        row.log_stream: to_time(row.creation_utc)
        for row in streams.itertuples()
    } if not streams.empty else {}

    failed_requests = set()
    if not events.empty:
        failed_requests = set(
            events.loc[
                events["kind"].isin(["failed", "timeout", "runtime_error"]),
                "request_id",
            ]
        )

    status_of = {}
    for row in reports.itertuples():
        status_of[row.request_id] = invocation_failure(row, failed_requests, events)

    classes, evidence, init_status, init_timeout = [], [], [], []
    previous_in_stream = {}
    for row in reports.itertuples():
        before = previous_in_stream.get(row.log_stream)
        attempts = timed_out.get(row.log_stream, []) if before is None else []
        init_timeout.append(sum(attempts) if attempts else math.nan)
        if not math.isnan(to_float(row.init_ms)):
            init_status.append("timeout_then_ok" if attempts else "ok")
        elif attempts:
            init_status.append("timeout")
        else:
            init_status.append("")
        if not math.isnan(to_float(row.init_ms)):
            label, why = "cold", "init_duration"
        elif attempts:
            label, why = "cold", "init_timeout"
        elif before is not None:
            if status_of.get(before) in ("TIMEOUT", "OOM", "CRASH"):
                label, why = "cold", "after_env_reset"
            else:
                label, why = "warm", "later_in_stream"
        else:
            stream_created = created.get(row.log_stream)
            if stream_created and stream_created >= run_start - STREAM_GRACE:
                label, why = "cold", "first_in_new_stream"
            else:
                label, why = "unknown", "stream_predates_run"
        classes.append(label)
        evidence.append(why)
        previous_in_stream[row.log_stream] = row.request_id

    reports["cold_classification"] = classes
    reports["cold_evidence"] = evidence
    reports["init_status"] = init_status
    reports["init_timeout_ms"] = init_timeout
    reports["failure"] = reports["request_id"].map(status_of)
    return reports


def invocation_failure(row, failed_requests, events):
    status = (row.report_status or "").lower()
    error_type = row.error_type or ""
    memory = to_float(row.memory_size_mb)
    peak = to_float(row.max_memory_mb)
    timed_out = status == "timeout"
    if not events.empty:
        timed_out = timed_out or bool(
            ((events["request_id"] == row.request_id) & (events["kind"] == "timeout")).any()
        )
    if timed_out:
        return "TIMEOUT"
    if "OutOfMemory" in error_type or (status == "error" and peak >= memory):
        return "OOM"
    if status == "error" or error_type:
        return "CRASH"
    if row.request_id in failed_requests:
        return "ERROR"
    return ""


def build_run(run, manifest):
    run_id = run["run_id"].strip()
    reports = read_csv(RAW_DIR / f"{run_id}_reports.csv")
    if reports.empty:
        print(f"SKIP {run_id}: no results/raw/{run_id}_reports.csv")
        return pd.DataFrame(), pd.DataFrame()
    for column in ("memory_size_mb", "max_memory_mb"):
        reports[column] = reports[column].map(to_megabytes)
    events = read_csv(RAW_DIR / f"{run_id}_events.csv")
    streams = read_csv(RAW_DIR / f"{run_id}_streams.csv")
    predictions = read_csv(RAW_DIR / f"{run_id}_predictions.csv")

    memory_mb = int(float(run["memory_mb"]))
    observed = {int(float(v)) for v in reports["memory_size_mb"] if v}
    if observed and observed != {memory_mb}:
        print(f"WARNING {run_id}: runs.csv says {memory_mb} MB, logs show {sorted(observed)}")

    invocations = classify_invocations(
        reports, events, streams, parse_utc(run["start_utc"])
    )

    request_to_prediction, request_kind = {}, {}
    if not events.empty:
        linked = events[events["kind"].isin(["completed", "already_completed"])]
        for row in linked.itertuples():
            request_to_prediction[row.request_id] = row.prediction_id
            request_kind[row.request_id] = row.kind

    by_filename = {}
    if not manifest.empty:
        by_filename = {row.filename: row for row in manifest.itertuples()}
    run_end = parse_utc(run["end_utc"])
    prediction_info = {}
    for row in predictions.itertuples() if not predictions.empty else []:
        entry = by_filename.get(row.filename)
        e2e = math.nan
        if row.completed_utc and row.s3_last_modified_utc:
            e2e = (
                parse_utc(row.completed_utc) - parse_utc(row.s3_last_modified_utc)
            ).total_seconds() * 1000
        md5_match = ""
        if entry is not None and row.s3_etag and "-" not in row.s3_etag:
            md5_match = str(row.s3_etag == entry.md5).lower()
        final_status = row.status
        if (row.status == "COMPLETED" and row.completed_utc
                and parse_utc(row.completed_utc) > run_end + COMPLETION_GRACE):
            final_status = "COMPLETED_AFTER_RUN"
        prediction_info[row.prediction_id] = {
            "image_id": entry.image_id if entry is not None else "",
            "e2e_ms": e2e,
            "md5_match": md5_match,
            "final_status": final_status,
            "filename": row.filename,
        }

    rows = []
    for row in invocations.itertuples():
        prediction_id = request_to_prediction.get(row.request_id, "")
        info = prediction_info.get(prediction_id, {})
        if row.failure:
            status = row.failure
        elif request_kind.get(row.request_id) == "completed":
            status = "COMPLETED"
        elif request_kind.get(row.request_id) == "already_completed":
            status = "DUPLICATE_SKIPPED"
        else:
            status = "NO_PREDICTION"
        billed = to_float(row.billed_ms)
        cold_total = math.nan
        if row.cold_classification == "cold":
            cold_total = sum(
                0 if math.isnan(value) else value
                for value in (row.init_timeout_ms, to_float(row.init_ms), to_float(row.duration_ms))
            )
        rows.append({
            "run_id": run_id,
            "memory_mb": memory_mb,
            "git_sha": run.get("git_sha", ""),
            "image_id": info.get("image_id", ""),
            "prediction_id": prediction_id,
            "lambda_request_id": row.request_id,
            "cold_classification": row.cold_classification,
            "duration_ms": row.duration_ms,
            "init_ms": row.init_ms,
            "billed_ms": row.billed_ms,
            "max_memory_mb": row.max_memory_mb,
            "status": status,
            "timestamp_utc": row.timestamp_utc,
            "log_stream": row.log_stream,
            "cold_evidence": row.cold_evidence,
            "init_status": row.init_status,
            "init_timeout_ms": "" if math.isnan(row.init_timeout_ms) else round(row.init_timeout_ms, 2),
            "cold_total_ms": "" if math.isnan(cold_total) else round(cold_total, 2),
            "gb_seconds": "" if math.isnan(billed) else round(memory_mb / 1024 * billed / 1000, 6),
            "e2e_ms": "" if (status != "COMPLETED"
                             or info.get("final_status") != "COMPLETED"
                             or math.isnan(info.get("e2e_ms", math.nan)))
                      else round(info["e2e_ms"]),
            "md5_match": info.get("md5_match", ""),
            "error_type": row.error_type,
        })

    unmatched = [
        pid for pid, info in prediction_info.items()
        if pid and not info["image_id"]
    ]
    if unmatched and not manifest.empty:
        print(f"WARNING {run_id}: {len(unmatched)} prediction(s) whose filename is not in the manifest")

    pred_frame = pd.DataFrame([
        {"run_id": run_id, "memory_mb": memory_mb, "prediction_id": pid,
         "final_status": info["final_status"]}
        for pid, info in prediction_info.items()
    ])
    if pred_frame.empty:
        # No DynamoDB export: fall back to predictions seen in the logs.
        seen = {pid for pid in request_to_prediction.values() if pid}
        pred_frame = pd.DataFrame([
            {"run_id": run_id, "memory_mb": memory_mb, "prediction_id": pid,
             "final_status": "COMPLETED"}
            for pid in sorted(seen)
        ])
        print(f"NOTE {run_id}: no predictions export; counting completed IDs from logs only")
    return pd.DataFrame(rows, columns=RUN_COLUMNS), pred_frame


def stat(values, fn):
    values = [v for v in values if not math.isnan(v)]
    return round(float(fn(values)), 1) if values else ""


def mean_or_blank(values):
    values = [v for v in values if not math.isnan(v)]
    return float(np.mean(values)) if values else ""


def bootstrap_median_ci(values, level=0.95):
    """Percentile bootstrap CI of the median (fixed seed, reproducible)."""
    values = np.array([v for v in values if not math.isnan(v)])
    if len(values) < 2:
        return "", ""
    rng = np.random.default_rng(0)
    medians = np.median(rng.choice(values, (BOOTSTRAP_SAMPLES, len(values))), axis=1)
    tail = (1 - level) / 2 * 100
    return round(float(np.percentile(medians, tail)), 1), round(float(np.percentile(medians, 100 - tail)), 1)


def summarise(invocations, predictions):
    rows = []
    for memory_mb, group in invocations.groupby("memory_mb"):
        preds = predictions[predictions["memory_mb"] == memory_mb] if not predictions.empty else pd.DataFrame()
        n_images = preds["prediction_id"].nunique() if not preds.empty else 0
        n_completed = (
            preds.drop_duplicates("prediction_id")["final_status"].eq("COMPLETED").sum()
            if not preds.empty else 0
        )
        duration = group["duration_ms"].map(to_float)
        completed = group["status"] == "COMPLETED"
        warm = group["cold_classification"] == "warm"
        cold = group["cold_classification"] == "cold"
        warm_ms = list(duration[warm & completed])
        cold_ms = list(duration[cold & completed])
        cold_init = list(group.loc[cold & completed, "init_ms"].map(to_float))
        cold_total = list(group.loc[cold & completed, "cold_total_ms"].map(to_float))
        # Model-load estimate only from cold starts whose init completed normally:
        # after a timed-out init, the handler duration also contains the re-run init.
        clean_cold = cold & completed & (group["init_status"] == "ok")
        clean_cold_ms = list(duration[clean_cold])
        e2e = list(group["e2e_ms"].map(to_float))
        gb = group["gb_seconds"].map(to_float).sum()
        peak = group["max_memory_mb"].map(to_float).max()

        p50 = stat(warm_ms, np.median)
        cold_mean = stat(cold_ms, np.mean)
        clean_cold_mean = stat(clean_cold_ms, np.mean)
        ci_low, ci_high = bootstrap_median_ci(warm_ms)
        gb_each = group["gb_seconds"].map(to_float)
        warm_gb = mean_or_blank(gb_each[warm & completed])
        cold_gb = mean_or_blank(gb_each[cold & completed])
        cold_e2e = list(group.loc[cold & completed, "e2e_ms"].map(to_float))

        def per_1000(cold_share):
            if warm_gb == "" or cold_gb == "":
                return ""
            return round(1000 * (cold_share * cold_gb + (1 - cold_share) * warm_gb), 1)
        rows.append({
            "memory_mb": memory_mb,
            "n_images": n_images,
            "n_invocations": len(group),
            "n_completed": int(n_completed),
            "success_rate": round(n_completed / n_images, 3) if n_images else "",
            "mean_latency_ms": stat(warm_ms, np.mean),
            "p50_ms": p50,
            "p95_ms": stat(warm_ms, lambda v: np.percentile(v, 95)),
            "peak_memory_mb": "" if math.isnan(peak) else int(peak),
            "gb_seconds_per_success": round(gb / n_completed, 4) if n_completed else "",
            "n_warm": int((warm & completed).sum()),
            "n_cold": int((cold & completed).sum()),
            "n_unknown": int((group["cold_classification"] == "unknown").sum()),
            "n_init_timeouts": int(group["init_status"].isin(["timeout", "timeout_then_ok"]).sum()),
            "cold_mean_duration_ms": cold_mean,
            "cold_mean_init_ms": stat(cold_init, np.mean),
            "cold_mean_total_ms": stat(cold_total, np.mean),
            "model_load_est_ms": (
                round(clean_cold_mean - p50, 1)
                if clean_cold_mean != "" and p50 != "" else ""
            ),
            "e2e_p50_ms": stat(e2e, np.median),
            "e2e_p95_ms": stat(e2e, lambda v: np.percentile(v, 95)),
            "n_timeouts": int((group["status"] == "TIMEOUT").sum()),
            "n_oom": int((group["status"] == "OOM").sum()),
            "n_errors": int(group["status"].isin(["ERROR", "CRASH"]).sum()),
            "headroom_pct": "" if math.isnan(peak) else round(100 * (1 - peak / memory_mb), 1),
            "warm_min_ms": stat(warm_ms, np.min),
            "warm_max_ms": stat(warm_ms, np.max),
            "p50_ci_low_ms": ci_low,
            "p50_ci_high_ms": ci_high,
            "warm_gb_s_per_invocation": "" if warm_gb == "" else round(warm_gb, 4),
            "cold_gb_s_per_invocation": "" if cold_gb == "" else round(cold_gb, 3),
            "gb_s_per_1000_cold_1_in_8": per_1000(COLD_SHARE_MIX),
            "gb_s_per_1000_all_cold": per_1000(1.0),
            "cold_e2e_mean_ms": stat(cold_e2e, np.mean),
            "runs": ";".join(sorted(group["run_id"].unique())),
        })
    return pd.DataFrame(rows, columns=SUMMARY_COLUMNS).sort_values(
        "memory_mb", ascending=False
    )


def main() -> None:
    manifest = read_csv(MANIFEST_CSV)
    if manifest.empty:
        print(f"NOTE: {MANIFEST_CSV.name} not found; image_id will be empty")

    all_runs, all_preds = [], []
    for run in load_runs():
        if (run.get("include") or "yes").strip().lower() == "no":
            continue
        invocations, predictions = build_run(run, manifest)
        if not invocations.empty:
            all_runs.append(invocations)
            all_preds.append(predictions)

    if not all_runs:
        raise SystemExit("No run data found in results/raw/")

    invocations = pd.concat(all_runs, ignore_index=True)
    predictions = pd.concat(all_preds, ignore_index=True)
    summary = summarise(invocations, predictions)

    invocations.to_csv(RESULTS_DIR / "performance_runs.csv", index=False, quoting=csv.QUOTE_MINIMAL)
    summary.to_csv(RESULTS_DIR / "memory_summary.csv", index=False)

    print(f"Wrote {len(invocations)} invocations and {len(summary)} memory settings")
    with pd.option_context("display.width", 200, "display.max_columns", 12):
        print(summary[[
            "memory_mb", "n_images", "n_completed", "n_invocations",
            "p50_ms", "p95_ms", "n_cold", "cold_mean_duration_ms",
            "peak_memory_mb", "gb_seconds_per_success",
        ]].to_string(index=False))


if __name__ == "__main__":
    main()
