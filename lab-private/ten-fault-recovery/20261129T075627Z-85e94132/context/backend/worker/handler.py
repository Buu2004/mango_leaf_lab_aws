
import json
import logging
import os
import time
import uuid

from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

from backend.worker.inference import predict_image_bytes
from ml.model import load_model


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
LEASE_SECONDS = 600
MAX_RECEIVE_COUNT = 11
MODEL_KEY = "models/efficientnetb0-mango-diseases-weights.h5"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def should_fail_for_test(prediction_id, receive_count):
    """Opt-in deterministic faults for an explicitly allowlisted lab request."""
    if os.getenv("MANGO_FAULT_TEST_ENABLED") != "1":
        return False
    allowed = {
        value.strip()
        for value in os.getenv("MANGO_FAULT_TEST_PREDICTION_IDS", "").split(",")
        if value.strip()
    }
    if prediction_id not in allowed:
        return False
    try:
        attempts = int(os.getenv("MANGO_FAULT_TEST_FAIL_ATTEMPTS", "0"))
    except ValueError:
        logger.warning("Invalid fault-test attempt count; injection disabled")
        return False
    return 1 <= receive_count <= min(attempts, MAX_RECEIVE_COUNT)


@lru_cache(maxsize=1)
def get_s3():
    return boto3.client(
        "s3",
        region_name=os.environ.get(
            "AWS_REGION", "ap-southeast-2"
        ),
    )


@lru_cache(maxsize=1)
def get_table():
    return boto3.resource("dynamodb").Table(
        os.environ["PREDICTIONS_TABLE"]
    )


