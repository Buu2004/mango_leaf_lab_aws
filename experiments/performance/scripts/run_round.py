"""Run one memory setting of the experiment end to end in your own AWS account.

Usage (from the scripts folder, after `. .\\env.ps1`):
    python run_round.py --run-id P1 --memory 3008
    python run_round.py --run-id P2 --memory 2048
    ...
    python run_round.py --drain      # process leftover messages at 3008 MB
    python run_round.py --restore    # back to the 3008 MB baseline, mapping off

What one round does:
  1. Pre-check: mapping disabled, queue empty, image digest and timeout unchanged.
  2. Set Lambda memory, and change the function description so that every
     round starts from fresh execution environments (comparable cold starts).
  3. Enable the SQS mapping and wait until it is Enabled.
  4. Ask you to upload the smoke image (image_001), wait until it completes.
  5. Ask you to upload the remaining images (image_002 ... image_016), wait
     until all complete. Every test image is uploaded exactly once per round.
  6. ALWAYS disable the mapping, even after an error or Ctrl+C.
  7. Post-check and append the run to results/runs.csv.

The round stops early (and disables the mapping) as soon as any prediction of
this round becomes RETRYING or FAILED: per the guide, a failure is a result,
and no further images are uploaded at that memory setting.
"""

import argparse
import time
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Attr
from botocore.exceptions import BotoCoreError, ClientError

from common import (
    FUNCTION_NAME,
    add_aws_args,
    append_run,
    aws_session,
    dataset_fingerprint,
    git_sha,
    iso_utc,
    load_runs,
    now_utc,
    RUNS_CSV,
)
from preflight import check_environment, print_checks

BASELINE_MEMORY = 3008
MAPPING_WAIT_S = 180
POLL_S = 10
NETWORK_RETRY_S = 10
NETWORK_RETRIES = 60  # keep trying for ~10 minutes when the connection drops


def stamp():
    return datetime.now().strftime("%H:%M:%S")


def mapping_uuid(lam):
    mappings = lam.list_event_source_mappings(FunctionName=FUNCTION_NAME)["EventSourceMappings"]
    if len(mappings) != 1:
        raise SystemExit(f"Expected exactly one SQS mapping, found {len(mappings)}")
    return mappings[0]["UUID"]


def set_mapping(lam, uuid, enabled):
    """Switch the SQS mapping and wait for the new state.

    Retries while the mapping is transitioning and while the network is down
    (about 10 minutes), because leaving the mapping enabled is the one thing
    this script must never do silently.
    """
    target = "Enabled" if enabled else "Disabled"
    for attempt in range(NETWORK_RETRIES):
        try:
            lam.update_event_source_mapping(UUID=uuid, Enabled=enabled)
            break
        except ClientError as error:
            code = error.response["Error"]["Code"]
            if code not in ("ResourceConflictException", "ResourceInUseException"):
                raise
            time.sleep(3)  # mapping still transitioning
        except BotoCoreError as error:
            print(f"{stamp()}  cannot reach AWS ({type(error).__name__}); "
                  f"retrying to set mapping {target}...")
            time.sleep(NETWORK_RETRY_S)
    else:
        raise RuntimeError(f"Could not set mapping to {target}")
    deadline = time.monotonic() + MAPPING_WAIT_S
    while time.monotonic() < deadline:
        try:
            state = lam.get_event_source_mapping(UUID=uuid)["State"]
        except BotoCoreError:
            time.sleep(NETWORK_RETRY_S)
            continue
        if state == target:
            print(f"{stamp()}  SQS mapping: {state}")
            return
        time.sleep(3)
    raise RuntimeError(f"Mapping did not reach {target}")


def update_function(lam, memory, description):
    lam.update_function_configuration(
        FunctionName=FUNCTION_NAME, MemorySize=memory, Description=description
    )
    lam.get_waiter("function_updated").wait(FunctionName=FUNCTION_NAME)
    config = lam.get_function_configuration(FunctionName=FUNCTION_NAME)
    print(f"{stamp()}  Lambda memory = {config['MemorySize']} MB, "
          f"update status = {config['LastUpdateStatus']}")
    return config


