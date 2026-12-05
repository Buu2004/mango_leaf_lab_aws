"""One real SQS request: inject failures on receives 1..10, recover on receive 11.

Builds an isolated experimental image; repository worker/templates stay unchanged.
start configures AWS and exits; collect saves evidence and restores baseline when
terminal; watch can monitor/collect automatically while this computer stays awake.
"""
import argparse
import base64
import csv
from datetime import datetime, timezone
import difflib
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import quote
import uuid

from deploy_local_worker import Aws, IMAGE_PATTERN, LabError, required

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SOURCE = "a0e65fc0-7ad3-4eb5-80fb-883ea8081cc1"


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def base():
    return ROOT / "lab-private/ten-fault-recovery"


def persist(state):
    save(Path(state["directory"]) / "state.json", state)


def read_state(run):
    path = Path(run) if run != "latest" else Path(json.loads((base() / "latest.json").read_text())["state"])
    if path.is_dir():
        path = path / "state.json"
    return json.loads(path.read_text())


def client(state):
    aws = Aws(state["profile"], state["region"])
    account = aws.run("sts", "get-caller-identity", "--output", "json")["Account"]
    if account != state["account"]:
        raise LabError("Signed-in account differs from experiment snapshot.")
    return aws


def queue_attributes(aws, url):
    return aws.run("sqs", "get-queue-attributes", "--queue-url", url,
                   "--attribute-names", "All", "--output", "json")["Attributes"]


def get_item(aws, state, prediction=None):
    return aws.run("dynamodb", "get-item", "--table-name", state["table"],
                   "--consistent-read", "--key", json.dumps({"predictionId": {"S": prediction or state["prediction"]}}),
                   "--output", "json").get("Item", {})


def set_mapping(aws, state, enabled):
    aws.run("lambda", "update-event-source-mapping", "--uuid", state["mapping"],
            "--enabled" if enabled else "--no-enabled", "--output", "json")
    wanted = "Enabled" if enabled else "Disabled"
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        actual = aws.run("lambda", "get-event-source-mapping", "--uuid", state["mapping"], "--output", "json")
        if actual["State"] == wanted:
            return
        time.sleep(3)
    raise LabError(f"Mapping did not become {wanted}; inspect it manually.")


def deploy(aws, state, image, fail_attempts, experimental):
    template = Path(state["directory"]) / ("experimental-runtime.yaml" if experimental else "baseline-runtime.yaml")
    aws.deploy("cloudformation", "deploy", "--stack-name", state["runtime"], "--template-file", str(template),
               "--capabilities", "CAPABILITY_IAM", "--no-fail-on-empty-changeset", "--parameter-overrides",
               f"WorkerFunctionName={state['worker']}", f"WorkerImageUri={image}",
               f"DataBucketName={state['bucket']}", f"ModelBucketName={state['model']}",
               f"PredictionsTableName={state['table']}", f"UploadQueueArn={state['queue_arn']}",
               f"FaultTestEnabled={int(fail_attempts > 0)}",
               f"FaultTestPredictionIds={state['prediction'] if fail_attempts else ''}",
               f"FaultTestFailAttempts={fail_attempts}")


def prepare_context(directory):
    context = directory / "context"
    names = ["backend/worker/Dockerfile", "backend/worker/requirements.txt",
             "backend/worker/handler.py", "backend/worker/inference.py", "ml/model.py"]
    hashes = {}
    for name in names:
        target = context / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
        hashes[name] = hashlib.sha256(target.read_bytes()).hexdigest()
    handler = context / "backend/worker/handler.py"
    original = handler.read_text()
    needle = "MAX_RECEIVE_COUNT = 5\n"
    if original.count(needle) != 1:
        raise LabError("Worker baseline changed: expected exactly one MAX_RECEIVE_COUNT = 5. Review before running.")
    changed = original.replace(needle, "MAX_RECEIVE_COUNT = 11\n")
    handler.write_text(changed)
    (directory / "experimental-handler.patch").write_text("".join(difflib.unified_diff(
        original.splitlines(True), changed.splitlines(True), fromfile="baseline/handler.py", tofile="experiment/handler.py")))
    template = (ROOT / "infra/worker-runtime.yaml").read_text()
    if template.count("    MaxValue: 5\n") != 1:
        raise LabError("Runtime template baseline changed; review fault limit before running.")
    (directory / "baseline-runtime.yaml").write_text(template)
    (directory / "experimental-runtime.yaml").write_text(template.replace("    MaxValue: 5\n", "    MaxValue: 10\n"))
    save(directory / "source-sha256.json", hashes)
    return context


