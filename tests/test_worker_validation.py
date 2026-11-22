
import importlib
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import quote_plus

worker = importlib.import_module(
    "backend.worker.handler"
)


def make_sqs_event(key):
    s3_event = {
        "Records": [
            {
                "eventSource": "aws:s3",
                "eventName": "ObjectCreated:Put",
                "s3": {
                    "bucket": {"name": "test-bucket"},
                    "object": {
                        "key": quote_plus(key)
                    },
                },
            }
        ]
    }

    return {
        "Records": [
            {
                "messageId": "test-message",
                "body": json.dumps(s3_event),
                "attributes": {
                    "ApproximateReceiveCount": "1"
                },
            }
        ]
    }


class WorkerValidationTests(unittest.TestCase):
    @patch.dict(
        os.environ,
        {"DATA_BUCKET": "test-bucket"},
    )
    def test_invalid_keys_are_ignored(self):
        invalid_keys = [
            "uploads/old-test.jpg",
            "uploads/manual/sample.jpg",
            "uploads/user-123/not-a-uuid.jpg",
        ]

        with patch.object(worker, "get_table") as get_table:
            for key in invalid_keys:
                with self.subTest(key=key):
                    response = worker.handler(
                        make_sqs_event(key),
                        None,
                    )

                    self.assertEqual(
                        response,
                        {"batchItemFailures": []},
                    )

            get_table.assert_not_called()

    @patch.dict(
        os.environ,
        {"DATA_BUCKET": "test-bucket"},
    )
    def test_database_failure_is_retryable(self):
        key = (
            "uploads/user-123/"
            "123e4567-e89b-12d3-a456-426614174000.jpg"
        )

        with patch.object(
            worker,
            "get_table",
            side_effect=RuntimeError(
                "Temporary DynamoDB failure"
            ),
        ):
            response = worker.handler(
                make_sqs_event(key),
                None,
            )

        self.assertEqual(
            response,
            {
                "batchItemFailures": [
                    {"itemIdentifier": "test-message"}
                ]
            },
        )


if __name__ == "__main__":
    unittest.main()
