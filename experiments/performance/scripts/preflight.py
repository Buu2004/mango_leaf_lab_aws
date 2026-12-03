"""Read-only snapshot and safety check of the shared worker before/after a run.

Usage:
    python preflight.py --run-id P2 --phase before --expect-memory 2048
    python preflight.py --run-id P2 --phase after

It never changes AWS. It records the Lambda configuration, image digest,
SQS mapping state and queue depths to results/configs/, and prints
PASS / WARN / FAIL lines so you can tell the coordinator whether the
environment is clean before the next memory setting.

Exit code is 1 when any check FAILs.
"""

import argparse
import json

from botocore.exceptions import ClientError

from common import (
    CONFIG_DIR,
    DLQ_NAME,
    FUNCTION_NAME,
    QUEUE_NAME,
    add_aws_args,
    aws_session,
    iso_utc,
    now_utc,
)

QUEUE_ATTRIBUTES = [
    "ApproximateNumberOfMessages",
    "ApproximateNumberOfMessagesNotVisible",
    "ApproximateNumberOfMessagesDelayed",
    "VisibilityTimeout",
    "RedrivePolicy",
]


def queue_snapshot(sqs, name):
    try:
        url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
        attributes = sqs.get_queue_attributes(
            QueueUrl=url, AttributeNames=QUEUE_ATTRIBUTES
        )["Attributes"]
        return {"name": name, **attributes}
    except ClientError as error:
        return {"name": name, "error": error.response["Error"]["Code"]}


def check_environment(session, run_id, phase, expect_memory=None, expect_digest=None):
    """Snapshot the worker, mapping and queues; save JSON; return (checks, path).

    checks is a list of (level, message) with level PASS / WARN / FAIL / INFO.
    phase "before"/"after" require the SQS mapping to be Disabled.
    """
    lam = session.client("lambda")
    sqs = session.client("sqs")

    taken_at = now_utc()
    config = lam.get_function_configuration(FunctionName=FUNCTION_NAME)

    resolved_image = ""
    try:
        code = lam.get_function(FunctionName=FUNCTION_NAME)["Code"]
        resolved_image = code.get("ResolvedImageUri") or code.get("ImageUri", "")
    except ClientError as error:
        resolved_image = f"unavailable ({error.response['Error']['Code']})"

    digest = ""
    if "@sha256:" in resolved_image:
        digest = "sha256:" + resolved_image.split("@sha256:", 1)[1]
    elif config.get("CodeSha256"):
        digest = "sha256:" + config["CodeSha256"]

    mappings = lam.list_event_source_mappings(
        FunctionName=FUNCTION_NAME
    )["EventSourceMappings"]

    snapshot = {
        "run_id": run_id,
        "phase": phase,
        "taken_at_utc": iso_utc(taken_at),
        "region": session.region_name,
        "function": {
            "name": config["FunctionName"],
            "memory_mb": config["MemorySize"],
            "timeout_s": config["Timeout"],
            "architectures": config.get("Architectures"),
            "package_type": config.get("PackageType"),
            "state": config.get("State"),
            "last_update_status": config.get("LastUpdateStatus"),
            "last_modified": config.get("LastModified"),
            "description": config.get("Description", ""),
            "ephemeral_storage_mb": config.get("EphemeralStorage", {}).get("Size"),
            "environment_keys": sorted(
                config.get("Environment", {}).get("Variables", {})
            ),
            "image_digest": digest,
        },
        "mappings": [
            {
                "uuid": item["UUID"],
                "state": item["State"],
                "batch_size": item.get("BatchSize"),
                "maximum_concurrency": item.get("ScalingConfig", {}).get(
                    "MaximumConcurrency"
                ),
                "response_types": item.get("FunctionResponseTypes"),
            }
            for item in mappings
        ],
        "queue": queue_snapshot(sqs, QUEUE_NAME),
        "dlq": queue_snapshot(sqs, DLQ_NAME),
    }

    checks = []

    def check(level_if_bad, ok, message):
        checks.append(("PASS" if ok else level_if_bad, message))

    function = snapshot["function"]
    check("FAIL", function["last_update_status"] == "Successful",
          f"LastUpdateStatus = {function['last_update_status']}")
    if expect_memory:
        check("FAIL", function["memory_mb"] == expect_memory,
              f"MemorySize = {function['memory_mb']} (expected {expect_memory})")
    else:
        checks.append(("INFO", f"MemorySize = {function['memory_mb']}"))
    if expect_digest:
        check("FAIL", digest == expect_digest,
              f"Image digest = {digest or 'unknown'}")
    else:
        checks.append(("INFO", f"Image digest = {digest or 'unknown'}"))
    check("FAIL", function["timeout_s"] == 120,
          f"Timeout = {function['timeout_s']} s (controlled value 120)")
    check("FAIL", function["architectures"] == ["x86_64"],
          f"Architectures = {function['architectures']}")

    check("FAIL", len(mappings) == 1, f"{len(mappings)} SQS mapping(s) found")
    for item in snapshot["mappings"]:
        if phase in ("before", "after"):
            check("FAIL", item["state"] == "Disabled",
                  f"Mapping {item['uuid'][:8]} state = {item['state']}")
        else:
            checks.append(("INFO", f"Mapping {item['uuid'][:8]} state = {item['state']}"))
        check("FAIL", item["batch_size"] == 1, f"Batch size = {item['batch_size']}")
        check("FAIL", item["maximum_concurrency"] == 2,
              f"Maximum concurrency = {item['maximum_concurrency']}")

    queue = snapshot["queue"]
    if "error" in queue:
        checks.append(("WARN", f"Queue not readable: {queue['error']}"))
    else:
        backlog = (
            int(queue["ApproximateNumberOfMessages"])
            + int(queue["ApproximateNumberOfMessagesNotVisible"])
            + int(queue["ApproximateNumberOfMessagesDelayed"])
        )
        check("FAIL", backlog == 0,
              f"Upload queue backlog (visible + in-flight + delayed) = {backlog}")

    dlq = snapshot["dlq"]
    if "error" in dlq:
        checks.append(("WARN", f"DLQ not readable: {dlq['error']}"))
    else:
        checks.append(("INFO", f"DLQ visible messages = {dlq['ApproximateNumberOfMessages']} "
                               "(compare before vs after)"))

    snapshot["checks"] = [{"level": level, "message": message} for level, message in checks]

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = taken_at.strftime("%Y%m%dT%H%M%SZ")
    out = CONFIG_DIR / f"{run_id}_{phase}_{stamp}.json"
    out.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return checks, out, digest


def print_checks(checks, out) -> bool:
    for level, message in checks:
        print(f"[{level:4}] {message}")
    print(f"Saved {out}")
    return not any(level == "FAIL" for level, _ in checks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--phase",
        choices=["before", "after", "snapshot"],
        default="snapshot",
    )
    parser.add_argument("--expect-memory", type=int)
    parser.add_argument(
        "--expect-digest",
        help="Approved worker image digest, e.g. sha256:abc...",
    )
    add_aws_args(parser)
    args = parser.parse_args()

    checks, out, _ = check_environment(
        aws_session(args), args.run_id, args.phase,
        args.expect_memory, args.expect_digest,
    )
    if not print_checks(checks, out):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