def preflight(args):
    aws = Aws(args.profile, args.region)
    account = aws.run("sts", "get-caller-identity", "--output", "json")["Account"]
    outputs = aws.outputs(args.lab)
    runtime = f"{args.lab}-runtime"
    mapping = required(aws.outputs(runtime), "WorkerQueueMappingId")
    worker = f"{args.lab}-worker"
    function = aws.run("lambda", "get-function", "--function-name", worker, "--output", "json")
    image = function["Code"]["ResolvedImageUri"]
    match = IMAGE_PATTERN.fullmatch(image)
    if not match or (match["account"], match["region"], match["repository"]) != (account, args.region, worker):
        raise LabError("Worker image is outside the selected lab account/region/repository.")
    config = function["Configuration"]
    if config["State"] != "Active" or config.get("LastUpdateStatus") != "Successful":
        raise LabError("Worker must be Active with a successful last update.")
    if (config["Timeout"], config["MemorySize"]) != (120, 3008):
        raise LabError("Expected baseline timeout=120, memory=3008. Review experiment configuration.")
    state = dict(profile=args.profile, region=args.region, account=account, lab=args.lab, runtime=runtime,
                 worker=worker, mapping=mapping, baseline_image=image,
                 bucket=required(outputs, "DataBucketName"), model=required(outputs, "ModelBucketName"),
                 table=required(outputs, "PredictionsTableName"), queue=required(outputs, "UploadQueueUrl"),
                 dlq=required(outputs, "UploadDeadLetterQueueUrl"), source_prediction=args.source_prediction)
    attrs = queue_attributes(aws, state["queue"])
    for key in ("ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible", "ApproximateNumberOfMessagesDelayed"):
        if int(attrs.get(key, 0)):
            raise LabError("Source queue is not empty. Finish the previous experiment first; no purge will be performed.")
    if int(attrs["VisibilityTimeout"]) != 720 or int(json.loads(attrs["RedrivePolicy"])["maxReceiveCount"]) != 5:
        raise LabError("Expected baseline visibility=720 and maxReceiveCount=5 before starting.")
    state.update(queue_arn=attrs["QueueArn"], queue_before=attrs, configuration_before=config)
    source = get_item(aws, state, args.source_prediction)
    if source.get("status", {}).get("S") != "COMPLETED":
        raise LabError("Source prediction must be COMPLETED; its record will not be changed.")
    key = source["imageKey"]["S"]
    parts = key.split("/")
    if len(parts) != 3 or parts[0] != "uploads" or parts[1] != source["userId"]["S"]:
        raise LabError("Source image key/user do not match the worker upload layout.")
    if Path(parts[2]).stem != args.source_prediction or Path(key).suffix not in (".jpg", ".png", ".webp"):
        raise LabError("Source image key has an unsupported ID/extension.")
    head = aws.run("s3api", "head-object", "--bucket", state["bucket"], "--key", key, "--output", "json")
    aws.run("s3api", "head-object", "--bucket", state["model"], "--key",
            "models/efficientnetb0-mango-diseases-weights.h5", "--output", "json")
    notification = aws.run("s3api", "get-bucket-notification-configuration", "--bucket", state["bucket"], "--output", "json")
    if not any(n.get("QueueArn") == state["queue_arn"] and
               any(event in ("s3:ObjectCreated:*", "s3:ObjectCreated:Copy") for event in n.get("Events", []))
               for n in notification.get("QueueConfigurations", [])):
        raise LabError("S3 copy notifications to the upload queue are not configured.")
    state.update(source_item=source, source_key=key, source_head=head,
                 prediction=str(uuid.uuid4()), created_utc=utc(), phase="prepared", mutated=False)
    state["image_key"] = f"uploads/{source['userId']['S']}/{state['prediction']}{Path(key).suffix}"
    return aws, state


