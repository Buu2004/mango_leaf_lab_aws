"""Run F2/F3 with the deployed baseline image and S3 fixture; no Docker rebuild.

start exits after enqueueing one new prediction. collect saves evidence and
restores baseline only after completion (F2) or FAILED + matching DLQ body (F3).
No source-queue receive, synthetic SQS events, purge, or record reset is used.
"""
import argparse
import base64
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import quote, unquote_plus

import ten_fault_recovery as engine
from deploy_local_worker import LabError

ROOT = engine.ROOT
COUNTS = {"F2": 2, "F3": 5}


def base():
    return ROOT / "lab-private/f2-f3-recovery"


def load(scenario):
    return engine.read_state(json.loads((base() / f"latest-{scenario}.json").read_text())["state"])


def empty(attrs):
    return all(int(attrs.get(key, 0)) == 0 for key in (
        "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible", "ApproximateNumberOfMessagesDelayed"))


def matches_dlq(message, state):
    try:
        body = json.loads(message["Body"])
        return any(event.get("s3", {}).get("bucket", {}).get("name") == state["bucket"] and
                   unquote_plus(event.get("s3", {}).get("object", {}).get("key", "")) == state["image_key"]
                   for event in body.get("Records", []))
    except (ValueError, TypeError):
        return False


