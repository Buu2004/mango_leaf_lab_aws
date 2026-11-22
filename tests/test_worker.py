
import io
import json
import os
import unittest

from decimal import Decimal
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from backend.worker import handler as worker


PREDICTION_ID = "550e8400-e29b-41d4-a716-446655440000"
USER_ID = "test-user"
IMAGE_KEY = f"uploads/{USER_ID}/{PREDICTION_ID}.jpg"


def make_message(message_id="msg-1", receive_count=1):
    event = {
        "eventSource": "aws:s3",
        "eventName": "ObjectCreated:Post",
        "s3": {
            "bucket": {"name": "test-data"},
            "object": {"key": IMAGE_KEY},
        },
    }

    return {
        "messageId": message_id,
        "body": json.dumps({"Records": [event]}),
        "attributes": {
            "ApproximateReceiveCount": str(receive_count)
        },
    }


class WorkerTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(
            os.environ,
            {
                "DATA_BUCKET": "test-data",
                "MODEL_BUCKET": "test-model",
                "PREDICTIONS_TABLE": "test-predictions",
            },
        )

        environment.start()
        self.addCleanup(environment.stop)

    def run_inference(self, receive_count=1, error=None):
        table = MagicMock()
        s3 = MagicMock()

        s3.get_object.return_value = {
            "Body": io.BytesIO(b"test-image"),
        }

        prediction = {
            "label": "Healthy",
            "confidence": 0.9613,
            "top3": [
                {
                    "label": "Healthy",
                    "confidence": 0.9613,
                }
            ],
        }

        with (
            patch.object(
                worker, "get_table", return_value=table
            ),
            patch.object(
                worker, "get_s3", return_value=s3
            ),
            patch.object(worker, "get_model"),
            patch.object(
                worker,
                "predict_image_bytes",
                return_value=prediction,
                side_effect=error,
            ),
        ):
            result = worker.handler(
                {
                    "Records": [
                        make_message(
                            receive_count=receive_count
                        )
                    ]
                },
                None,
            )

        return result, table, s3

    def test_successful_inference(self):
        result, table, s3 = self.run_inference()

        self.assertEqual(
            result,
            {"batchItemFailures": []},
        )

        self.assertEqual(table.update_item.call_count, 2)
        s3.get_object.assert_called_once()

        values = table.update_item.call_args.kwargs[
            "ExpressionAttributeValues"
        ]

        self.assertEqual(
            values[":completed"],
            "COMPLETED",
        )

        self.assertEqual(
            values[":confidence"],
            Decimal("0.9613"),
        )

    def test_failed_inference_is_retryable(self):
        result, table, _ = self.run_inference(
            error=RuntimeError("Inference failed"),
        )

        self.assertEqual(
            result["batchItemFailures"],
            [{"itemIdentifier": "msg-1"}],
        )

        values = table.update_item.call_args.kwargs[
            "ExpressionAttributeValues"
        ]

        self.assertEqual(values[":next"], "RETRYING")

    def test_final_failure(self):
        result, table, _ = self.run_inference(
            receive_count=5,
            error=RuntimeError("Inference failed"),
        )

        self.assertEqual(
            result["batchItemFailures"],
            [{"itemIdentifier": "msg-1"}],
        )

        values = table.update_item.call_args.kwargs[
            "ExpressionAttributeValues"
        ]

        self.assertEqual(values[":next"], "FAILED")

    def test_completed_prediction_is_skipped(self):
        table = MagicMock()
        s3 = MagicMock()

        table.update_item.side_effect = ClientError(
            {
                "Error": {
                    "Code": "ConditionalCheckFailedException",
                    "Message": "Condition failed",
                }
            },
            "UpdateItem",
        )

        table.get_item.return_value = {
            "Item": {
                "predictionId": PREDICTION_ID,
                "userId": USER_ID,
                "imageKey": IMAGE_KEY,
                "status": "COMPLETED",
            }
        }

        with (
            patch.object(
                worker, "get_table", return_value=table
            ),
            patch.object(
                worker, "get_s3", return_value=s3
            ),
        ):
            result = worker.handler(
                {"Records": [make_message()]},
                None,
            )

        self.assertEqual(
            result,
            {"batchItemFailures": []},
        )

        s3.get_object.assert_not_called()

    def test_partial_batch_failure(self):
        event = {
            "Records": [
                make_message("msg-1"),
                make_message("msg-2"),
            ]
        }

        with patch.object(
            worker,
            "process_message",
            side_effect=[
                None,
                RuntimeError("Processing failed"),
            ],
        ):
            result = worker.handler(event, None)

        self.assertEqual(
            result,
            {
                "batchItemFailures": [
                    {"itemIdentifier": "msg-2"}
                ]
            },
        )

    def test_s3_test_event_is_ignored(self):
        message = {
            "messageId": "test-event",
            "body": json.dumps(
                {"Event": "s3:TestEvent"}
            ),
        }

        result = worker.handler(
            {"Records": [message]},
            None,
        )

        self.assertEqual(
            result,
            {"batchItemFailures": []},
        )


if __name__ == "__main__":
    unittest.main()
