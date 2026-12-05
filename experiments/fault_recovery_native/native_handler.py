"""Native S3 entry point for the isolated Option A image."""

import logging
import os
import time
import uuid
from urllib.parse import unquote_plus

from botocore.exceptions import ClientError

from backend.worker.handler import (
    LEASE_SECONDS,
    MAX_IMAGE_BYTES,
    complete_prediction,
    get_model,
    get_s3,
    get_table,
    parse_image_key,
    predict_image_bytes,
    utc_now,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
MAX_ATTEMPTS = 3


def claim(table, prediction_id, key, sequencer, request_id):
    token = str(uuid.uuid4())
    now = int(time.time())
    try:
        item = table.update_item(
            Key={"predictionId": prediction_id},
            ConditionExpression=(
                "imageKey = :key AND (attribute_not_exists(sequencer) OR sequencer = :seq) "
                "AND (attribute_not_exists(asyncRequestId) OR asyncRequestId = :request) "
                "AND (attribute_not_exists(attemptCount) OR attemptCount < :max) "
                "AND (#status IN (:pending, :retrying) OR "
                "(#status = :processing AND leaseUntil < :now))"
            ),
            UpdateExpression=(
                "SET #status = :processing, processingToken = :token, "
                "leaseUntil = :lease, updatedAt = :utc, sequencer = :seq, asyncRequestId = :request, "
                "attemptCount = if_not_exists(attemptCount, :zero) + :one, "
                "attempts = list_append(if_not_exists(attempts, :empty), :attempt)"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":key": key, ":seq": sequencer, ":max": MAX_ATTEMPTS, ":request": request_id,
                ":pending": "PENDING_UPLOAD", ":retrying": "RETRYING",
                ":processing": "PROCESSING", ":now": now, ":lease": now + LEASE_SECONDS,
                ":token": token, ":utc": utc_now(), ":zero": 0, ":one": 1,
                ":empty": [], ":attempt": [{"requestId": request_id, "startedAt": utc_now()}],
            },
            ReturnValues="ALL_NEW",
        )["Attributes"]
        return token, int(item["attemptCount"])
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        item = table.get_item(
            Key={"predictionId": prediction_id}, ConsistentRead=True
        ).get("Item", {})
        if item.get("imageKey") != key:
            raise RuntimeError("Native prediction does not own this object") from error
        if item.get("sequencer") != sequencer or item.get("asyncRequestId") != request_id:
            logger.warning("NATIVE_DUPLICATE ignored different delivery identity prediction=%s", prediction_id)
            return None
        if item.get("status") in {"COMPLETED", "FAILED"} or (
            item.get("status") == "PROCESSING" and int(item.get("leaseUntil", 0)) >= now
        ):
            logger.warning("NATIVE_DUPLICATE ignored prediction=%s status=%s", prediction_id, item["status"])
            return None
        raise


def record_failure(table, prediction_id, token, attempt, error):
    status = "FAILED" if attempt == MAX_ATTEMPTS else "RETRYING"
    timestamp = utc_now()
    table.update_item(
        Key={"predictionId": prediction_id},
        ConditionExpression="#status = :processing AND processingToken = :token",
        UpdateExpression=(
            f"SET #status = :next, updatedAt = :utc, errorCode = :error, "
            f"attempts[{attempt - 1}].endedAt = :utc, attempts[{attempt - 1}].outcome = :next "
            "REMOVE processingToken, leaseUntil"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":processing": "PROCESSING", ":next": status, ":token": token,
            ":utc": timestamp, ":error": type(error).__name__,
        },
    )
    logger.info("NATIVE_STATUS utc=%s prediction=%s status=%s", timestamp, prediction_id, status)


def process(record, request_id):
    bucket = record["s3"]["bucket"]["name"]
    obj = record["s3"]["object"]
    key = unquote_plus(obj["key"])
    owner, prediction_id = parse_image_key(key)
    permitted = os.environ["NATIVE_CASE_IDS"].split(",")
    if bucket != os.environ["DATA_BUCKET"] or owner != "native" or prediction_id not in permitted:
        raise ValueError("Unexpected native upload scope")
    sequencer = obj["sequencer"]
    logger.info(
        "NATIVE_DELIVERY utc=%s prediction=%s request=%s key=%s sequencer=%s event_time=%s",
        utc_now(), prediction_id, request_id, key, sequencer, record["eventTime"],
    )
    table = get_table()
    claimed = claim(table, prediction_id, key, sequencer, request_id)
    if claimed is None:
        return
    token, attempt = claimed
    logger.info(
        "NATIVE_ATTEMPT utc=%s prediction=%s request=%s attempt=%d sequencer=%s",
        utc_now(), prediction_id, request_id, attempt, sequencer,
    )
    try:
        if os.environ["NATIVE_FAULT_ENABLED"] == "1" and attempt <= permitted.index(prediction_id):
            logger.warning("NATIVE_FAULT utc=%s prediction=%s request=%s attempt=%d",
                           utc_now(), prediction_id, request_id, attempt)
            raise RuntimeError("InjectedTransientFailure")
        body = get_s3().get_object(Bucket=bucket, Key=key)["Body"]
        try:
            image_bytes = body.read(MAX_IMAGE_BYTES + 1)
        finally:
            body.close()
        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise ValueError("Invalid image size")
        result = predict_image_bytes(get_model(), image_bytes)
        complete_prediction(table, prediction_id, token, result)
        logger.info("NATIVE_STATUS utc=%s prediction=%s status=COMPLETED", utc_now(), prediction_id)
    except Exception as error:
        try:
            record_failure(table, prediction_id, token, attempt, error)
        except Exception:
            logger.exception("Could not release native lease prediction=%s", prediction_id)
        raise


def handler(event, context):
    if event.get("Event") == "s3:TestEvent":
        return
    records = event["Records"]
    if not records:
        raise ValueError("Missing native S3 records")
    for record in records:
        if record["eventSource"] != "aws:s3" or not record["eventName"].startswith("ObjectCreated:"):
            raise ValueError("Expected native S3 ObjectCreated")
        process(record, context.aws_request_id)
