"""Offline workflow tests. AWS, Docker, and waiting are replaced by fakes."""
import argparse
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ten_fault_recovery as exp

ACCOUNT = "236843345549"
REPO = f"{ACCOUNT}.dkr.ecr.ap-southeast-2.amazonaws.com/mango-fr-phat-worker"
BASELINE = REPO + "@sha256:" + "a" * 64
EXPERIMENT = REPO + "@sha256:" + "b" * 64


class FakeAws:
    prefix = ["aws", "--profile", "mango-fault-lab", "--region", "ap-southeast-2"]
    environment = {}

    def __init__(self):
        self.calls = []
        self.image = BASELINE
        self.mapping = "Disabled"
        self.busy = False
        self.copied = False
        self.item = None
        self.fail_copy = False
        self.warmup_error = False
        self.logs = []
        self.policy = json.dumps({"deadLetterTargetArn": "arn:aws:sqs:ap-southeast-2:236843345549:dlq", "maxReceiveCount": 5})
        self.configuration = {"State": "Active", "LastUpdateStatus": "Successful", "Timeout": 120, "MemorySize": 3008}
        self.source = {"predictionId": {"S": exp.DEFAULT_SOURCE}, "status": {"S": "COMPLETED"},
                       "userId": {"S": "user"}, "imageKey": {"S": f"uploads/user/{exp.DEFAULT_SOURCE}.jpg"},
                       "contentType": {"S": "image/jpeg"}}

    def outputs(self, stack):
        if stack.endswith("-runtime"):
            return {"WorkerQueueMappingId": "mapping"}
        return {"DataBucketName": "data", "ModelBucketName": "model", "PredictionsTableName": "predictions",
                "UploadQueueUrl": "queue", "UploadDeadLetterQueueUrl": "dlq"}

    def run(self, *args):
        self.calls.append(args)
        key = args[:2]
        if key == ("sts", "get-caller-identity"):
            return {"Account": ACCOUNT}
        if key == ("lambda", "get-function"):
            return {"Code": {"ResolvedImageUri": self.image}, "Configuration": dict(self.configuration)}
        if key == ("sqs", "get-queue-attributes"):
            return {"Attributes": {"QueueArn": "queue-arn", "VisibilityTimeout": "720", "RedrivePolicy": self.policy,
                                   "ApproximateNumberOfMessages": str(int(self.busy)),
                                   "ApproximateNumberOfMessagesNotVisible": "0", "ApproximateNumberOfMessagesDelayed": "0"}}
        if key == ("dynamodb", "get-item"):
            prediction = json.loads(args[args.index("--key") + 1])["predictionId"]["S"]
            return {"Item": self.source if prediction == exp.DEFAULT_SOURCE else self.item or {}}
        if key == ("s3api", "head-object"):
            return {"ETag": '"source-etag"', "ContentLength": 38349}
        if key == ("s3api", "get-bucket-notification-configuration"):
            return {"QueueConfigurations": [{"QueueArn": "queue-arn", "Events": ["s3:ObjectCreated:*"]}]}
        if key == ("ecr", "describe-images"):
            return {"imageDetails": [{"imageDigest": "sha256:" + "b" * 64}]}
        if key == ("lambda", "update-event-source-mapping"):
            self.mapping = "Enabled" if "--enabled" in args else "Disabled"
            return {}
        if key == ("lambda", "get-event-source-mapping"):
            return {"State": self.mapping}
        if key == ("sqs", "set-queue-attributes"):
            self.policy = json.loads(args[args.index("--attributes") + 1])["RedrivePolicy"]
            return {}
        if key == ("lambda", "invoke"):
            return {"FunctionError": "Unhandled"} if self.warmup_error else {}
        if key == ("dynamodb", "put-item"):
            self.item = json.loads(args[args.index("--item") + 1])
            assert self.item["predictionId"] != self.source["predictionId"]
            assert "attribute_not_exists(predictionId)" in args
            return {}
        if key == ("s3api", "copy-object"):
            if self.fail_copy:
                raise exp.LabError("Copy failed")
            self.copied = True
            return {"CopyObjectResult": {"ETag": '"source-etag"'}}
        if key == ("logs", "filter-log-events"):
            return {"events": self.logs}
        raise AssertionError(args)

    def deploy(self, *args):
        self.calls.append(args)
        self.image = next(a.split("=", 1)[1] for a in args if a.startswith("WorkerImageUri="))


def sample_events(prediction, omit=None):
    events = []
    start = datetime(2026, 11, 29, 8, tzinfo=timezone.utc)
    for count in range(1, 12):
        if count == omit:
            continue
        when = (start + timedelta(seconds=(count - 1) * 720)).isoformat()
        events.append({"message": f"ATTEMPT utc={when} prediction={prediction} receive_count={count}"})
        if count <= 10:
            events.append({"message": f"FAULT_TEST utc={when} prediction={prediction} receive_count={count}"})
    return events


class TenFaultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        real_root = exp.ROOT
        for name in ("backend/worker", "ml", "infra"):
            shutil.copytree(real_root / name, self.root / name)
        self.fake = FakeAws()
        self.args = argparse.Namespace(profile="mango-fault-lab", region="ap-southeast-2", lab="mango-fr-phat",
                                       source_prediction=exp.DEFAULT_SOURCE, dry_run=False, run="latest")
        self.patches = [patch.object(exp, "ROOT", self.root), patch.object(exp, "Aws", return_value=self.fake),
                        patch.object(exp.time, "sleep"), patch.object(exp.subprocess, "run", side_effect=self.external)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def external(self, command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "fake-sha-or-password", "")

    def start(self):
        with contextlib.redirect_stdout(io.StringIO()):
            exp.start(self.args)
        return exp.read_state("latest")

    def test_start_creates_one_new_request_real_copy_and_no_sqs_injection(self):
        state = self.start()
        self.assertTrue(self.fake.copied)
        self.assertEqual(self.fake.mapping, "Enabled")
        self.assertEqual(self.fake.image, EXPERIMENT)
        self.assertEqual(json.loads(self.fake.policy)["maxReceiveCount"], 11)
        self.assertEqual(self.fake.item["status"]["S"], "PENDING_UPLOAD")
        self.assertNotEqual(state["prediction"], exp.DEFAULT_SOURCE)
        self.assertEqual(self.fake.source["status"]["S"], "COMPLETED")
        self.assertEqual(sum(call[:2] == ("dynamodb", "put-item") for call in self.fake.calls), 1)
        self.assertFalse(any(call[1] in ("send-message", "receive-message", "purge-queue", "delete-item")
                             for call in self.fake.calls))
        self.assertIn("MAX_RECEIVE_COUNT = 5", (self.root / "backend/worker/handler.py").read_text())
        self.assertIn("MAX_RECEIVE_COUNT = 11", (Path(state["directory"]) / "context/backend/worker/handler.py").read_text())
        deployment = next(call for call in self.fake.calls if call[:2] == ("cloudformation", "deploy"))
        self.assertIn("FaultTestFailAttempts=10", deployment)
        self.assertIn("FaultTestPredictionIds=" + state["prediction"], deployment)

    def test_busy_queue_blocks_before_mutation_or_files(self):
        self.fake.busy = True
        with self.assertRaisesRegex(exp.LabError, "not empty"):
            self.start()
        self.assertFalse(exp.base().exists())
        self.assertFalse(self.fake.copied)

    def test_dry_run_does_not_build_write_or_mutate(self):
        self.args.dry_run = True
        with contextlib.redirect_stdout(io.StringIO()):
            exp.start(self.args)
        self.assertFalse(exp.base().exists())
        self.assertEqual(self.fake.image, BASELINE)

    def test_warmup_failure_restores_before_creating_request(self):
        self.fake.warmup_error = True
        with self.assertRaisesRegex(exp.LabError, "warmup failed"):
            self.start()
        self.assertIsNone(self.fake.item)
        self.assertEqual(self.fake.image, BASELINE)
        self.assertEqual(self.fake.mapping, "Disabled")
        self.assertEqual(json.loads(self.fake.policy)["maxReceiveCount"], 5)
        self.assertFalse((exp.base() / "active.json").exists())

    def test_copy_failure_restores_and_preserves_new_record_evidence(self):
        self.fake.fail_copy = True
        with self.assertRaisesRegex(exp.LabError, "Copy failed"):
            self.start()
        self.assertIsNotNone(self.fake.item)
        self.assertEqual(self.fake.image, BASELINE)
        self.assertFalse((exp.base() / "active.json").exists())
        self.assertTrue(exp.read_state("latest")["restored"])

    def test_pending_collect_does_not_restore_during_retries(self):
        state = self.start()
        self.fake.item["status"] = {"S": "RETRYING"}
        with contextlib.redirect_stdout(io.StringIO()):
            result = exp.collect(self.args)
        self.assertEqual(result["final_status"], "RETRYING")
        self.assertEqual(self.fake.image, EXPERIMENT)
        self.assertTrue((exp.base() / "active.json").exists())

    def test_completed_collect_checks_ten_faults_and_restores(self):
        state = self.start()
        self.fake.logs = sample_events(state["prediction"])
        self.fake.item.update(status={"S": "COMPLETED"}, completedAt={"S": "2026-11-29T10:00:05+00:00"})
        with contextlib.redirect_stdout(io.StringIO()):
            result = exp.collect(self.args)
        self.assertTrue(result["exact_ten_failures_then_receive_11"])
        self.assertEqual(result["recovery_seconds"], 7205)
        self.assertEqual((result["injected_failures"], result["observed_attempts"]), (10, 11))
        self.assertEqual(self.fake.image, BASELINE)
        self.assertEqual(self.fake.mapping, "Disabled")
        self.assertEqual(json.loads(self.fake.policy)["maxReceiveCount"], 5)
        self.assertTrue((Path(state["directory"]) / "results.csv").is_file())

    def test_missing_failure_does_not_claim_exact_experiment_passed(self):
        state = self.start()
        result = exp.summarize(state, {"status": {"S": "COMPLETED"},
                                      "completedAt": {"S": "2026-11-29T10:00:05+00:00"}},
                               sample_events(state["prediction"], omit=2))
        self.assertFalse(result["exact_ten_failures_then_receive_11"])

    def test_second_start_is_blocked_while_experiment_active(self):
        self.start()
        with self.assertRaisesRegex(exp.LabError, "already active"):
            self.start()


if __name__ == "__main__":
    unittest.main()
