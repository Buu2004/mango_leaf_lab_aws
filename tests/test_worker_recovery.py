
import importlib
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

worker = importlib.import_module(
    "backend.worker.handler"
)

PREDICTION_ID = "123e4567-e89b-12d3-a456-426614174000"
USER_ID = "test-user"
IMAGE_KEY = f"uploads/{USER_ID}/{PREDICTION_ID}.jpg"


class WorkerRecoveryTests(unittest.TestCase):
    def test_active_processing_claim_is_rejected(self):
        table = Mock()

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
                "status": "PROCESSING",
                "leaseUntil": 1300,
            }
        }

        with patch.object(
            worker.time,
            "time",
            return_value=1000,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Prediction is not available",
            ):
                worker.claim_prediction(
                    table,
                    PREDICTION_ID,
                    USER_ID,
                    IMAGE_KEY,
                )

        table.get_item.assert_called_once_with(
            Key={"predictionId": PREDICTION_ID},
            ConsistentRead=True,
        )

    def test_claim_includes_expired_lease_recovery(self):
        table = Mock()

        with patch.object(
            worker.time,
            "time",
            return_value=1000,
        ):
            token = worker.claim_prediction(
                table,
                PREDICTION_ID,
                USER_ID,
                IMAGE_KEY,
            )

        request = table.update_item.call_args.kwargs

        self.assertIsInstance(token, str)

        self.assertIn(
            "leaseUntil < :nowEpoch",
            request["ConditionExpression"],
        )

        self.assertEqual(
            request["ExpressionAttributeValues"][":lease"],
            1000 + worker.LEASE_SECONDS,
        )

    def test_failure_status_matches_retry_limit(self):
        cases = [
            (
                worker.MAX_RECEIVE_COUNT - 1,
                "RETRYING",
            ),
            (
                worker.MAX_RECEIVE_COUNT,
                "FAILED",
            ),
        ]

        for receive_count, expected_status in cases:
            with self.subTest(receive_count=receive_count):
                table = Mock()

                worker.fail_prediction(
                    table,
                    PREDICTION_ID,
                    "test-token",
                    RuntimeError("Inference failed"),
                    receive_count,
                )

                request = table.update_item.call_args.kwargs

                self.assertEqual(
                    request["ExpressionAttributeValues"][":next"],
                    expected_status,
                )
    
    def test_max_receive_count_configuration(self):
        self.assertEqual(
            worker.MAX_RECEIVE_COUNT,
            5,
        )



if __name__ == "__main__":
    unittest.main()
