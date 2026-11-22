
import os
import time
from collections import Counter

import boto3
from botocore.exceptions import ClientError


session = boto3.Session(
    profile_name="mango-leaf-lab",
    region_name="ap-southeast-2",
)

cloudformation = session.client("cloudformation")
lambda_client = session.client("lambda")
dynamodb = session.client("dynamodb")

prediction_ids = os.environ["MANGO_TEST_IDS"].split(",")

expected = len(prediction_ids)

if not 1 <= expected <= 20:
    raise ValueError("Batch size must be between 1 and 20")

if len(set(prediction_ids)) != expected:
    raise ValueError("Prediction IDs must be unique")

stack = cloudformation.describe_stacks(
    StackName="mango-leaf-lab-worker-runtime"
)["Stacks"][0]

parameters = {
    item["ParameterKey"]: item["ParameterValue"]
    for item in stack["Parameters"]
}

table_name = parameters["PredictionsTableName"]

mappings = lambda_client.list_event_source_mappings(
    FunctionName="mango-leaf-lab-worker"
)["EventSourceMappings"]

if len(mappings) != 1 or mappings[0]["State"] != "Disabled":
    raise RuntimeError("Expected exactly one disabled SQS mapping")

mapping_id = mappings[0]["UUID"]


def get_predictions():
    response = dynamodb.batch_get_item(
        RequestItems={
            table_name: {
                "Keys": [
                    {"predictionId": {"S": prediction_id}}
                    for prediction_id in prediction_ids
                ],
                "ConsistentRead": True,
            }
        }
    )

    if response.get("UnprocessedKeys"):
        raise RuntimeError("DynamoDB returned unprocessed keys")

    return {
        item["predictionId"]["S"]: item
        for item in response.get("Responses", {}).get(table_name, [])
    }



predictions = get_predictions()

statuses = {
    prediction_id: (
        predictions[prediction_id]
        .get("status", {})
        .get("S", "MISSING_STATUS")
        if prediction_id in predictions
        else "NOT_FOUND"
    )
    for prediction_id in prediction_ids
}

for prediction_id, status in statuses.items():
    print(f"{prediction_id}: {status}", flush=True)

if any(
    status != "PENDING_UPLOAD"
    for status in statuses.values()
):
    raise RuntimeError(
        "Some predictions are missing or not PENDING_UPLOAD"
    )


enabled = False

try:
    lambda_client.update_event_source_mapping(
        UUID=mapping_id,
        Enabled=True,
    )
    enabled = True

    for _ in range(30):
        state = lambda_client.get_event_source_mapping(
            UUID=mapping_id
        )["State"]

        if state == "Enabled":
            break

        time.sleep(3)
    else:
        raise TimeoutError("SQS mapping did not become enabled")

    deadline = time.monotonic() + 900
    last_counts = None

    while time.monotonic() < deadline:
        predictions = get_predictions()

        counts = Counter(
            predictions[prediction_id]["status"]["S"]
            if prediction_id in predictions
            else "MISSING"
            for prediction_id in prediction_ids
        )

        if counts != last_counts:
            print(dict(counts), flush=True)
            last_counts = counts

        if counts["COMPLETED"] == expected:
            print(f"PASS: All {expected} predictions completed")
            break

        if counts["FAILED"]:
            print("FAIL: At least one prediction is FAILED")
            break

        time.sleep(15)
    else:
        print("INCOMPLETE: Monitoring limit reached")

finally:
    if enabled:
        for _ in range(30):
            try:
                lambda_client.update_event_source_mapping(
                    UUID=mapping_id,
                    Enabled=False,
                )
                break
            except ClientError as error:
                if error.response["Error"]["Code"] != "ResourceConflictException":
                    raise
                time.sleep(3)
        else:
            raise RuntimeError("Disable request failed; disable manually")

        for _ in range(60):
            state = lambda_client.get_event_source_mapping(
                UUID=mapping_id
            )["State"]

            if state == "Disabled":
                print("SQS trigger: Disabled")
                break

            time.sleep(3)
        else:
            raise RuntimeError("Verify and disable the SQS trigger manually")
