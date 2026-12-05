import importlib
import os
import sys
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from lab import analyze

CASE_ID = "a0e65fc0-7ad3-4eb5-80fb-883ea8081cc1"
BASE = "2026-12-03T00:"
KEY = f"uploads/native/{CASE_ID}.png"


def ts(value):
    return BASE + value + "+00:00"


def sample():
    lines = []
    for attempt, minute in enumerate(("00", "01"), 1):
        when = ts(f"{minute}:00")
        base = f"utc={when} prediction={CASE_ID} request=req"
        lines.extend([
            f"START RequestId: req Version: $LATEST",
            f"NATIVE_DELIVERY {base} key={KEY} sequencer=FF event_time={ts('00:00')}",
            f"NATIVE_ATTEMPT {base} attempt={attempt} sequencer=FF",
        ])
        if attempt == 1:
            lines.append(f"NATIVE_FAULT {base} attempt=1")
        lines.extend(["END RequestId: req", "REPORT RequestId: req Billed Duration: 800 ms"])
    return [{"message": line, "timestamp": index} for index, line in enumerate(lines)]


class NativeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.item = {"attemptCount": 2, "attempts": [{"outcome": "RETRYING"}, {}],
                     "status": "COMPLETED", "completedAt": ts("01:05")}
        self.submission = {"predictionId": CASE_ID}

    def test_retries_share_request_id_and_have_separate_reports(self):
        result = analyze("A1", self.item, sample(), self.submission, None)
        self.assertTrue(result["smoke_ok"])
        self.assertEqual(result["billed_ms"], 1600)
        self.assertEqual(result["first_retry_wait_seconds"], 60)
        self.assertEqual(result["recovery_seconds"], 65)

    def test_duplicate_request_prevents_next_submission(self):
        events = sample()
        events[-4]["message"] = events[-4]["message"].replace("request=req", "request=other")
        self.assertFalse(analyze("A1", self.item, events, self.submission, None)["smoke_ok"])

    def test_partial_logs_prevent_next_submission(self):
        self.assertFalse(analyze("A1", self.item, sample()[:-1], self.submission, None)["smoke_ok"])


class NativeHandlerTests(unittest.TestCase):
    def setUp(self):
        # Avoid importing TensorFlow in an infrastructure state-machine test.
        stub = Mock()
        stub.LEASE_SECONDS = 600
        stub.utc_now.return_value = ts("00:00")
        stub.parse_image_key.return_value = "native", CASE_ID
        with patch.dict(sys.modules, {"backend.worker.handler": stub}):
            self.worker = importlib.import_module("native_handler")
            importlib.reload(self.worker)
        self.table = self.worker.get_table.return_value
        self.record = {
            "eventSource": "aws:s3", "eventName": "ObjectCreated:Put",
            "eventTime": ts("00:00"),
            "s3": {"bucket": {"name": "isolated"}, "object": {"key": KEY, "sequencer": "FF"}},
        }
        self.env = {"DATA_BUCKET": "isolated", "NATIVE_CASE_IDS": f"baseline,{CASE_ID}",
                    "NATIVE_FAULT_ENABLED": "1"}

    def test_failure_releases_lease_and_propagates_function_error(self):
        self.table.update_item.return_value = {"Attributes": {"attemptCount": 1}}
        with patch.dict(os.environ, self.env), self.assertRaisesRegex(RuntimeError, "InjectedTransientFailure"):
            self.worker.process(self.record, "req")
        claim, fail = (call.kwargs for call in self.table.update_item.call_args_list)
        self.assertIn("if_not_exists(attemptCount", claim["UpdateExpression"])
        self.assertIn("asyncRequestId = :request", claim["ConditionExpression"])
        self.assertIn("processingToken = :token", fail["ConditionExpression"])
        self.assertIn("REMOVE processingToken, leaseUntil", fail["UpdateExpression"])
        self.assertEqual(fail["ExpressionAttributeValues"][":next"], "RETRYING")

    def test_duplicate_request_does_not_invoke_inference_or_increment_count(self):
        self.table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
        )
        self.table.get_item.return_value = {"Item": {
            "imageKey": KEY, "sequencer": "FF", "asyncRequestId": "req", "status": "RETRYING"
        }}
        with patch.dict(os.environ, self.env):
            self.worker.process(self.record, "other")
        self.worker.get_model.assert_not_called()
        self.table.update_item.assert_called_once()

    def test_third_claim_records_terminal_failure(self):
        self.table.update_item.return_value = {"Attributes": {"attemptCount": 3}}
        env = {**self.env, "NATIVE_CASE_IDS": f"baseline,first,second,{CASE_ID}"}
        with patch.dict(os.environ, env), self.assertRaisesRegex(RuntimeError, "InjectedTransientFailure"):
            self.worker.process(self.record, "req")
        self.assertEqual(self.table.update_item.call_args.kwargs["ExpressionAttributeValues"][":next"], "FAILED")


if __name__ == "__main__":
    unittest.main()
