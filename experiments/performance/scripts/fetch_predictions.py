"""Look up the prediction records of one run in DynamoDB and S3 (read-only).

Usage:
    python fetch_predictions.py --run-id P2
    python fetch_predictions.py --run-id P2 --ids 1b2c...,9f8e...
    python fetch_predictions.py --run-id P2 --ids-file p2_ids.txt

Prediction IDs come from results/raw/<run>_events.csv (the worker's
"Prediction <id> completed" lines). A prediction that never completed has
no such line, so add its ID with --ids or --ids-file (copy it from the
website's History page). Run fetch_logs.py first.

Output: results/raw/<run>_predictions.csv. The S3 key and the Cognito user
ID inside it are deliberately not saved.
"""

import argparse
import csv
from pathlib import Path

from botocore.exceptions import ClientError

from common import (
    FUNCTION_NAME,
    RAW_DIR,
    add_aws_args,
    aws_session,
    iso_utc,
    write_csv,
)

FIELDS = [
    "prediction_id", "filename", "status", "error_code", "label", "confidence",
    "created_utc", "completed_utc", "updated_utc", "s3_last_modified_utc",
    "s3_bytes", "s3_etag", "content_type",
]


def ids_from_events(run_id):
    path = RAW_DIR / f"{run_id}_events.csv"
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            row["prediction_id"] for row in csv.DictReader(handle)
            if row["prediction_id"]
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--ids", help="Comma-separated extra prediction IDs")
    parser.add_argument("--ids-file", type=Path, help="One prediction ID per line")
    parser.add_argument("--table", help="Override the predictions table name")
    parser.add_argument("--bucket", help="Override the data bucket name")
    add_aws_args(parser)
    args = parser.parse_args()

    ids = ids_from_events(args.run_id)
    if args.ids:
        ids += [item.strip() for item in args.ids.split(",") if item.strip()]
    if args.ids_file:
        ids += [
            line.strip()
            for line in args.ids_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise SystemExit("No prediction IDs. Run fetch_logs.py first or pass --ids.")

    session = aws_session(args)
    table_name, bucket = args.table, args.bucket
    if not (table_name and bucket):
        env = session.client("lambda").get_function_configuration(
            FunctionName=FUNCTION_NAME
        ).get("Environment", {}).get("Variables", {})
        table_name = table_name or env["PREDICTIONS_TABLE"]
        bucket = bucket or env["DATA_BUCKET"]

    table = session.resource("dynamodb").Table(table_name)
    s3 = session.client("s3")

    rows = []
    for prediction_id in ids:
        item = table.get_item(
            Key={"predictionId": prediction_id}, ConsistentRead=True
        ).get("Item")
        if not item:
            rows.append({"prediction_id": prediction_id, "status": "NOT_FOUND"})
            continue

        row = {
            "prediction_id": prediction_id,
            "filename": item.get("filename", ""),
            "status": item.get("status", ""),
            "error_code": item.get("errorCode", ""),
            "label": item.get("label", ""),
            "confidence": str(item.get("confidence", "")),
            "created_utc": item.get("createdAt", ""),
            "completed_utc": item.get("completedAt", ""),
            "updated_utc": item.get("updatedAt", ""),
            "content_type": item.get("contentType", ""),
        }
        key = item.get("imageKey")
        if key:
            try:
                head = s3.head_object(Bucket=bucket, Key=key)
                row["s3_last_modified_utc"] = iso_utc(head["LastModified"])
                row["s3_bytes"] = head["ContentLength"]
                row["s3_etag"] = head["ETag"].strip('"')
            except ClientError as error:
                row["s3_last_modified_utc"] = ""
                row["s3_etag"] = f"error:{error.response['Error']['Code']}"
        rows.append(row)

    write_csv(RAW_DIR / f"{args.run_id}_predictions.csv", rows, FIELDS)

    statuses = {}
    for row in rows:
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
    print(f"{len(rows)} predictions: {statuses}")


if __name__ == "__main__":
    main()
