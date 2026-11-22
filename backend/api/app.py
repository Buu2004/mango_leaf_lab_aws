
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DATA_BUCKET = os.environ["DATA_BUCKET"]
TABLE_NAME = os.environ["PREDICTIONS_TABLE"]

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_POST_BYTES = 9 * 1024 * 1024
UPLOAD_URL_EXPIRES = 300

ALLOWED_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


AWS_REGION = os.environ["AWS_REGION"]

s3 = boto3.client(
    "s3",
    region_name=AWS_REGION,
    endpoint_url=f"https://s3.{AWS_REGION}.amazonaws.com",
    config=Config(
        signature_version="s3v4",
        s3={"addressing_style": "virtual"},
    ),
)


table = boto3.resource("dynamodb").Table(TABLE_NAME)


def json_default(value):
    if isinstance(value, Decimal):
        return float(value)

    raise TypeError(f"Unsupported type: {type(value)}")


def response(status_code, data):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
        },
        "body": json.dumps(
            data,
            default=json_default,
        ),
    }


def get_user_id(event):
    authorizer = (
        event.get("requestContext", {})
        .get("authorizer", {})
    )

    claims = authorizer.get("jwt", {}).get("claims", {})

    return claims.get("sub")


def parse_body(event):
    if event.get("isBase64Encoded"):
        raise ValueError("Expected a JSON request body")

    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError as error:
        raise ValueError("Invalid JSON body") from error

    if not isinstance(body, dict):
        raise ValueError("JSON body must be an object")

    return body


def create_prediction(event, user_id):
    body = parse_body(event)

    filename = body.get("filename")
    content_type = body.get("contentType")
    size_bytes = body.get("sizeBytes")

    if (
        not isinstance(filename, str)
        or not 1 <= len(filename.strip()) <= 128
    ):
        raise ValueError("Invalid filename")

    if content_type not in ALLOWED_TYPES:
        raise ValueError("Unsupported image type")

    if (
        type(size_bytes) is not int
        or not 0 < size_bytes <= MAX_IMAGE_BYTES
    ):
        raise ValueError("Invalid image size")

    prediction_id = str(uuid.uuid4())
    extension = ALLOWED_TYPES[content_type]

    object_key = (
        f"uploads/{user_id}/{prediction_id}{extension}"
    )

    created_at = datetime.now(
        timezone.utc
    ).isoformat()

    upload = s3.generate_presigned_post(
        Bucket=DATA_BUCKET,
        Key=object_key,
        Fields={
            "Content-Type": content_type,
        },
        Conditions=[
            {"Content-Type": content_type},
            [
                "content-length-range",
                1,
                MAX_POST_BYTES,
            ],
        ],
        ExpiresIn=UPLOAD_URL_EXPIRES,
    )

    item = {
        "predictionId": prediction_id,
        "userId": user_id,
        "createdAt": created_at,
        "filename": filename.strip(),
        "imageKey": object_key,
        "contentType": content_type,
        "status": "PENDING_UPLOAD",
    }

    table.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(predictionId)",
    )

    return response(
        201,
        {
            "predictionId": prediction_id,
            "status": item["status"],
            "createdAt": created_at,
            "upload": {
                "method": "POST",
                "url": upload["url"],
                "fields": upload["fields"],
                "expiresIn": UPLOAD_URL_EXPIRES,
            },
        },
    )


def get_prediction(event, user_id):
    prediction_id = (
        event.get("pathParameters") or {}
    ).get("id", "")

    try:
        uuid.UUID(prediction_id)
    except ValueError:
        raise ValueError("Invalid prediction ID") from None

    result = table.get_item(
        Key={"predictionId": prediction_id},
        ConsistentRead=True,
    )

    item = result.get("Item")

    if not item or item["userId"] != user_id:
        return response(
            404,
            {"error": "Prediction not found"},
        )

    return response(200, item)


def list_predictions(user_id):
    result = table.query(
        IndexName="UserHistoryIndex",
        KeyConditionExpression=Key("userId").eq(user_id),
        ScanIndexForward=False,
        Limit=20,
    )

    return response(
        200,
        {
            "predictions": result.get("Items", []),
        },
    )


def handler(event, context):
    route = event.get("routeKey")

    if route == "GET /health":
        return response(
            200,
            {
                "status": "healthy",
                "service": "mango-leaf-lab-api",
            },
        )

    user_id = get_user_id(event)

    if not user_id:
        return response(
            401,
            {"error": "Unauthorized"},
        )

    try:
        if route == "POST /predictions":
            return create_prediction(event, user_id)

        if route == "GET /predictions/{id}":
            return get_prediction(event, user_id)

        if route == "GET /predictions":
            return list_predictions(user_id)

        return response(
            404,
            {"error": "Route not found"},
        )

    except ValueError as error:
        return response(
            400,
            {"error": str(error)},
        )

    except Exception:
        logger.exception("API request failed")

        return response(
            500,
            {"error": "Internal server error"},
        )