def restore(aws, state):
    if state.get("restored"):
        return
    print("Restoring baseline: disabling mapping, original image, faults off, original redrive policy...", flush=True)
    set_mapping(aws, state, False)
    # Disabling an event mapping does not cancel an invocation already running.
    # Successful completion with an empty queue has been checked by collect;
    # interrupted preparation/manual stop needs a full timeout grace period.
    grace = 5 if state.get("phase") == "finished" else state["configuration_before"]["Timeout"] + 15
    for elapsed in range(0, grace, 5):
        if elapsed % 30 == 0:
            print(f"Waiting for in-flight work to finish ({elapsed}/{grace}s)...", flush=True)
        time.sleep(min(5, grace - elapsed))
    current = aws.run("lambda", "get-function", "--function-name", state["worker"], "--output", "json")["Code"]["ResolvedImageUri"]
    if current not in (state["baseline_image"], state.get("experimental_image")):
        raise LabError("Another image has been deployed. Refusing to overwrite unrelated changes.")
    deploy(aws, state, state["baseline_image"], 0, False)
    aws.run("sqs", "set-queue-attributes", "--queue-url", state["queue"], "--attributes",
            json.dumps({"RedrivePolicy": state["queue_before"]["RedrivePolicy"]}), "--output", "json")
    state.update(restored=True, restored_utc=utc())
    persist(state)
    active = Path(state.get("base_directory", str(base()))) / "active.json"
    if active.exists() and json.loads(active.read_text())["state"] == str(Path(state["directory"]) / "state.json"):
        active.unlink()
    print("Baseline restored. Mapping remains Disabled; original/test images and records retained as evidence.", flush=True)