@lru_cache(maxsize=1)
def get_model():
    weights_path = Path("/tmp/mango_weights.h5")

    if not weights_path.is_file():
        temporary_path = weights_path.with_suffix(".part")

        try:
            get_s3().download_file(
                os.environ["MODEL_BUCKET"],
                MODEL_KEY,
                str(temporary_path),
            )

            temporary_path.replace(weights_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    return load_model(weights_path)


def parse_image_key(key):
    parts = key.split("/")

    if len(parts) != 3 or parts[0] != "uploads":
        raise ValueError("Invalid upload key")

    user_id = parts[1]
    filename = parts[2]
    prediction_id, extension = os.path.splitext(filename)

    if not user_id or extension not in {
        ".jpg", ".png", ".webp"
    }:
        raise ValueError("Unsupported upload key")

    try:
        parsed_id = uuid.UUID(prediction_id)
    except ValueError as error:
        raise ValueError("Invalid prediction ID") from error

    if str(parsed_id) != prediction_id:
        raise ValueError("Invalid prediction ID format")

    return user_id, prediction_id


def claim_prediction(table, prediction_id, user_id, key):
    token = str(uuid.uuid4())
    now_epoch = int(time.time())

    try:
        table.update_item(
            Key={"predictionId": prediction_id},
            UpdateExpression=(
                "SET #status = :processing, "
                "processingToken = :token, "
                "leaseUntil = :lease, "
                "updatedAt = :updated "
                "REMOVE errorCode"
            ),
            ConditionExpression=(
                "userId = :user AND imageKey = :key AND "
                "(#status IN (:pending, :retrying) OR "
                "(#status = :processing AND "
                "leaseUntil < :nowEpoch))"
            ),
            ExpressionAttributeNames={
                "#status": "status",
            },
            ExpressionAttributeValues={
                ":user": user_id,
                ":key": key,
                ":pending": "PENDING_UPLOAD",
                ":retrying": "RETRYING",
                ":processing": "PROCESSING",
                ":token": token,
                ":lease": now_epoch + LEASE_SECONDS,
                ":nowEpoch": now_epoch,
                ":updated": utc_now(),
            },
        )

        return token

    except ClientError as error:
        code = error.response["Error"]["Code"]

        if code != "ConditionalCheckFailedException":
            raise

        result = table.get_item(
            Key={"predictionId": prediction_id},
            ConsistentRead=True,
        )

        item = result.get("Item")

        if (
            item
            and item.get("userId") == user_id
            and item.get("imageKey") == key
            and item.get("status") == "COMPLETED"
        ):
            return None

        raise RuntimeError(
            "Prediction is not available for processing"
        ) from error


def complete_prediction(
    table,
    prediction_id,
    token,
    result,
):
    top3 = [
        {
            "label": entry["label"],
            "confidence": Decimal(
                str(entry["confidence"])
            ),
        }
        for entry in result["top3"]
    ]

    table.update_item(
        Key={"predictionId": prediction_id},
        UpdateExpression=(
            "SET #status = :completed, "
            "#label = :label, "
            "confidence = :confidence, "
            "top3 = :top3, "
            "updatedAt = :updated, "
            "completedAt = :updated "
            "REMOVE processingToken, leaseUntil, errorCode"
        ),
        ConditionExpression=(
            "#status = :processing AND "
            "processingToken = :token"
        ),
        ExpressionAttributeNames={
            "#status": "status",
            "#label": "label",
        },
        ExpressionAttributeValues={
            ":completed": "COMPLETED",
            ":processing": "PROCESSING",
            ":token": token,
            ":label": result["label"],
            ":confidence": Decimal(
                str(result["confidence"])
            ),
            ":top3": top3,
            ":updated": utc_now(),
        },
    )


def fail_prediction(
    table,
    prediction_id,
    token,
    error,
    receive_count,
):
    next_status = (
        "FAILED"
        if receive_count >= MAX_RECEIVE_COUNT
        else "RETRYING"
    )

    table.update_item(
        Key={"predictionId": prediction_id},
        UpdateExpression=(
            "SET #status = :next, "
            "updatedAt = :updated, "
            "errorCode = :error "
            "REMOVE processingToken, leaseUntil"
        ),
        ConditionExpression=(
            "#status = :processing AND "
            "processingToken = :token"
        ),
        ExpressionAttributeNames={
            "#status": "status",
        },
        ExpressionAttributeValues={
            ":next": next_status,
            ":processing": "PROCESSING",
            ":token": token,
            ":updated": utc_now(),
            ":error": type(error).__name__,
        },
    )


def process_upload(event, receive_count):
    bucket = event["s3"]["bucket"]["name"]
    key = unquote_plus(event["s3"]["object"]["key"])

    
    if bucket != os.environ["DATA_BUCKET"]:
        raise ValueError("Unexpected S3 bucket")

    try:
        user_id, prediction_id = parse_image_key(key)
    except ValueError as error:
        logger.warning(
            "Ignoring S3 event with unsupported key %r: %s",
            key,
            error,
        )
        return

    table = get_table()


    token = claim_prediction(
        table,
        prediction_id,
        user_id,
        key,
    )

    if token is None:
        logger.info(
            "Prediction %s already completed",
            prediction_id,
        )
        return

    try:
        logger.info(
            "ATTEMPT utc=%s prediction=%s receive_count=%s",
            utc_now(), prediction_id, receive_count,
        )
        if should_fail_for_test(prediction_id, receive_count):
            logger.warning(
                "FAULT_TEST utc=%s prediction=%s receive_count=%s",
                utc_now(), prediction_id, receive_count,
            )
            raise RuntimeError("InjectedTransientFailure")

        s3_object = get_s3().get_object(
            Bucket=bucket,
            Key=key,
        )

        body = s3_object["Body"]

        try:
            image_bytes = body.read(
                MAX_IMAGE_BYTES + 1
            )
        finally:
            body.close()

        if (
            not image_bytes
            or len(image_bytes) > MAX_IMAGE_BYTES
        ):
            raise ValueError("Invalid image size")

        result = predict_image_bytes(
            get_model(),
            image_bytes,
        )

        complete_prediction(
            table,
            prediction_id,
            token,
            result,
        )

        logger.info(
            "Prediction %s completed",
            prediction_id,
        )

    except Exception as error:
        try:
            fail_prediction(
                table,
                prediction_id,
                token,
                error,
                receive_count,
            )
        except Exception:
            logger.exception(
                "Could not update failed prediction %s",
                prediction_id,
            )

        raise


def process_message(message):
    body = json.loads(message["body"])

    if body.get("Event") == "s3:TestEvent":
        return

    records = body.get("Records")

    if not isinstance(records, list) or not records:
        raise ValueError("Invalid S3 event")

    receive_count = int(
        message.get("attributes", {}).get(
            "ApproximateReceiveCount", "1"
        )
    )

    for event in records:
        if event.get("eventSource") != "aws:s3":
            raise ValueError("Unexpected event source")

        if event.get(
            "eventName", ""
        ).startswith("ObjectCreated:"):
            process_upload(event, receive_count)


def handler(event, context):
    failures = []

    for message in event.get("Records", []):
        try:
            process_message(message)

        except Exception:
            logger.exception(
                "Failed to process SQS message %s",
                message.get("messageId"),
            )

            failures.append(
                {
                    "itemIdentifier": message["messageId"]
                }
            )

    return {"batchItemFailures": failures}
