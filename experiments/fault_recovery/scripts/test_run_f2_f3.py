"""Offline checks for baseline F2/F3 and real DLQ-body verification."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_f2_f3 as runner
from test_ten_fault_recovery import FakeAws, BASELINE


class ScenarioAws(FakeAws):
    def __init__(self):
        super().__init__()
        self.dlq_messages = []
        self.fault_env = {"MANGO_FAULT_TEST_ENABLED": "0", "MANGO_FAULT_TEST_PREDICTION_IDS": "",
                          "MANGO_FAULT_TEST_FAIL_ATTEMPTS": "0"}
        self.source_busy = False

    def run(self, *args):
        key = args[:2]
        if key == ("lambda", "get-function"):
            result = super().run(*args)
            result["Configuration"]["Environment"] = {"Variables": dict(self.fault_env)}
            return result
        if key == ("lambda", "get-function-configuration"):
            return {"Environment": {"Variables": dict(self.fault_env)}}
        if key == ("lambda", "get-event-source-mapping"):
            return {"State": self.mapping, "BatchSize": 1, "FunctionResponseTypes": ["ReportBatchItemFailures"]}
        if key == ("sqs", "get-queue-attributes"):
            result = super().run(*args)
            url = args[args.index("--queue-url") + 1]
            result["Attributes"]["ApproximateNumberOfMessages"] = str(int(bool(self.dlq_messages) if url == "dlq" else self.source_busy))
            return result
        if key == ("sqs", "receive-message"):
            self.calls.append(args)
            assert args[args.index("--queue-url") + 1] == "dlq"
            return {"Messages": self.dlq_messages}
        return super().run(*args)

    def deploy(self, *args):
        super().deploy(*args)
        mapping = {"FaultTestEnabled": "MANGO_FAULT_TEST_ENABLED", "FaultTestPredictionIds": "MANGO_FAULT_TEST_PREDICTION_IDS",
                   "FaultTestFailAttempts": "MANGO_FAULT_TEST_FAIL_ATTEMPTS"}
        for value in args:
            if "=" in value:
                key, content = value.split("=", 1)
                if key in mapping:
                    self.fault_env[mapping[key]] = content


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "infra").mkdir()
        shutil.copy2(runner.ROOT / "infra/worker-runtime.yaml", self.root / "infra/worker-runtime.yaml")
        (self.root / "lab-private").mkdir()
        (self.root / "lab-private/worker-image.txt").write_text(BASELINE)
        self.aws = ScenarioAws()
        self.args = argparse.Namespace(scenario="F2",profile="mango-fault-lab",region="ap-southeast-2",
                                       lab="mango-fr-phat",source_prediction=runner.engine.DEFAULT_SOURCE,dry_run=False)
        for item in [patch.object(runner,"ROOT",self.root),patch.object(runner.engine,"ROOT",self.root),
                     patch.object(runner.engine,"Aws",return_value=self.aws),patch.object(runner.engine.time,"sleep"),
                     patch.object(runner.subprocess,"run",return_value=subprocess.CompletedProcess([],0,"fake-sha",""))]:
            item.start();self.addCleanup(item.stop)

    def start(self, scenario):
        self.args.scenario=scenario
        with contextlib.redirect_stdout(io.StringIO()): runner.start(self.args)
        return runner.load(scenario)

    def events(self, state, count):
        values=[]
        for n in range(1,count+1):
            when=f"2026-11-30T10:{n:02d}:00+00:00"
            for kind in (["ATTEMPT","FAULT_TEST"] if n <= state["injected_fail_attempts"] else ["ATTEMPT"]):
                values.append({"message":f"{kind} utc={when} prediction={state['prediction']} receive_count={n}"})
        return values

    def test_f2_two_faults_then_third_completes_restores(self):
        state=self.start("F2")
        self.assertEqual(json.loads(self.aws.policy)["maxReceiveCount"],5)
        self.assertEqual(self.aws.image,BASELINE)
        self.assertEqual(self.aws.fault_env["MANGO_FAULT_TEST_FAIL_ATTEMPTS"],"2")
        self.aws.item.update(status={"S":"COMPLETED"},completedAt={"S":"2026-11-30T10:03:05+00:00"})
        self.aws.logs=self.events(state,3)
        with contextlib.redirect_stdout(io.StringIO()): result=runner.collect(self.args)
        summary=runner.engine.read_state(Path(state["directory"])/"state.json")
        self.assertTrue(result["restored"])
        self.assertTrue(json.loads((Path(state["directory"])/"summary.json").read_text())["scenario_passed"])
        self.assertEqual(self.aws.mapping,"Disabled")
        self.assertFalse((runner.base()/"active.json").exists())
        self.assertFalse(any(c[1]=="receive-message" for c in self.aws.calls))

    def test_f3_failed_does_not_restore_before_dlq_delivery(self):
        state=self.start("F3")
        self.aws.item.update(status={"S":"FAILED"},updatedAt={"S":"2026-11-30T10:05:00+00:00"})
        self.aws.logs=self.events(state,5)
        self.aws.source_busy=True
        with contextlib.redirect_stdout(io.StringIO()): result=runner.collect(self.args)
        self.assertFalse(result.get("restored",False))
        self.assertEqual(self.aws.mapping,"Enabled")
        self.assertTrue((runner.base()/"active.json").exists())

    def test_f3_verifies_matching_dlq_body_preserves_message_and_restores(self):
        state=self.start("F3")
        self.aws.item.update(status={"S":"FAILED"},updatedAt={"S":"2026-11-30T10:05:00+00:00"})
        self.aws.logs=self.events(state,5)
        self.aws.dlq_messages=[{"MessageId":"dlq-target","ReceiptHandle":"private-handle",
                               "Body":json.dumps({"Records":[{"s3":{"bucket":{"name":state["bucket"]},
                                                               "object":{"key":state["image_key"]}}}]})}]
        with contextlib.redirect_stdout(io.StringIO()): result=runner.collect(self.args)
        self.assertTrue(result["restored"])
        self.assertTrue(result["dlq_verified"])
        summary=json.loads((Path(state["directory"])/"summary.json").read_text())
        self.assertTrue(summary["scenario_passed"])
        self.assertIsNone(summary["recovery_seconds"])
        saved=list(Path(state["directory"]).glob('dlq-observation-*.json'))[0].read_text()
        self.assertNotIn('private-handle',saved)
        self.assertFalse(any(c[1] in ("delete-message","purge-queue") for c in self.aws.calls))

    def test_unrelated_dlq_message_is_not_success(self):
        state=self.start("F3")
        self.aws.item["status"]={"S":"FAILED"}
        self.aws.logs=self.events(state,5)
        self.aws.dlq_messages=[{"MessageId":"other","Body":'{"Records":[]}'}]
        with contextlib.redirect_stdout(io.StringIO()): result=runner.collect(self.args)
        self.assertFalse(result.get("restored",False))
        self.assertFalse(result.get("dlq_verified",False))

    def test_start_dry_run_writes_nothing(self):
        self.args.dry_run=True
        with contextlib.redirect_stdout(io.StringIO()):runner.start(self.args)
        self.assertFalse(runner.base().exists())
        self.assertIsNone(self.aws.item)

    def test_start_requires_disabled_mapping(self):
        self.aws.mapping="Enabled"
        with self.assertRaisesRegex(runner.LabError,"Disabled"):self.start("F2")

    def test_blocks_overlapping_f2_and_f3(self):
        self.start("F2")
        with self.assertRaisesRegex(runner.LabError,"already active"):self.start("F3")

    def test_f3_requires_empty_dlq_before_start(self):
        self.aws.dlq_messages=[{"MessageId":"old"}]
        with self.assertRaisesRegex(runner.LabError,"DLQ is not empty"):self.start("F3")


if __name__=="__main__": unittest.main()