def start(args):
    if (ROOT / "lab-private/f2-f3-recovery/active.json").exists():
        raise LabError("An F2/F3 experiment is active. Collect/restore it first.")
    if (base() / "active.json").exists():
        raise LabError("An experiment is already active. Use status/collect/restore before starting another.")
    aws, state = preflight(args)
    print(f"Preflight OK. Reusing S3 image from {state['source_prediction']}; creating a NEW prediction.", flush=True)
    if args.dry_run:
        print("DRY RUN: no files, builds, or AWS mutations made.")
        return
    directory = base() / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + state["prediction"][:8])
    directory.mkdir(parents=True)
    state["directory"] = str(directory)
    pointer = {"state": str(directory / "state.json")}
    with (base() / "active.json").open("x") as handle:
        json.dump(pointer, handle)
    save(base() / "latest.json", pointer)
    persist(state)
    try:
        context = prepare_context(directory)
        shutil.copy2(__file__, directory / "runner-source.py")
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
        state["git_sha"] = commit.stdout.strip()
        (directory / "source-changes.patch").write_text(subprocess.run(
            ["git", "diff"], cwd=ROOT, capture_output=True, text=True, check=True).stdout)
        persist(state)
        tag = "ten-fault-" + directory.name
        local_image = f"{state['worker']}:{tag}"
        print("Building isolated x86 image with receive limit 11; baseline source is unchanged...", flush=True)
        subprocess.run(["docker", "buildx", "build", "--platform", "linux/amd64", "--provenance=false",
                        "--sbom=false", "--load", "--progress", "plain", "--file", str(context / "backend/worker/Dockerfile"),
                        "--tag", local_image, str(context)], check=True)
        smoke = ('import os; import backend.worker.handler as w; assert w.MAX_RECEIVE_COUNT == 11; '
                 'os.environ.update(MANGO_FAULT_TEST_ENABLED="1", MANGO_FAULT_TEST_PREDICTION_IDS="test", '
                 'MANGO_FAULT_TEST_FAIL_ATTEMPTS="10"); '
                 'assert all(w.should_fail_for_test("test", n) for n in range(1,11)); '
                 'assert not w.should_fail_for_test("test",11); print("TEN_FAULT_IMAGE_OK")')
        subprocess.run(["docker", "run", "--rm", "--platform", "linux/amd64", "--entrypoint", "python",
                        local_image, "-c", smoke], check=True)
        repo = state["baseline_image"].split("@")[0]
        registry = repo.split("/")[0]
        password = subprocess.run(aws.prefix + ["ecr", "get-login-password"], env=aws.environment,
                                  capture_output=True, text=True, check=True).stdout
        subprocess.run(["docker", "login", "--username", "AWS", "--password-stdin", registry],
                       input=password, text=True, check=True)
        subprocess.run(["docker", "tag", local_image, f"{repo}:{tag}"], check=True)
        subprocess.run(["docker", "push", f"{repo}:{tag}"], check=True)
        digest = aws.run("ecr", "describe-images", "--repository-name", state["worker"],
                         "--image-ids", f"imageTag={tag}", "--output", "json")["imageDetails"][0]["imageDigest"]
        state["experimental_image"] = f"{repo}@{digest}"
        state.update(mutated=True, phase="configuring")
        persist(state)
        set_mapping(aws, state, False)
        deploy(aws, state, state["experimental_image"], 10, True)
        policy = json.loads(state["queue_before"]["RedrivePolicy"])
        policy["maxReceiveCount"] = 11
        aws.run("sqs", "set-queue-attributes", "--queue-url", state["queue"], "--attributes",
                json.dumps({"RedrivePolicy": json.dumps(policy)}), "--output", "json")
        print("Waiting 60 seconds for SQS redrive-policy propagation...", flush=True)
        for _ in range(12):
            time.sleep(5)
        if int(json.loads(queue_attributes(aws, state["queue"])["RedrivePolicy"])["maxReceiveCount"]) != 11:
            raise LabError("Queue redrive update has not applied.")
        # A documented no-op warmup does not enqueue a message or claim a prediction.
        warmup = aws.run("lambda", "invoke", "--function-name", state["worker"], "--cli-binary-format",
                         "raw-in-base64-out", "--payload", '{"Records":[]}', "--log-type", "Tail",
                         "--cli-read-timeout", "180", "--cli-connect-timeout", "10",
                         str(directory / "warmup-response.json"), "--output", "json")
        (directory / "warmup-log.txt").write_text(base64.b64decode(warmup.get("LogResult", "")).decode())
        if warmup.get("FunctionError"):
            raise LabError("Experimental worker warmup failed; see warmup-log.txt.")
        created = utc()
        item = {"predictionId": {"S": state["prediction"]}, "userId": state["source_item"]["userId"],
                "createdAt": {"S": created}, "filename": {"S": "ten-fault-recovery" + Path(state["source_key"]).suffix},
                "imageKey": {"S": state["image_key"]}, "contentType": state["source_item"]["contentType"],
                "status": {"S": "PENDING_UPLOAD"}, "experimentId": {"S": directory.name},
                "sourcePredictionId": {"S": state["source_prediction"]}}
        state["start_ms"] = int(time.time() * 1000)
        persist(state)
        aws.run("dynamodb", "put-item", "--table-name", state["table"], "--item", json.dumps(item),
                "--condition-expression", "attribute_not_exists(predictionId)", "--output", "json")
        copied = aws.run("s3api", "copy-object", "--bucket", state["bucket"], "--key", state["image_key"],
                         "--copy-source", quote(f"{state['bucket']}/{state['source_key']}", safe="/"),
                         "--copy-source-if-match", state["source_head"]["ETag"], "--output", "json")
        if "CopyObjectResult" not in copied:
            raise LabError("S3 did not confirm the image copy.")
        save(directory / "copy-result.json", copied)
        state.update(phase="running", submitted_utc=created)
        persist(state)
        set_mapping(aws, state, True)
        print(f"STARTED: {state['prediction']}\nState: {directory / 'state.json'}", flush=True)
        print("AWS will inject on receives 1..10 and attempt real inference at receive 11. Allow about 2+ hours.")
        print("You may close this terminal. Later run: python3 experiments/fault_recovery/scripts/ten_fault_recovery.py collect")
    except BaseException:
        state["phase"] = "start_failed"
        persist(state)
        if state["mutated"]:
            try:
                restore(aws, state)
            except Exception as error:
                print(f"RESTORE FAILED: {error}. State saved at {directory / 'state.json'}", file=sys.stderr)
        else:
            (base() / "active.json").unlink(missing_ok=True)
        raise


