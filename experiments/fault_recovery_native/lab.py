"""Prepare, submit and collect the four isolated native-retry predictions."""

import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT.parents[1] / "lab-private" / "native-retry"
EVIDENCE = ROOT / "evidence"
PROFILE = "mango-fault-lab"
ACCOUNT = "236843345549"
REGION = "ap-southeast-2"
STACK = "mango-fr-phat-native"
BASELINE_STACK = "mango-fr-phat"
CASES = ("A0", "A1", "A2", "A3")
EVENT_PREFIX = "uploads/native/"
UPLOAD_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
TIME = r"(\S+)"


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, default=str, indent=2) + "\n")
    temporary.replace(path)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def outputs(cfn, name):
    stack = cfn.describe_stacks(StackName=name)["Stacks"][0]
    require(stack["StackId"].split(":")[3:5] == [REGION, ACCOUNT], "Stack ownership mismatch")
    require(stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}, "Stack is not ready")
    return {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}


def preflight(aws):
    caller = aws("sts").get_caller_identity()
    require(caller["Account"] == ACCOUNT, "Refusing to operate outside the personal account")
    baseline = outputs(aws("cloudformation"), BASELINE_STACK)
    function = aws("lambda").get_function(FunctionName=BASELINE_STACK + "-worker")
    cfg = function["Configuration"]
    require(cfg["FunctionArn"].split(":")[3:5] == [REGION, ACCOUNT], "Worker ownership mismatch")
    require((cfg["MemorySize"], cfg["Timeout"], cfg["Architectures"]) == (3008, 120, ["x86_64"]),
            "Reference worker differs from the planned memory, timeout or architecture")
    require(cfg.get("Environment", {}).get("Variables", {}).get("MODEL_BUCKET") == baseline["ModelBucketName"],
            "Reference model bucket mismatch")
    s3 = aws("s3")
    weights = s3.head_object(Bucket=baseline["ModelBucketName"], ExpectedBucketOwner=ACCOUNT,
                             Key="models/efficientnetb0-mango-diseases-weights.h5")
    notification = s3.get_bucket_notification_configuration(
        Bucket=baseline["DataBucketName"], ExpectedBucketOwner=ACCOUNT
    )
    mappings = aws("lambda").list_event_source_mappings(FunctionName=cfg["FunctionName"])
    require(len(mappings["EventSourceMappings"]) == 1, "Unexpected baseline mapping count")
    mapping = mappings["EventSourceMappings"][0]
    attributes = aws("sqs").get_queue_attributes(
        QueueUrl=baseline["UploadQueueUrl"], AttributeNames=["VisibilityTimeout", "RedrivePolicy"]
    )["Attributes"]
    require(mapping["EventSourceArn"].split(":")[3:5] == [REGION, ACCOUNT], "Baseline queue mismatch")
    snapshot = {
        "account": ACCOUNT, "region": REGION, "image": function["Code"]["ResolvedImageUri"],
        "dataBucket": baseline["DataBucketName"],
        "modelBucket": baseline["ModelBucketName"], "modelETag": weights["ETag"],
        "modelVersion": weights.get("VersionId"), "modelSize": weights["ContentLength"],
        "baselineMapping": {key: mapping.get(key) for key in (
            "UUID", "State", "EventSourceArn", "BatchSize", "FunctionResponseTypes", "ScalingConfig"
        )},
        "baselineQueue": attributes,
        "baselineNotification": {key: value for key, value in notification.items()
                                 if key != "ResponseMetadata"},
    }
    require(snapshot["image"].startswith(f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/"),
            "Reference image is outside the personal registry")
    original = EVIDENCE / "baseline-before.json"
    if original.exists():
        require(snapshot == read(original), "Baseline or model drifted. Stop and investigate.")
    else:
        save(original, snapshot)
    return snapshot


def prepare(data, suffix, source):
    require(not (LOCAL / "plan.json").exists(), "A native smoke plan already exists")
    require(suffix in UPLOAD_TYPES and 0 < len(data) <= 8 * 1024 * 1024, "Image must be JPG/PNG/WebP under 8 MiB")
    LOCAL.mkdir(parents=True, exist_ok=True)
    frozen = LOCAL / "input"
    frozen.write_bytes(data)
    plan = {
        "sha256": hashlib.sha256(data).hexdigest(), "contentType": UPLOAD_TYPES[suffix], "source": source,
        "ids": {case: str(uuid4()) for case in CASES},
        "extension": ".jpg" if suffix == ".jpeg" else suffix,
    }
    save(LOCAL / "plan.json", plan)
    print(",".join(plan["ids"].values()))


def prepare_from_f1(aws, baseline):
    require(not (LOCAL / "plan.json").exists(), "A native smoke plan already exists")
    evidence = ROOT.parents[1] / "lab-private" / "F1-a0e65fc0" / "final-record.json"
    key = read(evidence)["Item"]["imageKey"]["S"]
    require(key.startswith("uploads/"), "Unexpected reference image key")
    response = aws("s3").get_object(Bucket=baseline["dataBucket"], Key=key, ExpectedBucketOwner=ACCOUNT)
    with response["Body"] as body:
        data = body.read(8 * 1024 * 1024 + 1)
    prepare(data, Path(key).suffix.lower(), "archived F1 object")


def native_config(aws, plan, baseline):
    cfn = aws("cloudformation")
    cfg = outputs(cfn, STACK)
    require(cfg["Function"] == STACK and cfg["IntakeBucket"] == f"{STACK}-{ACCOUNT}-input",
            "Native outputs do not match the isolated resources")
    lamb = aws("lambda")
    function = lamb.get_function(FunctionName=STACK)
    settings = function["Configuration"]
    env = settings["Environment"]["Variables"]
    require(env["NATIVE_CASE_IDS"] == ",".join(plan["ids"].values()) and env["NATIVE_FAULT_ENABLED"] == "1",
            "Native allowlist or fault gate does not match plan")
    require(env["DATA_BUCKET"] == cfg["IntakeBucket"] and env["PREDICTIONS_TABLE"] == cfg["Table"]
            and env["MODEL_BUCKET"] == baseline["modelBucket"],
            "Native data scope mismatch")
    require((settings["MemorySize"], settings["Timeout"], settings["Architectures"]) == (3008, 120, ["x86_64"]),
            "Native runtime configuration differs from baseline")
    require(not lamb.list_event_source_mappings(FunctionName=STACK)["EventSourceMappings"], "Unexpected event mapping")
    async_cfg = lamb.get_function_event_invoke_config(FunctionName=STACK, Qualifier="$LATEST")
    require((async_cfg["MaximumRetryAttempts"], async_cfg["MaximumEventAgeInSeconds"]) == (2, 3600),
            "Unexpected native retry configuration")
    destination = f"arn:aws:s3:::{cfg['FailureBucket']}"
    destinations = async_cfg["DestinationConfig"]
    require(destinations.get("OnFailure") == {"Destination": destination}
            and not destinations.get("OnSuccess"), "Unexpected async destination")
    s3 = aws("s3")
    intake = s3.get_bucket_notification_configuration(Bucket=cfg["IntakeBucket"], ExpectedBucketOwner=ACCOUNT)
    failure = s3.get_bucket_notification_configuration(Bucket=cfg["FailureBucket"], ExpectedBucketOwner=ACCOUNT)
    expected = intake.get("LambdaFunctionConfigurations", [])
    require(len(expected) == 1 and expected[0]["Events"] == ["s3:ObjectCreated:*"] and
            expected[0]["LambdaFunctionArn"] == settings["FunctionArn"] and
            [(rule["Name"].lower(), rule["Value"])
             for rule in expected[0]["Filter"]["Key"]["FilterRules"]] == [("prefix", EVENT_PREFIX)],
            "Unexpected native notification")
    require(set(intake) == {"LambdaFunctionConfigurations", "ResponseMetadata"} and
            set(failure) == {"ResponseMetadata"}, "Unexpected bucket notification")
    save(EVIDENCE / "native-configuration.json", {
        "function": settings["FunctionArn"], "image": function["Code"]["ResolvedImageUri"],
        "memory": settings["MemorySize"], "timeout": settings["Timeout"], "architecture": settings["Architectures"],
        "resources": cfg, "async": async_cfg, "notifications": expected, "failureBucketNotifications": [],
    })
    return cfg


def submit(aws, table, cfg, plan, case):
    index = CASES.index(case)
    for prior in CASES[:index]:
        path = EVIDENCE / prior / "summary.json"
        require(path.exists() and read(path)["smoke_ok"], f"Collect and verify {prior} first")
    marker = EVIDENCE / case / "submission.json"
    require(not marker.exists(), "This UUID already has a submission marker. Collect instead of resubmitting.")
    prediction_id = plan["ids"][case]
    key = f"{EVENT_PREFIX}{prediction_id}{plan['extension']}"
    data = (LOCAL / "input").read_bytes()
    require(hashlib.sha256(data).hexdigest() == plan["sha256"], "Test image changed")
    created = timestamp()
    table.put_item(
        Item={"predictionId": prediction_id, "imageKey": key, "createdAt": created, "status": "PENDING_UPLOAD"},
        ConditionExpression="attribute_not_exists(predictionId)",
    )
    submission = {"predictionId": prediction_id, "key": key, "createdAt": created, "uploadStartedAt": timestamp()}
    save(marker, submission)
    receipt = aws("s3").put_object(
        Bucket=cfg["IntakeBucket"], Key=key, Body=data, ContentType=plan["contentType"],
        ExpectedBucketOwner=ACCOUNT, IfNoneMatch="*",
    )
    submission.update(uploadAcknowledgedAt=timestamp(), etag=receipt["ETag"])
    save(marker, submission)
    print(f"{case} {prediction_id} uploaded once. AWS will process and retry independently.")


def log_events(aws, submission):
    start = int(datetime.fromisoformat(submission["uploadStartedAt"]).timestamp() * 1000)
    logs = aws("logs")
    try:
        return [
            event for page in logs.get_paginator("filter_log_events").paginate(
                logGroupName=f"/aws/lambda/{STACK}", startTime=start
            ) for event in page["events"]
        ]
    except logs.exceptions.ResourceNotFoundException:
        return []


def terminal_destination(aws, cfg, item):
    s3 = aws("s3")
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=cfg["FailureBucket"], Prefix=f"aws/lambda/async/{STACK}/", ExpectedBucketOwner=ACCOUNT
    ):
        for obj in page.get("Contents", []):
            response = s3.get_object(Bucket=cfg["FailureBucket"], Key=obj["Key"], ExpectedBucketOwner=ACCOUNT)
            with response["Body"] as body:
                record = json.load(body)
            if any(s3_record["s3"]["bucket"]["name"] == cfg["IntakeBucket"]
                   and s3_record["s3"]["object"]["key"] == item["imageKey"]
                   for s3_record in record["requestPayload"]["Records"]):
                return {"object": obj["Key"], "observedAt": timestamp(), "record": record}
    return None


