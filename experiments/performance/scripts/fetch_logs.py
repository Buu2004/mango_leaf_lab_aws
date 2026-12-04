"""Export the worker's CloudWatch evidence for one run (read-only).

Usage:
    python fetch_logs.py --run-id P2
    python fetch_logs.py --run-id P2 --start 2026-12-05T06:00:00Z --end 2026-12-05T06:20:00Z

Writes three files under results/raw/:
    <run>_reports.csv   one row per Lambda REPORT line (one per invocation)
    <run>_events.csv    worker log lines that link invocations to predictions,
                        plus failure, timeout and INIT telemetry lines
    <run>_streams.csv   creation time of every log stream seen; a new log
                        stream means a new execution environment

Wait a few minutes after the run before exporting: CloudWatch delivery
can lag, and an incomplete export would bias every average.
"""

import argparse
import re
import time
from datetime import datetime, timedelta, timezone

from common import (
    LOG_GROUP,
    RAW_DIR,
    add_aws_args,
    aws_session,
    iso_utc,
    run_window,
    write_csv,
)

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

REPORT_QUERY = """
filter @type = "REPORT"
| fields @timestamp, @requestId, @logStream, @duration, @billedDuration,
         @memorySize, @maxMemoryUsed, @initDuration, @message
| sort @timestamp asc
| limit 10000
"""

EVENT_QUERY = r"""
fields @timestamp, @requestId, @logStream, @message
| filter @message like /Prediction .* completed|already completed|Failed to process SQS message|Could not update failed prediction|Task timed out|INIT_START|INIT_REPORT|Runtime\.|Ignoring S3 event|MemoryError|Killed/
| sort @timestamp asc
| limit 10000
"""

# Python runtime text format: "[LEVEL]\t<timestamp>\t<request id>\t<message>"
TEXT_LINE = re.compile(rf"^\[(\w+)\]\t(\S+)\t({UUID})\t(.*)", re.S)

EVENT_PATTERNS = [
    ("already_completed", re.compile(rf"Prediction ({UUID}) already completed")),
    ("completed", re.compile(rf"Prediction ({UUID}) completed")),
    ("failed", re.compile(r"Failed to process SQS message")),
    ("fail_update_error", re.compile(rf"Could not update failed prediction ({UUID})")),
    ("timeout", re.compile(r"Task timed out after ([\d.]+) seconds")),
    ("init_report", re.compile(r"INIT_REPORT")),
    ("init_start", re.compile(r"INIT_START")),
    ("ignored", re.compile(r"Ignoring S3 event")),
    ("runtime_error", re.compile(r"Runtime\.\w+|MemoryError|Killed")),
]

REPORT_FIELDS = [
    "timestamp_utc", "request_id", "log_stream", "duration_ms", "billed_ms",
    "memory_size_mb", "max_memory_mb", "init_ms", "report_status", "error_type",
]
EVENT_FIELDS = [
    "timestamp_utc", "request_id", "log_stream", "kind", "prediction_id", "detail",
]
STREAM_FIELDS = ["log_stream", "creation_utc", "first_event_utc"]