def round_predictions(table, start):
    """All prediction records created since `start` (this round's uploads)."""
    items, kwargs = [], {"FilterExpression": Attr("createdAt").gte(start.isoformat())}
    while True:
        page = table.scan(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def wait_for(table, start, expected, max_minutes):
    """Wait until `expected` predictions of this round are COMPLETED.

    Returns "ok", "failed" (a RETRYING/FAILED record appeared) or "timeout".
    """
    deadline = time.monotonic() + max_minutes * 60
    last = None
    while time.monotonic() < deadline:
        counts = {}
        try:
            items = round_predictions(table, start)
        except BotoCoreError as error:
            print(f"{stamp()}  cannot reach AWS ({type(error).__name__}); retrying...")
            time.sleep(NETWORK_RETRY_S)
            continue
        for item in items:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        summary = "  ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no records yet"
        if summary != last:
            print(f"{stamp()}  {summary}  (target COMPLETED={expected})")
            last = summary
        if counts.get("RETRYING") or counts.get("FAILED"):
            return "failed"
        if counts.get("COMPLETED", 0) >= expected:
            return "ok"
        time.sleep(POLL_S)
    return "timeout"


def queue_depth(session):
    sqs = session.client("sqs")
    url = sqs.get_queue_url(QueueName="mango-leaf-lab-uploads")["QueueUrl"]
    attrs = sqs.get_queue_attributes(
        QueueUrl=url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible",
                        "ApproximateNumberOfMessagesDelayed"],
    )["Attributes"]
    return sum(int(value) for value in attrs.values())


def run_round(args, session):
    lam = session.client("lambda")
    known = {row["run_id"].strip() for row in load_runs()} if RUNS_CSV.is_file() else set()
    if args.run_id in known and not args.allow_rerun:
        raise SystemExit(f"{args.run_id} is already in results/runs.csv. "
                         "Use a new run_id (e.g. P2b) or --allow-rerun.")

    print(f"=== Round {args.run_id}: {args.memory} MB ===")
    checks, out, digest = check_environment(session, args.run_id, "before",
                                            expect_digest=args.expect_digest)
    if not print_checks(checks, out):
        raise SystemExit("Pre-check failed: nothing was changed. Fix the FAIL lines first "
                         "(leftover messages: python run_round.py --drain).")

    update_function(lam, args.memory, f"perf {args.run_id} {iso_utc(now_utc())}")
    checks, out, _ = check_environment(session, args.run_id, "snapshot",
                                       expect_memory=args.memory, expect_digest=digest)
    if not print_checks(checks, out):
        raise SystemExit("Configuration check failed after the update; mapping was not enabled.")

    env = lam.get_function_configuration(FunctionName=FUNCTION_NAME)["Environment"]["Variables"]
    table = session.resource("dynamodb").Table(env["PREDICTIONS_TABLE"])
    uuid = mapping_uuid(lam)

    start = now_utc()
    outcome, note = "ok", ""
    disable_error = None
    try:
        set_mapping(lam, uuid, True)
        expected = 0
        if not args.no_smoke:
            input(f"\n>>> Upload the smoke image ({args.smoke_image}) at http://localhost:8000, "
                  "then press Enter... ")
            expected = 1
            outcome = wait_for(table, start, expected, args.max_wait)
            if outcome != "ok":
                note = f"smoke test {outcome}"
        if outcome == "ok":
            batch = args.images if args.images is not None else (16 if args.no_smoke else 15)
            first = 1 if args.no_smoke else 2
            input(f"\n>>> Upload {batch} images in one batch "
                  f"(image_{first:03d} ... image_{first + batch - 1:03d}), then press Enter... ")
            expected += batch
            outcome = wait_for(table, start, expected, args.max_wait)
            if outcome != "ok":
                note = f"main batch {outcome}"
    except KeyboardInterrupt:
        outcome, note = "interrupted", "stopped with Ctrl+C"
        print("\nInterrupted.")
    except Exception as error:  # e.g. AWS errors: record the run, then re-raise below
        outcome, note = "error", f"script error: {type(error).__name__}"
        print(f"\n{stamp()}  ERROR: {error}")
    finally:
        end = now_utc()
        print(f"{stamp()}  Disabling the SQS mapping...")
        try:
            set_mapping(lam, uuid, False)
        except Exception as error:
            disable_error = error

    append_run({
        "run_id": args.run_id,
        "memory_mb": args.memory,
        "start_utc": iso_utc(start),
        "end_utc": iso_utc(end),
        "git_sha": git_sha(),
        "image_digest": digest,
        "dataset_version": dataset_fingerprint(),
        "include": "yes",
        "notes": note,
    })
    print(f"Recorded {args.run_id} in results/runs.csv ({iso_utc(start)} -> {iso_utc(end)})")

    if disable_error is not None:
        print("\n" + "!" * 72)
        print("!! THE SQS MAPPING COULD NOT BE DISABLED. Disable it as soon as AWS is reachable:")
        print(f"!!   aws lambda update-event-source-mapping --uuid {uuid} --no-enabled")
        print(f"!! Error: {disable_error}")
        print("!" * 72)
        raise SystemExit(1)

    time.sleep(5)
    checks, out, _ = check_environment(session, args.run_id, "after",
                                       expect_memory=args.memory, expect_digest=digest)
    clean = print_checks(checks, out)

    print()
    if outcome == "ok":
        print(f"Round {args.run_id} finished: all {expected} predictions COMPLETED.")
    else:
        print(f"Round {args.run_id} stopped: {note}. This is a result, keep the evidence.")
    if not clean:
        print("Messages are still in the queue. Before the next round run: python run_round.py --drain")
    print("Next (wait ~5 minutes for CloudWatch, and within 7 days):")
    print(f"  python fetch_logs.py --run-id {args.run_id}")
    print(f"  python fetch_predictions.py --run-id {args.run_id}")


