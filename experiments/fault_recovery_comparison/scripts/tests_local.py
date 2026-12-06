"""Offline tests. No AWS SDK client is constructed by these fixtures."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import run
from cloud import dump, load
from evidence import case_metrics, platform
from report import generate, summarize


def event(timestamp, message, stream="s"):
    return {"timestamp":timestamp,"ingestionTime":timestamp,"logStreamName":stream,"message":message}


def trace(timestamp, kind, case, request="req", attempt=1, **extra):
    data={"kind":kind,"utc":f"2026-12-03T08:{timestamp // 60:02}:{timestamp % 60:02}+00:00",
          "event_utc":"2026-12-03T08:00:00+00:00","request":request,"id":case["id"],
          "attempt":attempt,"sequencer":"F1","message":"message" if case["architecture"]=="B" else None,
          **extra}
    return event(timestamp*1000,"[INFO] CMP "+json.dumps(data))


def execution(start, end, *lines, request="req", init="", status=""):
    return [event(start*1000,"START RequestId: "+request),*lines,
            event(end*1000,f"REPORT RequestId: {request} Duration: 120.50 ms\tBilled Duration: 121 ms{init}{status}")]


class StateTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root=Path(self.directory.name)
        self.run_patch=patch.object(run,"RUN",self.root)
        self.run_patch.start()
        self.addCleanup(self.run_patch.stop)
        self.plan=run.fixture_plan()
        self.state=run.initial(self.plan)

    def test_fresh_prepare_writes_ready_marker_only_after_verification(self):
        from argparse import Namespace

        def fake_deploy(plan, aws, directory):
            self.assertFalse((directory/"prepared.json").exists())
            self.assertEqual(len(load(directory/"submission_manifest.json")["cases"]),14)
            dump(directory/"image.json",{"image":"fixture-image"})

        with (
            patch.object(run,"AWS"),
            patch.object(run,"original",return_value={"region":"ap-southeast-2"}),
            patch.object(run.shutil,"which",return_value="/usr/local/bin/docker"),
            patch.object(run.subprocess,"run") as docker,
            patch.object(run,"image_bytes",return_value=(b"image",{"suffix":".jpg"})),
            patch.object(run,"deploy",side_effect=fake_deploy),
            patch.object(run,"verify_ready",return_value={"verified":True}),
            patch.object(run,"RESULTS",self.root/"results"),
            patch("builtins.print"),
        ):
            run.prepare(Namespace(image=None))

        docker.assert_called_once_with(["docker","info","--format","{{.ServerVersion}}"],check=True)
        self.assertEqual(load(self.root/"prepared.json")["image"],"fixture-image")
        self.assertEqual(load(self.root/"progress.json")["runner_state"],"READY")

    def test_start_rejects_missing_or_partial_prepare_without_spawning(self):
        with patch.object(run.subprocess,"Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError,"prepare successfully"):
                run.launch(resume=False,caffeinate=True)
            dump(self.root/"submission_manifest.json",self.plan)
            run.checkpoint(self.state)
            with self.assertRaisesRegex(RuntimeError,"prepare successfully"):
                run.launch(resume=False,caffeinate=True)
        spawn.assert_not_called()

    def test_caffeinate_launch_uses_detached_session_after_prepare(self):
        dump(self.root/"submission_manifest.json",self.plan)
        run.checkpoint(self.state)
        dump(self.root/"prepared.json",{"run":self.plan["run"]})
        with (
            patch.object(run.sys,"platform","darwin"),
            patch.object(run.shutil,"which",return_value="/usr/bin/caffeinate"),
            patch.object(run.subprocess,"Popen") as spawn,
            patch("builtins.print"),
        ):
            run.launch(resume=False,caffeinate=True)
        self.assertEqual(spawn.call_args.args[0][:2],["/usr/bin/caffeinate","-i"])
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])

    def expired_comparison(self):
        self.state.update(state="INCOMPLETE",started_utc="2020-01-01T00:00:00+00:00",
                          halt_reason=run.DEADLINE_REACHED)
        for case in self.plan["cases"]:
            name=case["name"]
            if case["mode"]=="baseline" or name.startswith("A1-") or name in {"B1-R01","B1-R02"}:
                self.state["cases"][name].update(stage="VERIFIED",metrics={"finding":"VERIFIED"})

    def test_new_window_requires_only_verified_and_untouched_cases(self):
        self.expired_comparison()
        names=[case["name"] for case in run.pending_for_new_window(self.plan,self.state)]
        self.assertEqual(names,["B1-R03","B1-R04","B1-R05","A-HardTimeout","A-Duplicate"])
        self.state["cases"]["B1-R03"]["upload_intent_utc"]=run.now()
        with self.assertRaisesRegex(RuntimeError,"unresolved submission"):
            run.pending_for_new_window(self.plan,self.state)
        self.state["cases"]["B1-R03"]["stage"]="SUBMITTED"
        with self.assertRaisesRegex(RuntimeError,"is unresolved"):
            run.pending_for_new_window(self.plan,self.state)

    def test_expired_cloudwatch_block_can_reopen_only_untouched_cases(self):
        self.expired_comparison()
        self.state.update(state="BLOCKED",window_started_utc=self.state["started_utc"],
                          error='Connection closed at "https://logs.ap-southeast-2.amazonaws.com/".')
        self.state.pop("halt_reason")
        self.assertEqual(len(run.pending_for_new_window(self.plan,self.state)),5)
        self.state["window_started_utc"]=run.now()
        with self.assertRaisesRegex(RuntimeError,"expired observation window"):
            run.pending_for_new_window(self.plan,self.state)

    def test_expired_dynamodb_timeout_can_reopen_untouched_cases(self):
        self.expired_comparison()
        self.state.update(window_started_utc=self.state["started_utc"],
                          error='Connect timeout on endpoint URL: "https://dynamodb.ap-southeast-2.amazonaws.com/".')
        self.state.pop("halt_reason")
        self.assertEqual(len(run.pending_for_new_window(self.plan,self.state)),5)

    def test_cloudwatch_retries_same_page_after_connection_closed(self):
        from botocore.exceptions import ConnectionClosedError
        aws=Mock()
        reader=aws.return_value.filter_log_events
        reader.side_effect=[
            {"events":[{"eventId":"a1"}],"nextToken":"page-2"},
            ConnectionClosedError(endpoint_url="https://logs.ap-southeast-2.amazonaws.com/"),
            {"events":[{"eventId":"a2"}]},
            {"events":[]},
        ]
        with patch.object(run.time,"sleep") as sleep, patch("builtins.print"):
            result=run.get_logs(aws,{"WorkerA":"worker-a","WorkerB":"worker-b"},run.now())
        self.assertEqual(result,{"A":[{"eventId":"a1"},{"eventId":"a2"}],"B":[]})
        sleep.assert_called_once_with(2)
        self.assertEqual(reader.call_args_list[1],reader.call_args_list[2])

    def test_cloudwatch_connection_retries_are_bounded(self):
        from botocore.exceptions import EndpointConnectionError
        aws=Mock()
        reader=aws.return_value.filter_log_events
        reader.side_effect=EndpointConnectionError(endpoint_url="https://logs.ap-southeast-2.amazonaws.com/")
        with patch.object(run.time,"sleep"), patch("builtins.print"):
            with self.assertRaises(EndpointConnectionError):
                run.get_logs(aws,{"WorkerA":"worker-a"},run.now())
        self.assertEqual(reader.call_count,4)

    def test_new_window_preserves_evidence_start_and_submits_only_next_wave(self):
        self.expired_comparison()
        self.plan["baseline"]={}
        dump(self.root/"submission_manifest.json",self.plan)
        dump(self.root/"prepared.json",{"image":"image"})
        run.checkpoint(self.state)
        aws=Mock()
        aws.table.return_value.get_item.return_value={}
        scheduled=[]

        def submit_case(aws, plan, outputs, state, case):
            scheduled.append(case["name"])
            state["cases"][case["name"]]["stage"]="SUBMITTED"
            if len(scheduled)==2:
                (self.root/"pause").touch()

        # Pause after the first scheduled wave without waiting on a real AWS service.
        resources={"TableA":"table-a","TableB":"table-b"}
        with (
            run.locked() as lock,
            patch.object(run,"AWS",return_value=aws),
            patch.object(run,"original",return_value={}),
            patch.object(run,"verify_ready",return_value={"outputs":resources}),
            patch.object(run,"confirm_object",return_value=None),
            patch.object(run,"get_logs",return_value={}) as get_logs,
            patch.object(run,"observe"),
            patch.object(run,"submit",side_effect=submit_case),
            patch("report.generate"),
            patch("builtins.print"),
        ):
            run.worker(lock.fileno(),new_window=True)

        resumed=load(self.root/"checkpoint.json")
        self.assertEqual(get_logs.call_args.args[-1],self.state["started_utc"])
        self.assertEqual(resumed["started_utc"],self.state["started_utc"])
        self.assertIn("window_started_utc",resumed)
        self.assertEqual(scheduled,["B1-R03","B1-R04"])
        self.assertEqual(resumed["cases"]["A1-R05"],self.state["cases"]["A1-R05"])

    def test_matrix_and_bounded_waves(self):
        self.assertEqual(len({c['id'] for c in self.plan["cases"]}),14)
        self.assertEqual([c["name"] for c in run.next_cases(self.plan,self.state["cases"])],["A-Baseline","B-Baseline"])
        self.state["cases"]["A-Baseline"]["stage"]="VERIFIED"
        self.assertEqual([c["name"] for c in run.next_cases(self.plan,self.state["cases"])],["B-Baseline"])
        self.state["cases"]["B-Baseline"]["stage"]="VERIFIED"
        selected=run.next_cases(self.plan,self.state["cases"])
        self.assertEqual([x["architecture"] for x in selected],["A","A","B","B"])
        for case in selected:
            self.state["cases"][case["name"]]["stage"]="SUBMITTED"
        self.assertEqual(run.next_cases(self.plan,self.state["cases"]),[])

    def test_failed_baseline_prevents_submissions(self):
        self.state["cases"]["A-Baseline"]["stage"]="FAILED"
        self.assertEqual(run.next_cases(self.plan,self.state["cases"]),[])

    def test_checkpoint_roundtrip_includes_upload_intent_and_no_retry(self):
        case=self.plan["cases"][0]
        self.state["cases"][case["name"]].update(stage="UPLOAD_INTENT",created_utc=run.now())
        run.checkpoint(self.state)
        resumed=load(self.root/"checkpoint.json")
        aws=Mock()
        aws.table.return_value.get_item.return_value={}
        with patch.object(run,"confirm_object",return_value=None):
            run.submit(aws,self.plan,{"TableA":"table"},resumed,case)
        self.assertEqual(resumed["cases"][case["name"]]["stage"],"UNCERTAIN")
        aws.assert_not_called()

    def test_uncertain_upload_can_reconcile_existing_object_only(self):
        case=self.plan["cases"][0]
        self.state["cases"][case["name"]].update(stage="UNCERTAIN",created_utc=run.now())
        aws=Mock()
        aws.table.return_value.get_item.return_value={"Item":{"imageKey":case["key"],
                                   "comparisonRun":self.plan["run"],"userId":"comparison"}}
        with patch.object(run,"confirm_object",return_value={"ETag":"seen"}):
            run.submit(aws,self.plan,{"TableA":"table"},self.state,case)
        self.assertTrue(self.state["cases"][case["name"]]["reconciled"])
        self.assertEqual(self.state["cases"][case["name"]]["stage"],"SUBMITTED")
        aws.assert_not_called()

    def test_pause_after_seed_prevents_upload(self):
        case=self.plan["cases"][0]
        import hashlib
        (self.root/"input-image").write_bytes(b"image")
        self.plan["image"]={"sha256":hashlib.sha256(b"image").hexdigest()}
        (self.root/"pause").touch()
        aws=Mock()
        aws.table.return_value.get_item.return_value={}
        with patch.object(run,"confirm_object",return_value=None):
            run.submit(aws,self.plan,{"TableA":"table"},self.state,case)
        self.assertEqual(self.state["cases"][case["name"]]["stage"],"SEEDING")
        aws.assert_not_called()

    def test_replay_intent_is_not_automatically_reissued(self):
        entry=self.state["cases"]["A-Duplicate"]
        entry["replays"]["during"]="INTENT"
        aws=Mock()
        run.replay_once(aws,{},self.state,entry,"id","during",{},[])
        aws.assert_not_called()
        run.replay_once(aws,{},self.state,entry,"id","during",{},[{"kind":"delivery","replay":"during"}])
        self.assertEqual(entry["replays"]["during"],"SEEN")

    def test_detached_child_keeps_inherited_lock_after_parent_releases(self):
        with run.locked() as lock:
            child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(1.4)"],
                                    pass_fds=(lock.fileno(),),start_new_session=True,
                                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            with self.assertRaises(BlockingIOError):
                with run.locked():
                    self.fail("lock unexpectedly released")
        finally:
            child.wait(timeout=4)
        with run.locked():
            self.assertEqual(child.returncode,0)

    def test_auth_classification_and_pause_progress(self):
        self.assertTrue(run.is_auth(RuntimeError("Your session has expired. Please reauthenticate")))
        self.assertFalse(run.is_auth(RuntimeError("Wrong AWS account")))
        self.state.update(state="PAUSED",auth="expired_or_unavailable")
        run.persist(self.plan,self.state)
        self.assertEqual(load(self.root/"progress.json")["remaining_cases"],14)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.plan=run.fixture_plan()
        self.case=self.plan["cases"][2]

    def test_shared_async_request_id_does_not_overwrite_billing(self):
        single=self.case
        data=execution(0,2,trace(0,"delivery",single),trace(0,"attempt",single),trace(0,"fault",single),
                       trace(1,"failure_written",single,status="RETRYING"),init=" Init Duration: 5.00 ms")
        data+=execution(60,61,trace(60,"delivery",single),trace(60,"attempt",single,attempt=2))
        inv,unmatched=platform(data)
        self.assertFalse(unmatched)
        item={"status":"COMPLETED","completedAt":"2026-12-03T08:01:00.400000+00:00"}
        result=case_metrics(single,item,data,inv)
        self.assertEqual(result["finding"],"VERIFIED")
        self.assertEqual(result["recovery_s"],60.4)
        self.assertEqual(result["billed_ms"],242)
        self.assertEqual(result["temperatures"],["cold","warm"])

    def test_timeout_ack_is_finding_not_success(self):
        case=self.plan["cases"][-2]
        data=execution(0,120,trace(0,"delivery",case),trace(0,"attempt",case),
                       trace(1,"timeout_injected",case),status=" Status: timeout")
        data+=execution(180,181,trace(180,"delivery",case),trace(180,"lease_ack",case))
        inv,_=platform(data)
        result=case_metrics(case,{"status":"PROCESSING","leaseUntil":1},data,inv)
        self.assertTrue(result["timeout_observed"])
        self.assertEqual(result["finding"],"LEASE_BLOCKED_RETRY_ACKNOWLEDGED")
        self.assertIsNone(result["completed_utc"])
        self.assertIsNone(result["destination"])

    def test_duplicate_reports_overlap_only_when_it_was_observed(self):
        case=self.plan["cases"][-1]
        data=execution(0,3,trace(0,"delivery",case),trace(0,"attempt",case))
        for begin,label,status in ((1,"during","PROCESSING"),(4,"after","COMPLETED")):
            group=execution(begin,begin+1,trace(begin,"delivery",case,request=label,replay=label),
                            trace(begin,"duplicate_skip",case,request=label,replay=label,status=status),request=label)
            for entry in group:
                entry["logStreamName"]=label
            data+=group
        result=case_metrics(case,{"status":"COMPLETED","completedAt":"2026-12-03T08:00:03+00:00"},
                            data,platform(data)[0])
        self.assertEqual(result["finding"],"DUPLICATE_CONCURRENT_AND_AFTER")

    def test_timeout_waits_for_all_three_reports_before_finalizing(self):
        case=self.plan["cases"][-2]
        data=execution(0,120,trace(0,"delivery",case),trace(0,"attempt",case),
                       trace(1,"timeout_injected",case),status=" Status: timeout")
        data+=execution(180,181,trace(180,"delivery",case))
        destination={"key":"failure", "record":{"requestContext":{"requestId":"req",
                     "condition":"RetriesExhausted","approximateInvokeCount":3}}}
        item={"status":"PROCESSING"}
        self.assertIsNone(case_metrics(case,item,data,platform(data)[0],destination)["finding"])
        data+=execution(300,301,trace(300,"delivery",case))
        result=case_metrics(case,item,data,platform(data)[0],destination)
        self.assertEqual(result["finding"],"TIMEOUT_FAILURE_CAPTURED")

    def test_post_completion_replay_does_not_claim_overlap(self):
        case=self.plan["cases"][-1]
        data=execution(0,2,trace(0,"delivery",case),trace(0,"attempt",case))
        data+=execution(4,5,trace(4,"delivery",case,request="final",replay="after"),
                        trace(4,"duplicate_skip",case,request="final",replay="after",status="COMPLETED"),
                        request="final")
        item={"status":"COMPLETED","completedAt":"2026-12-03T08:00:02+00:00"}
        self.assertIsNone(case_metrics(case,item,data,platform(data)[0])["finding"])
        result=case_metrics(case,item,data,platform(data)[0],post_completion_only=True)
        self.assertEqual(result["finding"],"DUPLICATE_POST_COMPLETION_ONLY")
        self.assertFalse(result["duplicate_overlap"])

    def test_missing_samples_are_not_estimated(self):
        b=summarize([])[1]
        self.assertIsNone(b["mean_s"])
        self.assertIsNone(b["within_120_pct"])

    def test_worker_reuses_baseline_lease_for_authorized_timeout(self):
        from types import ModuleType
        backend=ModuleType("backend")
        package=ModuleType("backend.worker")
        base=Mock()
        base.parse_image_key.return_value=("comparison",self.plan["cases"][-2]["id"])
        base.utc_now.return_value="2026-12-03T08:00:00+00:00"
        previous=Mock()
        previous.claim.return_value=("token",1)
        package.handler, package.native_handler=base,previous
        case=self.plan["cases"][-2]
        env={"CMP_ARCH":"A","CMP_MODES":json.dumps({case["id"]:"timeout"}),"DATA_BUCKET":"isolated"}
        with patch.dict(sys.modules,{"backend":backend,"backend.worker":package}),patch.dict(os.environ,env):
            module=importlib.import_module("worker")
        record={"eventSource":"aws:s3","eventName":"ObjectCreated:Put","eventTime":"start",
                "s3":{"bucket":{"name":"isolated"},"object":{"key":case["key"],"sequencer":"F1"}}}
        # Simulate abrupt runtime termination, which cannot be caught by except Exception.
        class Terminated(BaseException):
            pass
        scope=Mock(aws_request_id="req",log_stream_name="stream")
        scope.get_remaining_time_in_millis.return_value=123
        with patch.dict(os.environ,env),patch.object(module.time,"sleep",side_effect=Terminated) as sleeping:
            with self.assertRaises(Terminated):
                module.process(record,scope)
        sleeping.assert_called_once_with(5.123)
        previous.record_failure.assert_not_called()


def dry_run():
    with tempfile.TemporaryDirectory(prefix="mango-comparison-dry-") as temp:
        root=Path(temp)
        plan=run.fixture_plan()
        state=run.initial(plan)
        with patch.object(run,"RUN",root/"runtime"):
            run.persist(plan,state)
            first=run.next_cases(plan,state["cases"])
            assert {c["name"] for c in first}=={"A-Baseline","B-Baseline"}
            for case in first:
                state["cases"][case["name"]]["stage"]="VERIFIED"
            run.persist(plan,state)
            resumed=load(root/"runtime/checkpoint.json")
            assert len(run.next_cases(plan,resumed["cases"]))==4
            assert load(root/"runtime/progress.json")["remaining_cases"]==12
        generate(plan,state,out=root,plots=False)
        assert (root/"results/raw_results.csv").exists()
    print("Dry-run passed: 14 IDs, two baseline gates, four-case bound, durable resume and local report. No AWS calls.")


if __name__=="__main__":
    unittest.main()