def elapsed(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def analyze(case, item, events, submission, destination):
    prediction_id = submission["predictionId"]
    text = [event["message"] for event in events]
    base = rf"utc={TIME} prediction={prediction_id} request={TIME}"
    deliveries = [m.groups() for line in text if (m := re.search(r"NATIVE_DELIVERY " + base +
                  r" key=\S+ sequencer=(\S+) event_time=(\S+)", line))]
    attempts = [m.groups() for line in text if (m := re.search(r"NATIVE_ATTEMPT " + base + r" attempt=(\d+)", line))]
    faults = [m.groups() for line in text if (m := re.search(r"NATIVE_FAULT " + base + r" attempt=(\d+)", line))]
    attempts.sort(key=lambda row: int(row[2]))
    faults.sort(key=lambda row: int(row[2]))
    request_ids = {row[1] for row in attempts}
    reports = defaultdict(list)
    for line in text:
        report = re.search(r"REPORT RequestId: (\S+).*?Billed Duration: (\d+) ms", line)
        if report:
            reports[report[1]].append(int(report[2]))
    markers = {name: defaultdict(list) for name in ("START", "END", "REPORT")}
    for event in events:
        for name, stamp in markers.items():
            match = re.match(rf"{name} RequestId: (\S+)", event["message"])
            if match:
                stamp[match[1]].append(datetime.fromtimestamp(event["timestamp"] / 1000, timezone.utc).isoformat())
    completed = item.get("completedAt")
    terminal = item.get("status")
    expected_faults = CASES.index(case)
    expected_attempts = min(expected_faults + 1, 3)
    duplicate_signals = sum("NATIVE_DUPLICATE" in line and prediction_id in line for line in text)
    unexpected_reports = set(reports) - request_ids
    intervals = [elapsed(attempts[i - 1][0], row[0]) for i, row in enumerate(attempts) if i]
    retry_timing_consistent = all(interval >= minimum for interval, minimum in zip(intervals, (55, 110)))
    recovery = elapsed(faults[0][0], completed) if faults and completed else None
    expected_message = "RetriesExhausted"
    destination_ok = bool(destination and
                          destination["record"]["requestContext"]["condition"] == expected_message and
                          destination["record"]["requestContext"]["requestId"] in request_ids and
                          destination["record"]["requestContext"]["approximateInvokeCount"] == 3)
    status_ok = terminal == "FAILED" and destination_ok if case == "A3" else terminal == "COMPLETED"
    report_ok = len(request_ids) == 1 and set(reports) == request_ids and all(
        len(entries[request]) == expected_attempts
        for entries in (reports, *markers.values()) for request in request_ids
    )
    billed_ms = sum(sum(values) for values in reports.values()) if report_ok else None
    count_ok = (len(deliveries) == len(attempts) == expected_attempts and
                int(item.get("attemptCount", 0)) == expected_attempts and
                {row[1] for row in deliveries} == request_ids and
                len({row[2] for row in deliveries}) == 1 and
                [int(row[2]) for row in attempts] == list(range(1, expected_attempts + 1)) and
                [int(row[2]) for row in faults] == list(range(1, expected_faults + 1)))
    failure_statuses = [attempt.get("outcome") for attempt in item.get("attempts", []) if "outcome" in attempt]
    expected_states = ["RETRYING"] * min(expected_faults, 2) + (["FAILED"] if case == "A3" else [])
    return {
        "case": case, "prediction_id": prediction_id, "status": terminal,
        "attempts_observed": len(attempts), "faults_observed": len(faults),
        "first_failure_utc": faults[0][0] if faults else None,
        "first_retry_utc": attempts[1][0] if len(attempts) > 1 else None,
        "completed_utc": completed, "failed_utc": item.get("updatedAt") if terminal == "FAILED" else None,
        "recovery_seconds": recovery,
        "first_retry_wait_seconds": elapsed(faults[0][0], attempts[1][0]) if faults and len(attempts) > 1 else None,
        "successful_processing_seconds": elapsed(attempts[-1][0], completed) if len(attempts) == expected_attempts and completed else None,
        "end_to_end_seconds": elapsed(deliveries[0][3], completed) if deliveries and completed else None,
        "terminal_failure_seconds": elapsed(faults[0][0], item["updatedAt"]) if faults and terminal == "FAILED" else None,
        "billed_ms": billed_ms,
        "gb_seconds": billed_ms / 1000 * (3008 / 1024) if billed_ms is not None else None,
        "duplicate_signals": duplicate_signals, "unexpected_reports": sorted(unexpected_reports),
        "destination_verified": destination_ok,
        "a1_target_met": recovery <= 120 if case == "A1" and recovery is not None else None,
        "smoke_ok": bool(status_ok and report_ok and count_ok and retry_timing_consistent
                         and failure_statuses == expected_states
                         and not duplicate_signals and (case == "A3" or not destination)),
        "attempt_log": attempts, "deliveries": deliveries, "fault_log": faults,
        "platform_timestamps": markers, "attempt_intervals_seconds": intervals,
    }


def write_results():
    rows = [read(EVIDENCE / case / "summary.json") for case in CASES
            if (EVIDENCE / case / "summary.json").exists()]
    if not rows:
        return
    fields = [key for key in rows[0] if key not in {
        "attempt_log", "deliveries", "fault_log", "platform_timestamps", "attempt_intervals_seconds"
    }]
    with (ROOT / "results.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    def endpoint(row):
        return row["completed_utc"] or row["failed_utc"]

    observed_seconds = [
        elapsed(row["attempt_log"][0][0], endpoint(row))
        for row in rows if row["attempt_log"] and endpoint(row)
    ]
    last_tick = max(30, (int(max(observed_seconds, default=0)) // 30 + 1) * 30)
    width = 940
    height = 115 + len(rows) * 52
    x_start = 75
    scale = 650 / last_tick
    graphics = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
        '<title>Native Lambda fault recovery by prediction</title>',
        f'<rect width="{width}" height="{height}" fill="#fff"/>',
        '<g fill="#17202d" font-family="sans-serif" font-size="13">',
        '<text x="22" y="24" font-size="19">Native Lambda fault recovery</text>',
        '<text x="22" y="48">Seconds since first worker attempt. Startup before A0 is outside this axis.</text>',
    ]
    for tick in range(0, last_tick + 1, 30):
        x = x_start + tick * scale
        graphics.append(f'<path d="M{x:.2f} 65V{height - 45}" stroke="#dbe2ea"/>')
        graphics.append(f'<text x="{x:.2f}" y="{height - 25}" text-anchor="middle">{tick}</text>')
    for index, row in enumerate(rows):
        y = 81 + index * 52
        graphics.append(f'<text x="22" y="{y + 5}">{row["case"]}</text>')
        if not row["attempt_log"]:
            continue
        origin = row["attempt_log"][0][0]
        if end := endpoint(row):
            terminal = elapsed(origin, end)
            x = x_start + terminal * scale
            color = "#21815e" if row["completed_utc"] else "#bf3c43"
            state = "Completed" if row["completed_utc"] else "Failed"
            graphics.append(f'<path d="M{x_start} {y}H{x:.2f}" stroke="#9caec4" stroke-width="2"/>')
            graphics.append(f'<rect x="{x - 4:.2f}" y="{y + 4}" width="8" height="8" fill="{color}"/>')
            graphics.append(f'<text x="755" y="{y + 5}" fill="{color}">{state} at {terminal:.2f} s</text>')
        for number, attempt in enumerate(row["attempt_log"], 1):
            seconds = elapsed(origin, attempt[0])
            x = x_start + seconds * scale
            graphics.append(f'<circle cx="{x:.2f}" cy="{y}" r="5" fill="#3565a7"/>')
            graphics.append(f'<text x="{x:.2f}" y="{y - 10}" text-anchor="middle" font-size="11">{number}</text>')
    graphics.append('</g></svg>')
    (ROOT / "recovery-timeline.svg").write_text("\n".join(graphics) + "\n")


def collect(aws, table, cfg, case):
    directory = EVIDENCE / case
    require((directory / "submission.json").exists(), "No submission exists for this case")
    submission = read(directory / "submission.json")
    item = table.get_item(Key={"predictionId": submission["predictionId"]}, ConsistentRead=True).get("Item", {})
    events = log_events(aws, submission)
    destination = terminal_destination(aws, cfg, item) if item.get("imageKey") else None
    save(directory / "prediction.json", item)
    save(directory / "cloudwatch.json", events)
    if destination:
        save(directory / "terminal-failure.json", destination)
    summary = analyze(case, item, events, submission, destination)
    save(directory / "summary.json", summary)
    write_results()
    print(json.dumps({key: value for key, value in summary.items()
                      if key in {"case", "status", "smoke_ok", "recovery_seconds", "a1_target_met", "destination_verified"}},
                     indent=2))
    if not summary["smoke_ok"]:
        print("Evidence incomplete or unexpected. Do not submit the next case.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("preflight")
    commands.add_parser("prepare").add_argument("image", type=Path, nargs="?")
    for name in ("submit", "collect"):
        commands.add_parser(name).add_argument("case", choices=CASES)
    arguments = parser.parse_args()
    if arguments.action == "prepare" and arguments.image:
        prepare(arguments.image.read_bytes(), arguments.image.suffix.lower(), "local test image")
        return
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    config = Config(connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1})
    def aws(service):
        return session.client(service, config=config)
    baseline = preflight(aws)
    if arguments.action == "preflight":
        print(json.dumps({"baselineImage": baseline["image"], "modelBucket": baseline["modelBucket"]}, indent=2))
        return
    if arguments.action == "prepare":
        prepare_from_f1(aws, baseline)
        return
    plan = read(LOCAL / "plan.json")
    cfg = native_config(aws, plan, baseline)
    table = session.resource("dynamodb", config=config).Table(cfg["Table"])
    if arguments.action == "submit":
        submit(aws, table, cfg, plan, arguments.case)
    else:
        collect(aws, table, cfg, arguments.case)


if __name__ == "__main__":
    main()
