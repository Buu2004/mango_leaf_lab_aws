"""Offline tests: no AWS calls or Docker required."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "deploy_local_worker", Path(__file__).with_name("deploy_local_worker.py")
)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

ACCOUNT = "236843345549"
IMAGE = f"{ACCOUNT}.dkr.ecr.ap-southeast-2.amazonaws.com/mango-fr-phat-worker@sha256:" + "a" * 64


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "lab-private").mkdir()
        (self.root / "lab-private/worker-image.txt").write_text(IMAGE)
        self.calls = []
        self.deployed = False
        self.active_mapping = False
        self.fail_deploy = False
        self.main_outputs = {
            "DataBucketName": "lab-data", "ModelBucketName": "lab-model",
            "PredictionsTableName": "lab-predictions", "UploadQueueUrl": "https://sqs.example/queue",
            "UploadDeadLetterQueueUrl": "https://sqs.example/dlq", "ApiBaseUrl": "https://api.example",
        }

    def run_cli(self, command, **kwargs):
        self.calls.append(command)
        self.assertEqual(command[:5], ["aws", "--profile", "mango-fault-lab", "--region", "ap-southeast-2"])
        self.assertNotIn("AWS_ACCESS_KEY_ID", kwargs["env"])
        args = command[5:]
        result = {}
        if args[:2] == ["sts", "get-caller-identity"]:
            result = {"Account": ACCOUNT}
        elif args[:2] == ["cloudformation", "describe-stacks"]:
            stack = args[args.index("--stack-name") + 1]
            if stack.endswith("-runtime"):
                if not self.deployed and not self.active_mapping:
                    return subprocess.CompletedProcess(command, 1, "", "ValidationError: Stack does not exist")
                outputs = {"WorkerQueueMappingId": "mapping-id"}
            else:
                outputs = self.main_outputs
            result = {"Stacks": [{"StackStatus": "CREATE_COMPLETE", "Outputs": [
                {"OutputKey": key, "OutputValue": value} for key, value in outputs.items()
            ]}]}
        elif args[:2] == ["sqs", "get-queue-attributes"]:
            result = {"Attributes": {"QueueArn": f"arn:aws:sqs:ap-southeast-2:{ACCOUNT}:queue"}}
        elif args[:2] == ["cloudformation", "deploy"]:
            if self.fail_deploy:
                raise subprocess.CalledProcessError(1, command)
            self.deployed = True
            return subprocess.CompletedProcess(command, 0, "", "")
        elif args[:2] == ["lambda", "get-event-source-mapping"]:
            result = {"State": "Enabled" if self.active_mapping else "Disabled", "BatchSize": 1,
                      "FunctionResponseTypes": ["ReportBatchItemFailures"],
                      "ScalingConfig": {"MaximumConcurrency": 2}}
        return subprocess.CompletedProcess(command, 0, json.dumps(result), "")

    def invoke(self, args=None):
        with (patch.object(worker, "ROOT", self.root),
              patch.object(worker.subprocess, "run", side_effect=self.run_cli),
              patch.dict(worker.os.environ, {"AWS_ACCESS_KEY_ID": "stale-credential"}),
              contextlib.redirect_stdout(io.StringIO())):
            worker.main(args or [])

    def test_deploy_without_shell_variables_writes_reloadable_config(self):
        self.invoke()
        deploy = next(command for command in self.calls if command[5:7] == ["cloudformation", "deploy"])
        self.assertIn("FaultTestEnabled=0", deploy)
        self.assertIn("FaultTestPredictionIds=", deploy)
        self.assertIn(f"WorkerImageUri={IMAGE}", deploy)
        path = self.root / "lab-private/runtime-env.sh"
        subprocess.run(["zsh", "-n", str(path)], check=True)
        result = subprocess.run(["zsh", "-c", 'source "$1"; print -r -- "$AWS_REGION|$MAPPING_ID|$WORKER_IMAGE"',
                                 "test", str(path)], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), f"ap-southeast-2|mapping-id|{IMAGE}")

    def test_dry_run_does_not_deploy_or_write_environment(self):
        self.invoke(["--dry-run"])
        self.assertFalse(self.deployed)
        self.assertFalse((self.root / "lab-private/runtime-env.sh").exists())

    def test_rejects_image_from_another_account_before_deploy(self):
        (self.root / "lab-private/worker-image.txt").write_text(IMAGE.replace(ACCOUNT, "111111111111"))
        with self.assertRaisesRegex(worker.LabError, "does not match"):
            self.invoke()
        self.assertFalse(self.deployed)

    def test_rejects_missing_digest_before_any_aws_call(self):
        (self.root / "lab-private/worker-image.txt").write_text("None")
        with self.assertRaisesRegex(worker.LabError, "full sha256"):
            self.invoke()
        self.assertEqual(self.calls, [])

    def test_existing_enabled_mapping_prevents_reconfiguration(self):
        self.active_mapping = True
        with self.assertRaisesRegex(worker.LabError, "Disable it"):
            self.invoke()
        self.assertFalse(self.deployed)

    def test_failed_deploy_stops_before_waiter_and_environment_write(self):
        self.fail_deploy = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertFalse(any(command[5:7] == ["lambda", "wait"] for command in self.calls))
        self.assertFalse((self.root / "lab-private/runtime-env.sh").exists())


if __name__ == "__main__":
    unittest.main()
