import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from backend.worker import handler as worker

PREDICTION_ID = "550e8400-e29b-41d4-a716-446655440000"
OTHER_ID = "123e4567-e89b-12d3-a456-426614174000"


def message(prediction_id, count):
    return {
        "messageId": "message-1",
        "attributes": {"ApproximateReceiveCount": str(count)},
        "body": json.dumps({"Records": [{
            "eventSource": "aws:s3",
            "eventName": "ObjectCreated:Post",
            "s3": {
                "bucket": {"name": "lab-data"},
                "object": {"key": f"uploads/user/{prediction_id}.jpg"},
            },
        }]}),
    }


class FaultInjectionTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {
            "DATA_BUCKET": "lab-data",
            "MANGO_FAULT_TEST_ENABLED": "1",
            "MANGO_FAULT_TEST_PREDICTION_IDS": PREDICTION_ID,
            "MANGO_FAULT_TEST_FAIL_ATTEMPTS": "2",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def run_attempts(self, fail_attempts, counts, prediction_id=PREDICTION_ID):
        table, s3 = Mock(), Mock()
        s3.get_object.side_effect = lambda **kwargs: {"Body": io.BytesIO(b"image")}
        prediction = {"label": "Healthy", "confidence": 0.9,
                      "top3": [{"label": "Healthy", "confidence": 0.9}]}
        with (
            patch.dict(os.environ, {"MANGO_FAULT_TEST_FAIL_ATTEMPTS": str(fail_attempts)}),
            patch.object(worker, "get_table", return_value=table),
            patch.object(worker, "get_s3", return_value=s3),
            patch.object(worker, "get_model"),
            patch.object(worker, "predict_image_bytes", return_value=prediction) as predict,
        ):
            responses = [worker.handler({"Records": [message(prediction_id, n)]}, None)
                         for n in counts]
        updates = [call.kwargs["ExpressionAttributeValues"]
                   for call in table.update_item.call_args_list]
        terminal = [values.get(":next", values.get(":completed"))
                    for values in updates if ":next" in values or ":completed" in values]
        return responses, terminal, predict.call_count, s3.get_object.call_count

    def test_first_failure_then_success(self):
        responses, statuses, predictions, reads = self.run_attempts(1, [1, 2])
        self.assertEqual(statuses, ["RETRYING", "COMPLETED"])
        self.assertEqual(responses, [
            {"batchItemFailures": [{"itemIdentifier": "message-1"}]},
            {"batchItemFailures": []},
        ])
        self.assertEqual((predictions, reads), (1, 1))

    def test_two_failures_then_success(self):
        responses, statuses, predictions, reads = self.run_attempts(2, [1, 2, 3])
        self.assertEqual(statuses, ["RETRYING", "RETRYING", "COMPLETED"])
        self.assertTrue(all(r["batchItemFailures"] for r in responses[:2]))
        self.assertEqual(responses[2], {"batchItemFailures": []})
        self.assertEqual((predictions, reads), (1, 1))

    def test_all_five_attempts_fail(self):
        responses, statuses, predictions, reads = self.run_attempts(5, range(1, 6))
        self.assertEqual(statuses, ["RETRYING"] * 4 + ["FAILED"])
        self.assertTrue(all(r["batchItemFailures"] for r in responses))
        self.assertEqual((predictions, reads), (0, 0))

    def test_unrelated_prediction_completes(self):
        responses, statuses, predictions, _ = self.run_attempts(5, [1], OTHER_ID)
        self.assertEqual(statuses, ["COMPLETED"])
        self.assertEqual(responses, [{"batchItemFailures": []}])
        self.assertEqual(predictions, 1)

    def test_completed_duplicate_skips_injection(self):
        with (
            patch.object(worker, "get_table"),
            patch.object(worker, "claim_prediction", return_value=None),
            patch.object(worker, "should_fail_for_test") as fault,
            patch.object(worker, "predict_image_bytes") as predict,
        ):
            self.assertEqual(worker.handler({"Records": [message(PREDICTION_ID, 1)]}, None),
                             {"batchItemFailures": []})
        fault.assert_not_called()
        predict.assert_not_called()

    def test_flag_defaults_to_disabled(self):
        with patch.dict(os.environ):
            os.environ.pop("MANGO_FAULT_TEST_ENABLED", None)
            self.assertFalse(worker.should_fail_for_test(PREDICTION_ID, 1))

    def test_empty_allowlist_disables_faults(self):
        with patch.dict(os.environ, {"MANGO_FAULT_TEST_PREDICTION_IDS": " , "}):
            self.assertFalse(worker.should_fail_for_test(PREDICTION_ID, 1))

    def test_invalid_attempts_disable_faults(self):
        for value in ["invalid", "-1", "0"]:
            with self.subTest(value=value), patch.dict(
                os.environ, {"MANGO_FAULT_TEST_FAIL_ATTEMPTS": value}
            ):
                self.assertFalse(worker.should_fail_for_test(PREDICTION_ID, 1))