def run_query(logs, query, start, end):
    query_id = logs.start_query(
        logGroupName=LOG_GROUP,
        startTime=int(start.timestamp()),
        endTime=int(end.timestamp()) + 1,
        queryString=query,
        limit=10000,
    )["queryId"]
    while True:
        result = logs.get_query_results(queryId=query_id)
        if result["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            break
        time.sleep(1.5)
    if result["status"] != "Complete":
        raise SystemExit(f"Logs Insights query ended with status {result['status']}")
    rows = [
        {cell["field"]: cell["value"] for cell in row}
        for row in result["results"]
    ]
    if len(rows) >= 10000:
        print("WARNING: 10,000-row limit reached; narrow the time window.")
    return rows


def insights_time(value: str) -> str:
    # Logs Insights returns "YYYY-MM-DD HH:MM:SS.mmm" in UTC.
    parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
    return iso_utc(parsed.replace(tzinfo=timezone.utc))


def number(value):
    return "" if value in (None, "") else value


def megabytes(message, label, field_value):
    """Memory in MB. Prefer the REPORT text ("Max Memory Used: 872 MB");
    the Logs Insights fields @memorySize/@maxMemoryUsed are in bytes."""
    found = re.search(rf"{label}: (\d+) MB", message)
    if found:
        return found.group(1)
    if field_value in (None, ""):
        return ""
    value = float(field_value)
    return str(round(value / 1_000_000)) if value > 100_000 else field_value


def parse_report(row):
    message = row.get("@message", "")
    status = re.search(r"Status: (\w+)", message)
    error_type = re.search(r"Error Type: (\S+)", message)
    return {
        "timestamp_utc": insights_time(row["@timestamp"]),
        "request_id": row.get("@requestId", ""),
        "log_stream": row.get("@logStream", ""),
        "duration_ms": number(row.get("@duration")),
        "billed_ms": number(row.get("@billedDuration")),
        "memory_size_mb": megabytes(message, "Memory Size", row.get("@memorySize")),
        "max_memory_mb": megabytes(message, "Max Memory Used", row.get("@maxMemoryUsed")),
        "init_ms": number(row.get("@initDuration")),
        "report_status": status.group(1) if status else "",
        "error_type": error_type.group(1) if error_type else "",
    }


def parse_event(row):
    message = row.get("@message", "")
    request_id = row.get("@requestId", "")
    body = message
    match = TEXT_LINE.match(message)
    if match:
        request_id = request_id or match.group(3)
        body = match.group(4)
    elif not request_id:
        found = re.search(UUID, message)
        # Platform lines such as "Task timed out" start with the request id.
        if found and "Prediction" not in message[: found.start()]:
            request_id = found.group(0)

    for kind, pattern in EVENT_PATTERNS:
        found = pattern.search(body)
        if not found:
            continue
        prediction_id = ""
        detail = ""
        if kind in ("completed", "already_completed", "fail_update_error"):
            prediction_id = found.group(1)
        elif kind == "timeout":
            detail = f"timeout_s={found.group(1)}"
        elif kind == "init_report":
            duration = re.search(r"Init Duration: ([\d.]+) ms", body)
            phase = re.search(r"Phase: (\w+)", body)
            status = re.search(r"Status: (\w+)", body)
            detail = ";".join(
                part for part in (
                    f"init_ms={duration.group(1)}" if duration else "",
                    f"phase={phase.group(1)}" if phase else "",
                    f"status={status.group(1)}" if status else "",
                ) if part
            )
        elif kind == "runtime_error":
            detail = found.group(0)
        # Keep only parsed fields: raw lines may contain user IDs in S3 keys.
        return {
            "timestamp_utc": insights_time(row["@timestamp"]),
            "request_id": request_id,
            "log_stream": row.get("@logStream", ""),
            "kind": kind,
            "prediction_id": prediction_id,
            "detail": detail,
        }
    return None


def stream_info(logs, names):
    rows = []
    for name in sorted(names):
        response = logs.describe_log_streams(
            logGroupName=LOG_GROUP, logStreamNamePrefix=name, limit=5
        )
        match = next(
            (item for item in response["logStreams"] if item["logStreamName"] == name),
            None,
        )
        def millis(key):
            if not match or key not in match:
                return ""
            return iso_utc(datetime.fromtimestamp(match[key] / 1000, timezone.utc))
        rows.append({
            "log_stream": name,
            "creation_utc": millis("creationTime"),
            "first_event_utc": millis("firstEventTimestamp"),
        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--start", help="UTC start (overrides runs.csv)")
    parser.add_argument("--end", help="UTC end (overrides runs.csv)")
    parser.add_argument(
        "--pad-seconds", type=int, default=60,
        help="Extra seconds on both sides of the window (default 60)",
    )
    add_aws_args(parser)
    args = parser.parse_args()

    start, end = run_window(args)
    pad = timedelta(seconds=args.pad_seconds)
    logs = aws_session(args).client("logs")

    print(f"Querying {LOG_GROUP} from {iso_utc(start - pad)} to {iso_utc(end + pad)}")
    reports = [parse_report(row) for row in run_query(logs, REPORT_QUERY, start - pad, end + pad)]
    events = [
        parsed for parsed in (
            parse_event(row) for row in run_query(logs, EVENT_QUERY, start - pad, end + pad)
        ) if parsed
    ]
    streams = stream_info(
        logs, {row["log_stream"] for row in reports + events if row["log_stream"]}
    )

    write_csv(RAW_DIR / f"{args.run_id}_reports.csv", reports, REPORT_FIELDS)
    write_csv(RAW_DIR / f"{args.run_id}_events.csv", events, EVENT_FIELDS)
    write_csv(RAW_DIR / f"{args.run_id}_streams.csv", streams, STREAM_FIELDS)

    completed = sum(1 for row in events if row["kind"] == "completed")
    print(f"{len(reports)} REPORT lines, {completed} 'completed' lines, "
          f"{len(streams)} log streams")
    print("Cross-check the REPORT count with the Lambda Invocations metric "
          "for the same window before analysing.")


if __name__ == "__main__":
    main()
