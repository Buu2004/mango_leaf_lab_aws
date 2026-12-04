"""Shared settings and helpers for the Member 2 performance experiment.

Every AWS call in these scripts is read-only. Changing Lambda memory and
enabling/disabling the SQS mapping is done by the coordinator, not here.
"""

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PROFILE = "mango-leaf-lab"
DEFAULT_REGION = "ap-southeast-2"
FUNCTION_NAME = "mango-leaf-lab-worker"
LOG_GROUP = "/aws/lambda/mango-leaf-lab-worker"
QUEUE_NAME = "mango-leaf-lab-uploads"
DLQ_NAME = "mango-leaf-lab-uploads-dlq"

PERF_DIR = Path(__file__).resolve().parents[1]
RESULTS_DIR = PERF_DIR / "results"
RAW_DIR = RESULTS_DIR / "raw"
CONFIG_DIR = RESULTS_DIR / "configs"
FIGURES_DIR = PERF_DIR / "figures"
RUNS_CSV = RESULTS_DIR / "runs.csv"
MANIFEST_CSV = RESULTS_DIR / "dataset_manifest.csv"

RUN_FIELDS = [
    "run_id",
    "memory_mb",
    "start_utc",
    "end_utc",
    "git_sha",
    "image_digest",
    "dataset_version",
    "include",
    "notes",
]


def add_aws_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        help=f"AWS CLI profile (default: {DEFAULT_PROFILE})",
    )
    parser.add_argument(
        "--region",
        default=DEFAULT_REGION,
        help=f"AWS Region (default: {DEFAULT_REGION})",
    )


def aws_session(args):
    import boto3

    return boto3.Session(
        profile_name=args.profile or None,
        region_name=args.region,
    )


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp. A value without an offset is taken as UTC."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_utc(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def load_runs() -> list[dict]:
    if not RUNS_CSV.is_file():
        raise SystemExit(
            f"{RUNS_CSV} not found. Create it with the header: "
            + ",".join(RUN_FIELDS)
        )
    with RUNS_CSV.open(newline="", encoding="utf-8-sig") as handle:
        rows = [
            row for row in csv.DictReader(handle)
            if (row.get("run_id") or "").strip()
        ]
    return rows


def get_run(run_id: str) -> dict:
    for row in load_runs():
        if row["run_id"].strip() == run_id:
            return row
    raise SystemExit(f"run_id {run_id!r} is not in {RUNS_CSV}")


def run_window(args) -> tuple[datetime, datetime]:
    """Time window from --start/--end, falling back to runs.csv."""
    run = None
    start = getattr(args, "start", None)
    end = getattr(args, "end", None)
    if not (start and end):
        run = get_run(args.run_id)
        start = start or run.get("start_utc", "")
        end = end or run.get("end_utc", "")
    if not (start and end):
        raise SystemExit(
            f"Run {args.run_id}: start_utc/end_utc are empty. "
            "Fill them in results/runs.csv or pass --start/--end."
        )
    start_dt, end_dt = parse_utc(start), parse_utc(end)
    if end_dt <= start_dt:
        raise SystemExit("end_utc must be later than start_utc")
    return start_dt, end_dt


def git_sha() -> str:
    import subprocess

    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PERF_DIR, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def dataset_fingerprint() -> str:
    """Same fingerprint make_manifest.py prints, read back from the manifest."""
    import hashlib

    if not MANIFEST_CSV.is_file():
        return ""
    with MANIFEST_CSV.open(newline="", encoding="utf-8-sig") as handle:
        hashes = [row["sha256"] for row in csv.DictReader(handle)]
    if not hashes:
        return ""
    return "sha256:" + hashlib.sha256("".join(hashes).encode()).hexdigest()[:12]


def append_run(row: dict) -> None:
    exists = RUNS_CSV.is_file() and RUNS_CSV.stat().st_size > 0
    RUNS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with RUNS_CSV.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RUN_FIELDS, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