def start(args):
    for active in (base() / "active.json", engine.base() / "active.json"):
        if active.exists():
            raise LabError(f"Experiment already active: {active}. Collect/restore it first.")
    aws, state = engine.preflight(args)
    mapping = aws.run("lambda", "get-event-source-mapping", "--uuid", state["mapping"], "--output", "json")
    if mapping["State"] != "Disabled":
        raise LabError("Mapping must be Disabled before starting F2/F3. Finish the previous run first.")
    config = state["configuration_before"]
    env = config.get("Environment", {}).get("Variables", {})
    if (env.get("MANGO_FAULT_TEST_ENABLED", "0") != "0" or
            env.get("MANGO_FAULT_TEST_PREDICTION_IDS", "") or
            env.get("MANGO_FAULT_TEST_FAIL_ATTEMPTS", "0") != "0"):
        raise LabError("Fault settings must be disabled before starting a new run.")
    baseline_file = ROOT / "lab-private/worker-image.txt"
    if state["baseline_image"] != baseline_file.read_text().strip():
        raise LabError("Deployed image does not match saved baseline worker-image.txt; review before testing.")
    if (mapping.get("BatchSize") != 1 or "ReportBatchItemFailures" not in mapping.get("FunctionResponseTypes", [])):
        raise LabError("Expected batch size 1 with ReportBatchItemFailures.")
    dlq_before = engine.queue_attributes(aws, state["dlq"])
    if args.scenario == "F3" and not empty(dlq_before):
        raise LabError("DLQ is not empty. Preserve/inspect its existing evidence first; no purge is performed.")
    print(f"Preflight OK: {args.scenario}, fail first {COUNTS[args.scenario]} receives, baseline limit=5, visibility=720s.", flush=True)
    if args.dry_run:
        print("DRY RUN: no AWS changes and no files created.")
        return
    directory = base() / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + args.scenario + "-" + state["prediction"][:8])
    directory.mkdir(parents=True)
    state.update(directory=str(directory), base_directory=str(base()), scenario=args.scenario,
                 injected_fail_attempts=COUNTS[args.scenario], dlq_before=dlq_before,
                 experimental_image=state["baseline_image"], mapping_before=mapping)
    pointer = {"state": str(directory / "state.json")}
    with (base() / "active.json").open("x") as handle:
        json.dump(pointer, handle)
    engine.save(base() / f"latest-{args.scenario}.json", pointer)
    engine.persist(state)
    try:
        template = ROOT / "infra/worker-runtime.yaml"
        shutil.copy2(template, directory / "baseline-runtime.yaml")
        shutil.copy2(__file__, directory / "runner-source.py")
        state["git_sha"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                          text=True, check=True).stdout.strip()
        state.update(mutated=True, phase="configuring")
        engine.persist(state)
        engine.deploy(aws, state, state["baseline_image"], COUNTS[args.scenario], False)
        # Warmup without predictions: documented separately from experiment invocations.
        warmup = aws.run("lambda", "invoke", "--function-name", state["worker"], "--cli-binary-format",
                         "raw-in-base64-out", "--payload", '{"Records":[]}', "--log-type", "Tail",
                         "--cli-read-timeout", "180", "--cli-connect-timeout", "10",
                         str(directory / "warmup-response.json"), "--output", "json")
        (directory / "warmup-log.txt").write_text(base64.b64decode(warmup.get("LogResult", "")).decode())
        if warmup.get("FunctionError"):
            raise LabError("Warmup failed; inspect warmup-log.txt before testing.")
        function = aws.run("lambda", "get-function-configuration", "--function-name", state["worker"], "--output", "json")
        engine.save(directory / "fault-config.json", function)
        actual_env = function["Environment"]["Variables"]
        expected = {"MANGO_FAULT_TEST_ENABLED": "1", "MANGO_FAULT_TEST_PREDICTION_IDS": state["prediction"],
                    "MANGO_FAULT_TEST_FAIL_ATTEMPTS": str(COUNTS[args.scenario])}
        if any(actual_env.get(key) != value for key, value in expected.items()):
            raise LabError("Worker fault configuration does not match the requested scenario.")
        created = engine.utc()
        item = {"predictionId": {"S": state["prediction"]}, "userId": state["source_item"]["userId"],
                "createdAt": {"S": created}, "filename": {"S": args.scenario.lower() + "-recovery.jpg"},
                "imageKey": {"S": state["image_key"]}, "contentType": state["source_item"]["contentType"],
                "status": {"S": "PENDING_UPLOAD"}, "experimentId": {"S": directory.name},
                "sourcePredictionId": {"S": state["source_prediction"]}}
        state["start_ms"] = int(time.time() * 1000)
        engine.persist(state)
        aws.run("dynamodb", "put-item", "--table-name", state["table"], "--item", json.dumps(item),
                "--condition-expression", "attribute_not_exists(predictionId)", "--output", "json")
        result = aws.run("s3api", "copy-object", "--bucket", state["bucket"], "--key", state["image_key"],
                         "--copy-source", quote(f"{state['bucket']}/{state['source_key']}", safe="/"),
                         "--copy-source-if-match", state["source_head"]["ETag"], "--output", "json")
        if "CopyObjectResult" not in result:
            raise LabError("S3 copy did not return a confirmed result.")
        engine.save(directory / "copy-result.json", result)
        state.update(phase="running", submitted_utc=created)
        engine.persist(state)
        engine.set_mapping(aws, state, True)
        print(f"STARTED {args.scenario}: {state['prediction']}\nEvidence: {directory}", flush=True)
        print("You may close the terminal/FE. AWS continues processing. Run collect later to restore baseline.")
    except BaseException:
        state["phase"] = "start_failed"
        engine.persist(state)
        try:
            engine.restore(aws, state)
        except Exception as error:
            print(f"RESTORE FAILED: {error}. Saved state: {directory / 'state.json'}", file=sys.stderr)
        raise


def summarize(state, item, events):
    summary = engine.summarize(state, item, events)
    summary.pop("exact_ten_failures_then_receive_11", None)
    count = state["injected_fail_attempts"]
    matches = []
    for event in events:
        match = re.search(r"(ATTEMPT|FAULT_TEST) utc=(\S+) prediction=" + re.escape(state["prediction"])
                          + r" receive_count=(\d+)", event["message"])
        if match:
            matches.append((match[1], int(match[3])))
    attempts = [number for kind, number in matches if kind == "ATTEMPT"]
    faults = [number for kind, number in matches if kind == "FAULT_TEST"]
    wanted_attempts = list(range(1, count + (2 if state["scenario"] == "F2" else 1)))
    summary.update(scenario=state["scenario"], configured_fail_attempts=count,
                   expected_fault_sequence_observed=faults == list(range(1, count + 1)),
                   expected_attempt_sequence_observed=attempts == wanted_attempts,
                   dlq_verified=bool(state.get("dlq_verified")),
                   failed_utc=item.get("updatedAt", {}).get("S", "") if summary["final_status"] == "FAILED" else "")
    summary["scenario_passed"] = (summary["expected_fault_sequence_observed"] and
                                   summary["expected_attempt_sequence_observed"] and
                                   ((state["scenario"] == "F2" and summary["final_status"] == "COMPLETED") or
                                    (state["scenario"] == "F3" and summary["final_status"] == "FAILED" and summary["dlq_verified"])))
    return summary