def drain(args, session):
    """Let leftover messages finish at the baseline memory, outside any run window."""
    lam = session.client("lambda")
    print(f"=== Drain: processing leftover queue messages at {BASELINE_MEMORY} MB ===")
    print("Note: a failed message only becomes visible again after the 720 s visibility timeout.")
    update_function(lam, BASELINE_MEMORY, f"drain {iso_utc(now_utc())}")
    uuid = mapping_uuid(lam)
    try:
        set_mapping(lam, uuid, True)
        deadline = time.monotonic() + args.max_wait * 60
        while time.monotonic() < deadline:
            depth = queue_depth(session)
            print(f"{stamp()}  messages left (visible + in-flight + delayed) = {depth}")
            if depth == 0:
                break
            time.sleep(30)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    finally:
        set_mapping(lam, uuid, False)
    checks, out, _ = check_environment(session, "DRAIN", "after")
    print_checks(checks, out)


def restore(args, session):
    lam = session.client("lambda")
    print(f"=== Restore baseline: {BASELINE_MEMORY} MB, mapping disabled ===")
    update_function(lam, BASELINE_MEMORY, "baseline")
    uuid = mapping_uuid(lam)
    if lam.get_event_source_mapping(UUID=uuid)["State"] != "Disabled":
        set_mapping(lam, uuid, False)
    checks, out, _ = check_environment(session, "FINAL", "after", expect_memory=BASELINE_MEMORY)
    print_checks(checks, out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-id", help="e.g. P1")
    mode.add_argument("--drain", action="store_true", help="Process leftover messages at 3008 MB")
    mode.add_argument("--restore", action="store_true", help="Restore 3008 MB, mapping disabled")
    parser.add_argument("--memory", type=int, help="Lambda memory in MB for this round")
    parser.add_argument("--images", type=int, default=None,
                        help="Images in the main batch (default: 15 after the smoke image, 16 without it)")
    parser.add_argument("--smoke-image", default="image_001.jpg")
    parser.add_argument("--no-smoke", action="store_true")
    parser.add_argument("--expect-digest", help="Approved image digest (default: current)")
    parser.add_argument("--max-wait", type=int, default=20,
                        help="Minutes to wait per phase before giving up (default 20)")
    parser.add_argument("--allow-rerun", action="store_true")
    add_aws_args(parser)
    args = parser.parse_args()

    session = aws_session(args)
    if args.drain:
        drain(args, session)
    elif args.restore:
        restore(args, session)
    else:
        if not args.memory:
            parser.error("--memory is required with --run-id")
        run_round(args, session)


if __name__ == "__main__":
    main()
