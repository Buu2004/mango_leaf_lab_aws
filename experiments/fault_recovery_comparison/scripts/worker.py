"""Isolated entry points. Inference and conditional writes come from the baseline image."""

import json
import logging
import os
import time
from urllib.parse import unquote_plus

from backend.worker import handler as baseline
from backend.worker import native_handler as native

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
ARCH = os.environ["CMP_ARCH"]
MODES = json.loads(os.environ["CMP_MODES"])


def trace(kind, ctx, **fields):
    logger.info("CMP %s", json.dumps({
        "kind": kind, "utc": baseline.utc_now(), "architecture": ARCH,
        "request": ctx.aws_request_id, "stream": ctx.log_stream_name, **fields,
    }, separators=(",", ":")))


def process(record, ctx, message=None, replay=None):
    if record["eventSource"] != "aws:s3" or not record["eventName"].startswith("ObjectCreated:"):
        raise ValueError("Invalid event source")
    s3 = record["s3"]
    bucket, key = s3["bucket"]["name"], unquote_plus(s3["object"]["key"])
    owner, ident = baseline.parse_image_key(key)
    if bucket != os.environ["DATA_BUCKET"] or owner != "comparison" or ident not in MODES:
        raise ValueError("Unexpected comparison input")
    mode = MODES[ident]
    seq = s3["object"]["sequencer"]
    read_count = int(message["attributes"]["ApproximateReceiveCount"]) if message else None
    details = {"id": ident, "key": key, "sequencer": seq, "event_utc": record["eventTime"],
               "message": message["messageId"] if message else None, "receive": read_count, "replay": replay}
    trace("delivery", ctx, **details)
    table = baseline.get_table()
    if ARCH == "A":
        claimed = native.claim(table, ident, key, seq, ctx.aws_request_id)
        if claimed is None:
            item = table.get_item(Key={"predictionId": ident}, ConsistentRead=True).get("Item", {})
            status = item.get("status")
            decision = ("lease_ack" if status == "PROCESSING" and item.get("asyncRequestId") == ctx.aws_request_id
                        else "duplicate_skip")
            trace(decision, ctx, status=status, lease=item.get("leaseUntil"), **details)
            return
        token, attempt = claimed
    else:
        token = baseline.claim_prediction(table, ident, owner, key)
        if token is None:
            trace("duplicate_skip", ctx, status="COMPLETED", **details)
            return
        attempt = read_count
    trace("attempt", ctx, attempt=attempt, **details)
    try:
        if mode == "duplicate":
            # Preserve the actual S3 record for a controlled replay during the lease.
            table.update_item(
                Key={"predictionId": ident},
                UpdateExpression="SET sourceEvent = :event",
                ConditionExpression="processingToken = :token",
                ExpressionAttributeValues={":token": token, ":event": json.dumps(record)},
            )
            time.sleep(70)
        if attempt == 1 and mode == "timeout":
            trace("timeout_injected", ctx, attempt=attempt, **details)
            # Exceed Lambda's own remaining time. No exception handler releases this lease.
            time.sleep(ctx.get_remaining_time_in_millis() / 1000 + 5)
            raise AssertionError("Lambda runtime did not terminate the invocation")
        if attempt == 1 and mode == "single":
            trace("fault", ctx, attempt=attempt, **details)
            raise RuntimeError("ControlledSingleFault")
        response = baseline.get_s3().get_object(Bucket=bucket, Key=key)
        with response["Body"] as body:
            image = body.read(baseline.MAX_IMAGE_BYTES + 1)
        if not image or len(image) > baseline.MAX_IMAGE_BYTES:
            raise ValueError("Invalid image length")
        result = baseline.predict_image_bytes(baseline.get_model(), image)
        baseline.complete_prediction(table, ident, token, result)
        trace("completed", ctx, attempt=attempt, **details)
    except Exception as exc:
        if ARCH == "A":
            native.record_failure(table, ident, token, attempt, exc)
        else:
            baseline.fail_prediction(table, ident, token, exc, attempt)
        trace("failure_written", ctx, attempt=attempt,
              status="FAILED" if attempt >= (3 if ARCH == "A" else 5) else "RETRYING", **details)
        raise


def handler(event, ctx):
    if event.get("Event") == "s3:TestEvent":
        trace("s3_test_event", ctx)
        return
    if ARCH == "A":
        for record in event["Records"]:
            process(record, ctx, replay=event.get("comparisonReplay"))
        return
    failures = []
    for message in event["Records"]:
        try:
            payload = json.loads(message["body"])
            if payload.get("Event") == "s3:TestEvent":
                trace("s3_test_event", ctx)
                continue
            for record in payload["Records"]:
                process(record, ctx, message=message)
        except Exception:
            logger.exception("Comparison SQS record failed message=%s", message["messageId"])
            failures.append({"itemIdentifier": message["messageId"]})
    return {"batchItemFailures": failures}