def verify_dlq(aws, state):
    """Read DLQ only; preserve message, no deletion/redrive/purge."""
    if state.get("dlq_verified"):
        return
    result = aws.run("sqs", "receive-message", "--queue-url", state["dlq"], "--max-number-of-messages", "10",
                     "--visibility-timeout", "30", "--wait-time-seconds", "5",
                     "--message-system-attribute-names", "All", "--output", "json")
    messages = result.get("Messages", [])
    # Receipt handles are unnecessary for evidence and must not be accidentally reused.
    evidence = [{k: v for k, v in message.items() if k != "ReceiptHandle"} for message in messages]
    path = Path(state["directory"]) / ("dlq-observation-" + str(int(time.time() * 1000)) + ".json")
    engine.save(path, evidence)
    for message in messages:
        if matches_dlq(message, state):
            state.update(dlq_verified=True, dlq_observed_utc=engine.utc(), dlq_message_id=message["MessageId"])
            engine.persist(state)
            return


def collect(args):
    state = load(args.scenario)
    aws = engine.client(state)
    directory = Path(state["directory"])
    item = engine.get_item(aws, state)
    logs = aws.run("logs", "filter-log-events", "--log-group-name", f"/aws/lambda/{state['worker']}",
                   "--start-time", str(state.get("start_ms", 0)), "--output", "json")
    engine.save(directory / "worker-logs.json", logs)
    engine.save(directory / "prediction.json", item)
    queue = engine.queue_attributes(aws, state["queue"])
    engine.save(directory / "queue-after.json", queue)
    dlq = engine.queue_attributes(aws, state["dlq"])
    engine.save(directory / "dlq-after.json", dlq)
    terminal = item.get("status", {}).get("S") in ("COMPLETED", "FAILED")
    if terminal and not state.get("restored") and not state.get("dlq_verified") and not empty(dlq):
        verify_dlq(aws, state)
    summary = summarize(state, item, logs.get("events", []))
    summary["dlq_observed_utc"] = state.get("dlq_observed_utc", "")
    engine.save(directory / "summary.json", summary)
    with (directory / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary))
        writer.writeheader();writer.writerow(summary)
    print(json.dumps(summary, indent=2), flush=True)
    # F3 must remain enabled after FAILED until the actual target reaches DLQ.
    ready = (terminal and empty(queue) and
             (summary["final_status"] == "COMPLETED" or state.get("dlq_verified")))
    if ready and not state.get("restored"):
        state["phase"] = "finished"
        engine.persist(state)
        engine.restore(aws, state)
    elif not state.get("restored"):
        print("Not finished/queue not drained/DLQ target not verified. Configuration left in place; collect later.")
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "status", "collect", "watch", "restore"))
    parser.add_argument("--scenario", choices=COUNTS, required=True)
    parser.add_argument("--profile", default="mango-fault-lab")
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--lab", default="mango-fr-phat")
    parser.add_argument("--source-prediction", default=engine.DEFAULT_SOURCE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run and args.action != "start":
        parser.error("--dry-run is only supported for start")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", args.lab):
        parser.error("Invalid lab name")
    if args.action == "start":
        start(args)
    elif args.action == "collect":
        collect(args)
    elif args.action == "watch":
        while not collect(args).get("restored"):
            time.sleep(30)
    else:
        state = load(args.scenario)
        aws = engine.client(state)
        if args.action == "restore":
            state["phase"] = "manually_stopped"
            engine.persist(state)
            engine.restore(aws, state)
        else:
            print(json.dumps(dict(scenario=state["scenario"], prediction=state["prediction"],
                                  record=engine.get_item(aws, state), restored=state.get("restored", False)), indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Local process stopped; use status/collect/restore for the saved run.", file=sys.stderr)
        raise SystemExit(130)
    except (LabError, subprocess.CalledProcessError, FileNotFoundError, KeyError, ValueError) as error:
        print(f"ERROR: {error}\nExpired session? aws login --profile mango-fault-browser", file=sys.stderr)
        raise SystemExit(1)