def summarize(state, item, events):
    prediction = state["prediction"]
    faults, attempts = [], []
    for event in events:
        message = event["message"]
        match = re.search(r"utc=(\S+) prediction=" + re.escape(prediction) + r" receive_count=(\d+)", message)
        if match:
            target = faults if "FAULT_TEST" in message else attempts if "ATTEMPT" in message else None
            if target is not None:
                target.append((match[1], int(match[2])))
    status = item.get("status", {}).get("S", "MISSING")
    completed = item.get("completedAt", {}).get("S", "")
    recovery = ((datetime.fromisoformat(completed) - datetime.fromisoformat(faults[0][0])).total_seconds()
                if completed and faults else None)
    exact = [n for _, n in faults] == list(range(1, 11)) and [n for _, n in attempts] == list(range(1, 12))
    return dict(prediction_id=prediction, source_prediction_id=state["source_prediction"],
                final_status=status, injected_failures=len(faults), observed_attempts=len(attempts),
                max_receive_count=max([n for _, n in attempts], default=0),
                first_failure_utc=faults[0][0] if faults else "", completed_utc=completed,
                recovery_seconds=recovery, exact_ten_failures_then_receive_11=exact and status == "COMPLETED",
                image_digest=state.get("experimental_image", ""), git_sha=state.get("git_sha", ""))


def collect(args, state=None, aws=None):
    state = state or read_state(args.run)
    aws = aws or client(state)
    directory = Path(state["directory"])
    item = get_item(aws, state)
    logs = aws.run("logs", "filter-log-events", "--log-group-name", f"/aws/lambda/{state['worker']}",
                   "--start-time", str(state.get("start_ms", 0)), "--output", "json")
    save(directory / "worker-logs.json", logs)
    save(directory / "prediction.json", item)
    save(directory / "queue-after.json", queue_attributes(aws, state["queue"]))
    save(directory / "dlq-after.json", queue_attributes(aws, state["dlq"]))
    result = summarize(state, item, logs.get("events", []))
    save(directory / "summary.json", result)
    with (directory / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result))
        writer.writeheader()
        writer.writerow(result)
    print(json.dumps(result, indent=2), flush=True)
    if result["final_status"] in ("COMPLETED", "FAILED") and not state.get("restored"):
        # Successful records do not prove the SQS batch was acknowledged yet.
        if result["final_status"] == "COMPLETED":
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                attrs = queue_attributes(aws, state["queue"])
                if int(attrs["ApproximateNumberOfMessages"]) == 0 and int(attrs["ApproximateNumberOfMessagesNotVisible"]) == 0:
                    break
                time.sleep(5)
            else:
                print("Record is completed but queue is not yet empty. Leave configuration in place and collect again.")
                return result
        state["phase"] = "finished"
        persist(state)
        restore(aws, state)
    elif result["final_status"] not in ("COMPLETED", "FAILED"):
        print("Still running; AWS configuration left in place. Collect again later.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "status", "collect", "watch", "restore"))
    parser.add_argument("--profile", default="mango-fault-lab")
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--lab", default="mango-fr-phat")
    parser.add_argument("--source-prediction", default=DEFAULT_SOURCE)
    parser.add_argument("--run", default="latest", help="state.json path or run directory; default latest run")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run and args.action != "start":
        parser.error("--dry-run only applies to start")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", args.lab):
        parser.error("Invalid lab name")
    if args.action == "start":
        start(args)
        return
    state = read_state(args.run)
    aws = client(state)
    if args.action == "status":
        item = get_item(aws, state)
        print(json.dumps(dict(prediction=state["prediction"], status=item.get("status"),
                              updated=item.get("updatedAt"), completed=item.get("completedAt"),
                              restored=state.get("restored", False)), indent=2))
    elif args.action == "restore":
        state["phase"] = "manually_stopped"
        persist(state)
        restore(aws, state)
    elif args.action == "collect":
        collect(args, state, aws)
    else:
        while True:
            result = collect(args)
            latest = read_state(args.run)
            if latest.get("restored"):
                break
            time.sleep(30)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped local process. Use status/collect/restore to inspect the saved experiment.", file=sys.stderr)
        raise SystemExit(130)
    except (LabError, subprocess.CalledProcessError, FileNotFoundError, KeyError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        print("Expired session? aws login --profile mango-fault-browser", file=sys.stderr)
        raise SystemExit(1)
