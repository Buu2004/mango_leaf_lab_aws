
import argparse
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

IDS = [
    "6d2409bb-e0d4-45f3-a88c-e27741d0933a",
    "9bed86fa-8eb6-4c26-bed9-feec1df52f5c",
    "71d98eeb-6f53-4daf-b3a9-767f079f1189",
    "91dc8c23-78d4-42e8-a165-0589b769c9bb",
    "fe559168-6546-4a59-b923-dec786b58d30",
    "e79675e4-2082-40c8-96ea-364bc2177679",
]

CUTOFF = datetime.fromisoformat(
    "2026-11-22T04:05:00+00:00"
)

parser = argparse.ArgumentParser()
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()

session = boto3.Session(
    profile_name="mango-leaf-lab",
    region_name="ap-southeast-2",
)

stack = session.client("cloudformation").describe_stacks(
    StackName="mango-leaf-lab-worker-runtime"
)["Stacks"][0]

params = {
    p["ParameterKey"]: p["ParameterValue"]
    for p in stack["Parameters"]
}

table = session.resource("dynamodb").Table(
    params["PredictionsTableName"]
)
s3 = session.client("s3")
bucket = params["DataBucketName"]

for prediction_id in IDS:
    item = table.get_item(
        Key={"predictionId": prediction_id},
        ConsistentRead=True,
    ).get("Item")

    if not item or item.get("status") != "PENDING_UPLOAD":
        print(f"SKIP {prediction_id}: not pending")
        continue

    created = datetime.fromisoformat(
        item["createdAt"].replace("Z", "+00:00")
    )

    if created >= CUTOFF:
        raise RuntimeError("Unexpected prediction creation time")

    key = item["imageKey"]

    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code not in {"404", "NoSuchKey", "NotFound"}:
            raise
    else:
        print(f"SKIP {prediction_id}: S3 object exists")
        continue

    if not args.apply:
        print(f"DRY RUN {prediction_id}: UPLOAD_MISSING")
        continue

    try:
        table.update_item(
            Key={"predictionId": prediction_id},
            UpdateExpression=(
                "SET #status = :failed, "
                "errorCode = :error, "
                "updatedAt = :now"
            ),
            ConditionExpression=(
                "#status = :pending AND "
                "imageKey = :key AND "
                "createdAt = :created"
            ),
            ExpressionAttributeNames={
                "#status": "status",
            },
            ExpressionAttributeValues={
                ":pending": "PENDING_UPLOAD",
                ":failed": "FAILED",
                ":error": "UPLOAD_MISSING",
                ":key": key,
                ":created": item["createdAt"],
                ":now": datetime.now(timezone.utc).isoformat(),
            },
        )
        print(f"UPDATED {prediction_id}: FAILED")
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        print(f"SKIP {prediction_id}: record changed")
