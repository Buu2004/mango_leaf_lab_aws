"""Detached state machine for Phase 2. Cloud operations require an explicit command."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from uuid import uuid4

from botocore.exceptions import (
    ClientError, ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError,
)

from cloud import (
    ACCOUNT, PREFIX, ROOT, AWS, cli, configure_stack, delta, deploy, dump, head,
    image_bytes, isolated, list_keys, load, now, original, require,
)
from evidence import case_metrics, platform, traces

RUN = Path(os.environ.get("CMP_RUN_DIR", ROOT/"runtime")).resolve()
RESULTS = ROOT/"results"
EVIDENCE = ROOT/"evidence"
TERMINAL = {"VERIFIED", "FINDING", "INCOMPLETE", "FAILED", "UNCERTAIN"}
WINDOW = {"baseline":450,"single": {"A":450,"B":1040},"timeout":850,"duplicate":450}
LIMIT = 28
SESSION_LIMIT = 85*60
DEADLINE_REACHED = "Global observation deadline reached"
READ_RETRY_DELAYS = (2, 4, 8)
READ_CONNECTION_ERRORS = (ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)


def make_cases(suffix):
    matrix = [(f"{a}-Baseline",a,"baseline",1) for a in "AB"]
    matrix += [(f"{a}1-R{i:02d}",a,"single",2) for i in range(1,6) for a in "AB"]
    matrix += [("A-HardTimeout","A","timeout",3),("A-Duplicate","A","duplicate",4)]
    result = []
    for name, architecture, mode, phase in matrix:
        ident = str(uuid4())
        result.append(dict(name=name,architecture=architecture,mode=mode,phase=phase,id=ident,
                           key=f"{PREFIX}{ident}{suffix}"))
    return result


def fixture_plan():
    return {"run":"dry-run", "stack":"dry-run","cases":make_cases(".jpg")}


def initial(plan):
    return {"run":plan["run"],"state":"READY","created_utc":now(),"started_utc":None,"error":None,
            "cases":{case["name"]:{"stage":"NEW","replays":{}} for case in plan["cases"]}}


def checkpoint(data):
    dump(RUN/"checkpoint.json",data)


def progress(plan, state):
    items=[]
    for case in plan["cases"]:
        entry=state["cases"][case["name"]]
        observed=entry.get("metrics",{})
        items.append({"case":case["name"],"phase":case["phase"],"prediction_id":case["id"],"stage":entry["stage"],
                      "latest_status":observed.get("latest_status"),"latest_attempt":observed.get("attempts",0),
                      "finding":observed.get("finding")})
    pending=[x for x in items if x["stage"] not in TERMINAL]
    dump(RUN/"progress.json",{"run":plan["run"],"runner_state":state["state"],
         "current_phase":min((x["phase"] for x in pending),default=None),"remaining_cases":len(pending),
         "elapsed_seconds":round(delta(state["started_utc"],now()),1) if state["started_utc"] else 0,
         "window_started_utc":state.get("window_started_utc",state["started_utc"]),
         "auth":state.get("auth","not_checked"),"error":state.get("error"),"updated_utc":now(),"cases":items})


@contextmanager
def locked():
    RUN.mkdir(parents=True,exist_ok=True)
    with (RUN/"runner.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield lock


def persist(plan, state):
    checkpoint(state)
    progress(plan,state)


def load_plan():
    return load(RUN/"submission_manifest.json")


def prepare(args):
    from report import BUDGET
    print(BUDGET,flush=True)
    with locked():
        aws=AWS()
        base=original(aws)
        manifest=RUN/"submission_manifest.json"
        if manifest.exists():
            plan=load_plan()
            require((RUN/"checkpoint.json").exists(),"Manifest exists without checkpoint; review before redeploying")
            require(load(RUN/"checkpoint.json")["state"]=="READY","Existing run already started")
            require(plan["baseline"]==base,"Original resources changed since prepare")
            require(args.image is None,"Existing immutable plan already defines the image")
            require(not (RUN/"prepared.json").exists(),"Already prepared; use start after reviewing")
        else:
            require(shutil.which("docker"),"Install and open Docker Desktop before prepare")
            try:
                subprocess.run(["docker","info","--format","{{.ServerVersion}}"],check=True)
            except subprocess.CalledProcessError as error:
                raise RuntimeError("Docker is unavailable. Open Docker Desktop, wait for startup, and retry prepare.") from error
            data, meta=image_bytes(aws,base,args.image)
            token=datetime_tag()
            plan={"run":token,"stack":f"mango-fr-phat-cmp-{token}","baseline":base,
                  "image":meta,"cases":make_cases(meta["suffix"])}
            (RUN/"input-image").write_bytes(data)
            checkpoint(initial(plan))
            dump(manifest,plan)
        deploy(plan,aws,RUN)
        image=load(RUN/"image.json")["image"]
        config=verify_ready(aws,plan,image)
        dump(RESULTS/"configuration_snapshots.json",config)
        dump(RUN/"prepared.json",{"run":plan["run"],"verified_utc":now(),"image":image})
        progress(plan,load(RUN/"checkpoint.json"))
        print("Prepared and verified. No test prediction has been submitted.")


def verify_ready(aws,plan,image,enabled=True):
    deadline=time.monotonic()+75
    while True:
        try:
            return isolated(aws,plan,image,enabled=enabled)
        except RuntimeError as error:
            if "transition" not in str(error) or time.monotonic()>=deadline:
                raise
            time.sleep(5)


def datetime_tag():
    from datetime import datetime
    return datetime.now().strftime("%y%m%d%H%M") + uuid4().hex[:5]


def pending_for_new_window(plan, state):
    closed = state["state"]=="INCOMPLETE" and state.get("halt_reason")==DEADLINE_REACHED
    window_start=state.get("window_started_utc")
    # Older checkpoints could lose the deadline marker after a read timed out.
    error=state.get("error") or ""
    expired_read_block = (state["state"] in {"BLOCKED","INCOMPLETE"} and not state.get("halt_reason") and window_start
                          and any(f"https://{service}.ap-southeast-2.amazonaws.com/" in error
                                  for service in ("logs","dynamodb"))
                          and delta(window_start,now())>SESSION_LIMIT)
    require((closed or expired_read_block) and state.get("started_utc"),
            "A new window requires an expired observation window with no unresolved cases.")
    pending=[]
    for case in plan["cases"]:
        entry=state["cases"][case["name"]]
        if entry["stage"]=="NEW":
            require(not (entry.get("upload_intent_utc") or entry.get("upload_ack_utc") or entry.get("replays")),
                    f"{case['name']} has an unresolved submission.")
            pending.append(case)
        else:
            require(entry["stage"] in {"VERIFIED","FINDING"} and entry.get("metrics",{}).get("finding"),
                    f"{case['name']} is unresolved; review evidence before opening a new window.")
    require(pending,"No unsubmitted predictions remain.")
    return pending


def validate_final_duplicate(plan,state):
    require(state["state"] in {"BLOCKED","INCOMPLETE","PAUSED"},
            "Final duplicate verification requires an inactive, interrupted run.")
    entry=state["cases"]["A-Duplicate"]
    require(entry["stage"]=="SUBMITTED" and not entry["replays"],
            "Final duplicate verification requires the existing upload and no previous replay intent.")
    require(all(e["stage"] in {"VERIFIED","FINDING"} for name,e in state["cases"].items()
                if name!="A-Duplicate"),"Other predictions must already have verified outcomes.")
    require(state.get("halt_reason") in {None,DEADLINE_REACHED,"A-HardTimeout received more deliveries than expected or finalized"},
            "An unrelated safety condition blocked the run.")
    return next(case for case in plan["cases"] if case["name"]=="A-Duplicate")


def launch(resume, caffeinate=False, new_window=False, finalize_duplicate=False):
    with locked() as lock:
        require(all((RUN/name).is_file() for name in ("submission_manifest.json", "checkpoint.json", "prepared.json")),
                "Run ./run.sh prepare successfully before starting or resuming.")
        plan=load_plan()
        ready=load(RUN/"prepared.json")
        state=load(RUN/"checkpoint.json")
        require(ready["run"]==plan["run"]==state["run"],"Prepared state mismatch")
        if finalize_duplicate:
            validate_final_duplicate(plan,state)
        elif new_window:
            pending_for_new_window(plan,state)
        else:
            require(state["state"] in ({"PAUSED","BLOCKED","RUNNING"} if resume else {"READY"}),
                    "Use resume for an interrupted run, or resume --new-window after an expired window.")
        (RUN/"pause").unlink(missing_ok=True)
        fd=lock.fileno()
        command=[sys.executable,str(Path(__file__).resolve()),"worker","--lock-fd",str(fd)]
        if new_window:
            command.append("--new-window")
        if finalize_duplicate:
            command.append("--finalize-duplicate")
        if caffeinate:
            require(sys.platform=="darwin" and shutil.which("caffeinate"),"caffeinate requires macOS")
            command=["/usr/bin/caffeinate","-i",*command]
        with (RUN/"runner.log").open("ab",buffering=0) as out, (RUN/"error.log").open("ab",buffering=0) as err:
            process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=out,stderr=err,
                                     start_new_session=True,pass_fds=(fd,),env={**os.environ,"PYTHONUNBUFFERED":"1"})
        print(f"Detached supervisor PID {process.pid}. Use status/logs; terminal may close.")


def next_cases(plan, entries):
    """Yield a bounded wave; no Phase 2B case before both baselines have passed."""
    if any(entry["stage"] in {"UNCERTAIN","FAILED","INCOMPLETE"} for entry in entries.values()):
        return []
    for phase in range(1,5):
        wave=[c for c in plan["cases"] if c["phase"]==phase]
        unfinished=[c for c in wave if entries[c["name"]]["stage"] not in TERMINAL]
        if not unfinished:
            continue
        selected=[]
        for architecture in "AB":
            cases=[c for c in unfinished if c["architecture"]==architecture]
            busy=sum(entries[c["name"]]["stage"]!="NEW" for c in cases)
            slots=max(0,(2 if phase==2 else 1)-busy)
            waiting=[c for c in cases if entries[c["name"]]["stage"]=="NEW"]
            selected.extend(waiting[:slots])
        return selected
    return []


def case_window(case):
    duration=WINDOW[case["mode"]]
    return duration[case["architecture"]] if isinstance(duration,dict) else duration


def mark(state, entry, stage, **fields):
    entry.update(stage=stage,**fields)
    checkpoint(state)


def confirm_object(aws, outputs, plan, case):
    info=head(aws,outputs["Intake"+case["architecture"]],case["key"])
    if info:
        require(info["Metadata"].get("comparison-run")==plan["run"] and
                info["Metadata"].get("image-sha256")==plan["image"]["sha256"] and
                info["ContentLength"]==plan["image"]["bytes"],"Existing S3 object does not match immutable plan")
    return info


def check_seed(item, plan, case):
    return (item.get("imageKey")==case["key"] and item.get("comparisonRun")==plan["run"]
            and item.get("userId")=="comparison")


def submit(aws,plan,outputs,state,case):
    """SEEDING is reconcilable. UPLOAD_INTENT is never automatically reissued."""
    entry=state["cases"][case["name"]]
    table=aws.table(outputs["Table"+case["architecture"]])
    ident=case["id"]
    if entry["stage"]=="NEW":
        mark(state,entry,"SEEDING",created_utc=now())
    item=table.get_item(Key={"predictionId":ident},ConsistentRead=True).get("Item")
    existing=confirm_object(aws,outputs,plan,case)
    if existing:
        require(item and check_seed(item,plan,case),"Existing upload has no matching prediction")
        mark(state,entry,"SUBMITTED",upload_ack_utc=now(),reconciled=True)
        return
    if entry["stage"] in {"UPLOAD_INTENT","UNCERTAIN"}:
        mark(state,entry,"UNCERTAIN",problem="No S3 object verified after upload intent; never resubmitted")
        return
    require(entry["stage"]=="SEEDING","Invalid upload stage")
    if item is None:
        table.put_item(Item={"predictionId":ident,"userId":"comparison","imageKey":case["key"],
                             "comparisonRun":plan["run"],"status":"PENDING_UPLOAD","createdAt":entry["created_utc"]},
                       ConditionExpression="attribute_not_exists(predictionId)")
    else:
        require(check_seed(item,plan,case) and item["status"]=="PENDING_UPLOAD","Unexpected prediction during seed")
    source=(RUN/"input-image").read_bytes()
    require(hashlib.sha256(source).hexdigest()==plan["image"]["sha256"],"Local input image changed")
    if (RUN/"pause").exists():
        return
    mark(state,entry,"UPLOAD_INTENT",upload_intent_utc=now())
    receipt=aws("s3").put_object(Bucket=outputs["Intake"+case["architecture"]],Key=case["key"],
           Body=source,ContentType=plan["image"]["content_type"],ExpectedBucketOwner=ACCOUNT,IfNoneMatch="*",
           Metadata={"comparison-run":plan["run"],"image-sha256":plan["image"]["sha256"]})
    mark(state,entry,"SUBMITTED",upload_ack_utc=now(),etag=receipt["ETag"])
    print(f"{case['name']} uploaded once",flush=True)


def replay_once(aws,outputs,state,entry,ident,label,item,observed):
    steps=entry["replays"]
    if any(t["kind"]=="delivery" and t.get("replay")==label for t in observed):
        if steps.get(label)!="SEEN":
            steps[label]="SEEN"
            checkpoint(state)
        return
    if steps.get(label) or (RUN/"pause").exists():
        return
    # Use the original ObjectCreated record, unchanged, inside a labelled async wrapper.
    record=json.loads(item["sourceEvent"])
    require(record["s3"]["object"]["sequencer"]==item["sequencer"] and ident in item["imageKey"],
            "Recorded duplicate source does not match the original claim")
    steps[label]="INTENT"
    checkpoint(state)
    result=aws("lambda").invoke(FunctionName=outputs["WorkerA"],InvocationType="Event",
           Payload=json.dumps({"Records":[record],"comparisonReplay":label}).encode())
    require(result["StatusCode"]==202,"Replay did not receive async acceptance")
    steps[label]="ACCEPTED"
    checkpoint(state)


def find_destination(aws, outputs, case):
    for key in list_keys(aws,outputs["FailureBucket"],"aws/lambda/async/"):
        with aws("s3").get_object(Bucket=outputs["FailureBucket"],Key=key,ExpectedBucketOwner=ACCOUNT)["Body"] as body:
            record=json.load(body)
        from urllib.parse import unquote_plus
        for event in record.get("requestPayload",{}).get("Records",[]):
            if event.get("s3",{}).get("bucket",{}).get("name")==outputs["IntakeA"] and (
                unquote_plus(event.get("s3",{}).get("object",{}).get("key",""))==case["key"]):
                return {"key":key,"observed_utc":now(),"record":record}
    return None


def queue_counts(aws, url):
    names=["ApproximateNumberOfMessages","ApproximateNumberOfMessagesNotVisible","ApproximateNumberOfMessagesDelayed"]
    attrs=aws("sqs").get_queue_attributes(QueueUrl=url,AttributeNames=names)["Attributes"]
    return {key:int(attrs.get(key,0)) for key in names}


def dlq_observation(aws, outputs):
    attrs=queue_counts(aws,outputs["DeadLetterQueue"])
    messages=[]
    if attrs["ApproximateNumberOfMessages"]:
        messages=aws("sqs").receive_message(QueueUrl=outputs["DeadLetterQueue"],MaxNumberOfMessages=10,
                   WaitTimeSeconds=0,VisibilityTimeout=0,MessageSystemAttributeNames=["All"]).get("Messages",[])
        for message in messages:
            message.pop("ReceiptHandle",None)
    return {"observed_utc":now(),"counts":attrs,"messages":messages}


def retry_read(operation, label, *args, **kwargs):
    for delay in (*READ_RETRY_DELAYS,None):
        try:
            return operation(*args,**kwargs)
        except READ_CONNECTION_ERRORS:
            if delay is None:
                raise
            print(f"{label} connection interrupted; retrying in {delay}s.",flush=True)
            time.sleep(delay)


def get_logs(aws, outputs, started):
    from datetime import datetime
    start=int(datetime.fromisoformat(started).timestamp()*1000)
    logs=aws("logs")
    events={}
    for letter in "AB":
        params={"logGroupName":"/aws/lambda/"+outputs["Worker"+letter],
                "startTime":start,"endTime":int(datetime.fromisoformat(now()).timestamp()*1000)}
        rows=[]
        while True:
            page=retry_read(logs.filter_log_events,f"CloudWatch for Option {letter}",**params)
            rows.extend(page.get("events",[]))
            token=page.get("nextToken")
            if not token:
                break
            require(token!=params.get("nextToken"),"CloudWatch pagination token did not advance")
            params["nextToken"]=token
        events[letter]=rows
    return events


def observe(aws,plan,outputs,state,events):
    from evidence import REPORT, START
    directory=EVIDENCE/plan["run"]
    logs={letter:platform(events[letter]) for letter in "AB"}
    all_count=sum(bool(REPORT.match(event["message"])) for layer in events.values() for event in layer)
    all_starts=sum(bool(START.match(event["message"])) for layer in events.values() for event in layer)
    # Allow up to one S3 infrastructure TestEvent per isolated bucket. It carries a distinct trace.
    test_events=sum(any(t["kind"]=="s3_test_event" for t in row["traces"])
                    for rows,_ in logs.values() for row in rows)
    case_budget={"baseline":1,"single":2,"timeout":3,"duplicate":3}
    submitted=[c for c in plan["cases"] if state["cases"][c["name"]].get("upload_intent_utc")
               or state["cases"][c["name"]].get("upload_ack_utc")]
    expected=min(LIMIT,sum(case_budget[c["mode"]] for c in submitted))
    if all_count-min(test_events,2)>expected or all_starts>LIMIT+2:
        state["halt_reason"]="Observed more Lambda executions than the expected budget"
    for case in submitted:
        total=sum(t["kind"]=="delivery" for t in traces(events[case["architecture"]],case["id"]))
        entry=state["cases"][case["name"]]
        limit=(entry["metrics"]["deliveries"] if entry["stage"] in {"VERIFIED","FINDING"}
               else case_budget[case["mode"]])
        if total>limit:
            state["halt_reason"]=f"{case['name']} received more deliveries than expected or finalized"
    dlq_counts=queue_counts(aws,outputs["DeadLetterQueue"])
    if sum(dlq_counts.values()):
        observation=dlq_observation(aws,outputs)
        dump(directory/"b-dlq.json",observation)
        state["halt_reason"]="Unexpected SQS DLQ traffic; see captured evidence"
    else:
        saved=directory/"b-dlq.json"
        observation=load(saved) if saved.exists() else {"messages":[]}
    for case in plan["cases"]:
        entry=state["cases"][case["name"]]
        if entry["stage"] not in {"SUBMITTED","UNCERTAIN"}:
            continue
        letter=case["architecture"]
        ident=case["id"]
        item=retry_read(aws.table(outputs["Table"+letter]).get_item,f"DynamoDB for {case['name']}",
                        Key={"predictionId":ident},ConsistentRead=True).get("Item",{})
        observed=traces(events[letter],ident)
        if entry["stage"]=="UNCERTAIN" and confirm_object(aws,outputs,plan,case):
            require(check_seed(item,plan,case),"Reconciled object does not match its DynamoDB record")
            mark(state,entry,"SUBMITTED",reconciled=True,upload_ack_utc=now())
        destination=None
        if letter=="A" and (case["mode"]=="timeout" and len(observed)>0 or item.get("status")=="FAILED"):
            destination=find_destination(aws,outputs,case)
        metrics=case_metrics(case,item,events[letter],logs[letter][0],destination,
                             post_completion_only=entry.get("post_completion_only",False))
        entry["metrics"]=metrics
        if letter=="B":
            from urllib.parse import unquote_plus
            for msg in observation["messages"]:
                body=json.loads(msg["Body"])
                if any(unquote_plus(r.get("s3",{}).get("object",{}).get("key",""))==case["key"]
                       and r.get("s3",{}).get("bucket",{}).get("name")==outputs["IntakeB"]
                       for r in body.get("Records",[])):
                    metrics["destination"]="SQS DLQ: "+msg["MessageId"]
                    dump(directory/case["name"]/"dlq.json",msg)
        maximum=case_budget[case["mode"]]
        if metrics["deliveries"]>maximum:
            state["halt_reason"]=f"{case['name']} exceeded its expected delivery count"
        case_dir=directory/case["name"]
        dump(case_dir/"prediction.json",item)
        dump(case_dir/"summary.json",metrics)
        if destination:
            dump(case_dir/"destination.json",destination)
        if (not state.get("halt_reason") and case["mode"]=="duplicate" and item.get("sourceEvent")
            and entry["stage"]=="SUBMITTED"):
            if item["status"]=="PROCESSING" and not entry.get("post_completion_only"):
                replay_once(aws,outputs,state,entry,ident,"during",item,observed)
            elif item["status"]=="COMPLETED" and (entry.get("post_completion_only") or "during" in entry["replays"]):
                terminal={k:item.get(k) for k in ("label","confidence","top3","completedAt")}
                encoded=json.dumps(terminal,default=str,sort_keys=True).encode()
                terminal_hash=hashlib.sha256(encoded).hexdigest()
                if not entry.get("duplicate_terminal_sha256"):
                    entry["duplicate_terminal_sha256"]=terminal_hash
                    dump(case_dir/"before-final-replay.json",terminal)
                    checkpoint(state)
                require(entry["duplicate_terminal_sha256"]==terminal_hash,
                        "Prediction result changed during duplicate replay")
                if not entry.get("post_completion_only"):
                    replay_once(aws,outputs,state,entry,ident,"during",item,observed)
                if entry.get("post_completion_only") or entry["replays"].get("during")=="SEEN":
                    replay_once(aws,outputs,state,entry,ident,"after",item,observed)
        if metrics["finding"] and case["mode"]=="duplicate":
            require(bool(entry.get("duplicate_terminal_sha256")),"Missing before-replay result fingerprint")
            count=aws.table(outputs["TableA"]).scan(FilterExpression="imageKey = :key",Select="COUNT",
                        ConsistentRead=True,ExpressionAttributeValues={":key":case["key"]})
            require(count["Count"]==1 and not count.get("LastEvaluatedKey"),"Expected one final prediction for duplicate key")
            dump(case_dir/"result-integrity.json",{"result_sha256":entry["duplicate_terminal_sha256"],
                                                  "matching_prediction_records":1})
        if metrics["finding"]:
            stage="VERIFIED" if metrics["finding"]=="VERIFIED" else "FINDING"
            mark(state,entry,stage,finished_utc=now())
            print(case["name"],metrics["finding"],flush=True)
        elif delta(entry.get("observation_started_utc") or entry.get("upload_intent_utc",entry["created_utc"]),now()) > case_window(case):
            mark(state,entry,"INCOMPLETE" if item.get("status")!="FAILED" else "FAILED",finished_utc=now(),
                 problem="Observation window expired without enough correlated evidence")
    dump(directory/"cloudwatch-all.json",events)
    dump(directory/"platform-unmatched.json",{a:logs[a][1] for a in "AB"})
    persist(plan,state)


def is_auth(error):
    text=str(error).lower()
    return any(phrase in text for phrase in ("expired","reauthenticate","unauthorizedssotoken","invalidclienttokenid",
                                            "not locate credentials","credential process","custom-process"))


def open_final_duplicate(aws,plan,outputs,state,duplicate):
    hard=next(case for case in plan["cases"] if case["mode"]=="timeout")
    table=aws.table(outputs["TableA"])
    hard_item=retry_read(table.get_item,"Hard-timeout DynamoDB",Key={"predictionId":hard["id"]},
                         ConsistentRead=True).get("Item",{})
    hard_entry=state["cases"][hard["name"]]
    if hard_entry["metrics"]["finding"]=="TIMEOUT_FAILURE_CAPTURED":
        logs=get_logs(aws,outputs,state["started_utc"])["A"]
        destination=retry_read(find_destination,"Hard-timeout S3 destination",aws,outputs,hard)
        metrics=case_metrics(hard,hard_item,logs,platform(logs)[0],destination)
        require(metrics["finding"]=="TIMEOUT_FAILURE_CAPTURED" and metrics["deliveries"]<=3,
                "Timeout deliveries have not fully matched their S3 failure record.")
        directory=EVIDENCE/plan["run"]/hard["name"]
        dump(directory/"summary.json",metrics)
        dump(directory/"prediction.json",hard_item)
        dump(directory/"destination.json",destination)
        hard_entry["metrics"]=metrics
    require(retry_read(confirm_object,"Duplicate S3 upload",aws,outputs,plan,duplicate),
            "Original duplicate-test upload is missing.")
    item=retry_read(table.get_item,"Duplicate DynamoDB",Key={"predictionId":duplicate["id"]},
                    ConsistentRead=True).get("Item",{})
    require(check_seed(item,plan,duplicate) and item.get("status")=="COMPLETED" and item.get("sourceEvent"),
            "The original duplicate-test prediction must be completed with its captured S3 event.")
    started=now()
    state["cases"][duplicate["name"]].update(post_completion_only=True,observation_started_utc=started)
    state.update(state="RUNNING",error=None,window_started_utc=started)
    state.pop("halt_reason",None)
    persist(plan,state)
    print("Reconciled final evidence. Post-completion duplicate replay only.",flush=True)


def worker(lock_fd, new_window=False, finalize_duplicate=False):
    require(lock_fd is not None,"Internal worker must inherit the runner lock")
    # The parent owns the lock before spawn; the inherited open description keeps it held.
    fcntl.flock(lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    (RUN/"runner.pid").write_text(str(os.getpid())+"\n")
    plan=load_plan()
    state=load(RUN/"checkpoint.json")
    opening_window=new_window
    pending=[]
    try:
        pending=pending_for_new_window(plan,state) if opening_window else []
        duplicate=validate_final_duplicate(plan,state) if finalize_duplicate else None
        if not opening_window and not duplicate:
            state.update(state="RUNNING",error=None)
            state["started_utc"]=state["started_utc"] or now()
            persist(plan,state)
        aws=AWS()
        require(retry_read(original,"Baseline preflight",aws)==plan["baseline"],"The original SQS architecture/model changed since prepare")
        image=load(RUN/"prepared.json")["image"]
        config=retry_read(verify_ready,"Isolated preflight",aws,plan,image)
        outputs=config["outputs"]
        state["auth"]="verified"
        if duplicate:
            open_final_duplicate(aws,plan,outputs,state,duplicate)
        if opening_window:
            for case in pending:
                letter=case["architecture"]
                item=retry_read(aws.table(outputs["Table"+letter]).get_item,f"DynamoDB for {case['name']}",
                                Key={"predictionId":case["id"]},ConsistentRead=True).get("Item")
                require(item is None and not retry_read(confirm_object,f"S3 for {case['name']}",aws,outputs,plan,case),
                        f"{case['name']} already exists on AWS; review evidence before continuing.")
            state.update(state="RUNNING",error=None,window_started_utc=now())
            state.pop("halt_reason",None)
            persist(plan,state)
            opening_window=False
            print(f"Opened a new observation window for {len(pending)} unsubmitted cases.",flush=True)
        for case in plan["cases"]:
            if state["cases"][case["name"]]["stage"]=="SUBMITTED":
                require(retry_read(confirm_object,f"S3 for {case['name']}",aws,outputs,plan,case),
                        "Previously accepted object is missing; preserve evidence")
        while True:
            if (RUN/"pause").exists():
                state["state"]="PAUSED"
                break
            expired=delta(state.get("window_started_utc",state["started_utc"]),now())>SESSION_LIMIT
            retry_read(aws.identity,"STS identity check")
            state["auth"]="verified"
            # Reconcile intents and seeds before considering any fresh prediction.
            for case in plan["cases"]:
                entry=state["cases"][case["name"]]
                if (entry["stage"] in ({"UPLOAD_INTENT","UNCERTAIN"} if expired else {"SEEDING","UPLOAD_INTENT","UNCERTAIN"})
                    and not (RUN/"pause").exists()):
                    submit(aws,plan,outputs,state,case)
            events=get_logs(aws,outputs,state["started_utc"])
            expired=delta(state.get("window_started_utc",state["started_utc"]),now())>SESSION_LIMIT
            if expired:
                state["halt_reason"]=DEADLINE_REACHED
            observe(aws,plan,outputs,state,events)
            entries=state["cases"]
            if expired:
                state.update(state="INCOMPLETE",error=state["halt_reason"])
                break
            if any(entry["stage"]=="UNCERTAIN" for entry in entries.values()):
                state.update(state="BLOCKED",error="Upload outcome unverified. Resume can only reconcile; do not reupload.")
                break
            if state.get("halt_reason"):
                state.update(state="BLOCKED",error=state["halt_reason"])
                break
            for case in next_cases(plan,entries):
                if (RUN/"pause").exists():
                    break
                submit(aws,plan,outputs,state,case)
            active=any(entry["stage"] not in TERMINAL|{"NEW"} for entry in entries.values())
            if not active and not next_cases(plan,entries):
                finished=all(entry["stage"] in {"VERIFIED","FINDING"} for entry in entries.values())
                state.update(state="COMPLETE" if finished else "INCOMPLETE",
                             error=None if finished else "Case failed or lacked evidence; no further cases submitted.")
                break
            persist(plan,state)
            # Watch the duplicate hold window more closely than normal retry waits.
            every=5 if entries["A-Duplicate"]["stage"]=="SUBMITTED" else 18
            for _ in range(every):
                if (RUN/"pause").exists():
                    break
                time.sleep(1)
    except Exception as error:
        if opening_window and pending:
            state.setdefault("halt_reason",DEADLINE_REACHED)
        state.update(state="INCOMPLETE" if opening_window else "PAUSED" if is_auth(error) else "BLOCKED",
                     auth="expired_or_unavailable" if is_auth(error) else state.get("auth","unknown"),
                     error=str(error))
        traceback.print_exc()
    finally:
        persist(plan,state)
        (RUN/"runner.pid").unlink(missing_ok=True)
        from report import generate
        generate(plan,state)
        print(state["state"],state.get("error"),flush=True)


def ensure_deleted(aws, stack_id, run_id):
    try:
        stack,_=aws.stack(stack_id,run_id,ready=False)
    except ClientError as error:
        fault=error.response["Error"]
        if fault["Code"]=="ValidationError" and "does not exist" in fault["Message"]:
            return
        raise
    if stack["StackStatus"] not in {"DELETE_IN_PROGRESS","DELETE_COMPLETE"}:
        cli("cloudformation","delete-stack","--stack-name",stack_id)
    if stack["StackStatus"]!="DELETE_COMPLETE":
        cli("cloudformation","wait","stack-delete-complete","--stack-name",stack_id)


def cleanup():
    with locked():
        plan=load_plan()
        state=load(RUN/"checkpoint.json")
        require(state["state"] in {"COMPLETE","CLEANUP_IN_PROGRESS"}, "Pending or inconclusive execution; preserve resources and investigate")
        aws=AWS()
        require(original(aws)==plan["baseline"],"Original SQS lab drifted before cleanup")
        require(all(entry["stage"] in {"VERIFIED","FINDING"} and entry.get("metrics",{}).get("finding")
                    for entry in state["cases"].values()),"Evidence incomplete; will not delete")
        directory=EVIDENCE/plan["run"]
        require((directory/"cloudwatch-all.json").exists(),"CloudWatch evidence missing")
        snapshots=load(RESULTS/"configuration_snapshots.json")
        image=load(RUN/"prepared.json")["image"]
        resources=snapshots["outputs"]
        if not state.get("deletion_started"):
            if not state.get("cleanup_disabled"):
                configure_stack(plan,image,False)
                clean=verify_ready(aws,plan,image,enabled=False)
                dump(directory/"disabled-config.json",clean)
                state["cleanup_disabled"]=True
                persist(plan,state)
            fresh=verify_ready(aws,plan,image,enabled=False)
            require(fresh["outputs"]==resources,"Cleanup ownership drift")
            require(not sum(queue_counts(aws,resources["Queue"]).values()),"SQS work remains")
            require(not sum(queue_counts(aws,resources["DeadLetterQueue"]).values()),"DLQ has messages; preserve")
            extra=get_logs(aws,resources,state["started_utc"])
            dump(directory/"cloudwatch-before-delete.json",extra)
            for case in plan["cases"]:
                letter=case["architecture"]
                ident=case["id"]
                item=aws.table(resources["Table"+letter]).get_item(Key={"predictionId":ident},
                                                                  ConsistentRead=True).get("Item",{})
                old=state["cases"][case["name"]]["metrics"]
                count=sum(t["kind"]=="delivery" for t in traces(extra[letter],ident))
                require(check_seed(item,plan,case) and item.get("status")==old["latest_status"]
                        and item.get("completedAt")==old.get("completed_utc") and count==old["deliveries"],
                        f"{case['name']} changed after final evidence; preserve resources")
            allowed={resources["Intake"+a]:{c["key"] for c in plan["cases"] if c["architecture"]==a} for a in "AB"}
            captured={entry.get("metrics",{}).get("destination") for entry in state["cases"].values()}
            allowed[resources["FailureBucket"]]=captured-{None}
            listing={bucket:set(list_keys(aws,bucket)) for bucket in allowed}
            require(all(keys<=allowed[b] for b,keys in listing.items()),"An isolated bucket contains unknown objects; preserve")
            dump(directory/"cleanup-object-inventory.json",{k:sorted(v) for k,v in listing.items()})
            for bucket,keys in listing.items():
                for key in keys:
                    aws("s3").delete_object(Bucket=bucket,Key=key,ExpectedBucketOwner=ACCOUNT)
            state.update(state="CLEANUP_IN_PROGRESS",deletion_started=True)
            persist(plan,state)
        ensure_deleted(aws,snapshots["stack_id"],plan["run"])
        if not state.get("image_delete_id"):
            stack,_=aws.stack(plan["stack"]+"-image",plan["run"])
            state["image_delete_id"]=stack["StackId"]
            persist(plan,state)
        ensure_deleted(aws,state["image_delete_id"],plan["run"])
        dump(directory/"baseline-after-cleanup.json",original(aws))
        require(load(directory/"baseline-after-cleanup.json")==plan["baseline"],"Baseline drift after cleanup")
        state.update(state="CLEANED",error=None)
        persist(plan,state)
        from report import generate
        generate(plan,state)
        print("Isolated stacks deleted; original SQS resources verified.")


def status():
    file=RUN/"progress.json"
    print(file.read_text() if file.exists() else "No run prepared yet.")
    try:
        with locked():
            print("Detached runner is idle.")
    except BlockingIOError:
        print("Detached runner lock is held.")


def main():
    from report import BUDGET, generate
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    for name in ("preflight","status","pause","report","cleanup","dry-run"):
        commands.add_parser(name)
    commands.add_parser("logs").add_argument("--tail",type=int,default=40)
    commands.add_parser("prepare").add_argument("--image",type=Path)
    start=commands.add_parser("start")
    start.add_argument("--caffeinate",action="store_true")
    resume=commands.add_parser("resume")
    resume.add_argument("--caffeinate",action="store_true")
    continuation=resume.add_mutually_exclusive_group()
    continuation.add_argument("--new-window",action="store_true",help="Continue untouched cases after an expired window")
    continuation.add_argument("--finalize-duplicate",action="store_true",help="Verify one replay of the existing completed duplicate-test object")
    worker_parser=commands.add_parser("worker")
    worker_parser.add_argument("--lock-fd",type=int,required=True)
    worker_parser.add_argument("--new-window",action="store_true")
    worker_parser.add_argument("--finalize-duplicate",action="store_true")
    args=parser.parse_args()
    action=args.command
    if action=="preflight":
        print(BUDGET)
        print(json.dumps(original(AWS()),default=str,indent=2))
    elif action=="prepare":
        prepare(args)
    elif action in {"start","resume"}:
        launch(action=="resume",args.caffeinate,getattr(args,"new_window",False),
               getattr(args,"finalize_duplicate",False))
    elif action=="worker":
        worker(args.lock_fd,args.new_window,args.finalize_duplicate)
    elif action=="status":
        status()
    elif action=="pause":
        require((RUN/"checkpoint.json").exists(),"No prepared run")
        (RUN/"pause").touch()
        print("Pause requested. Any upload already underway can finish; AWS retries keep running.")
    elif action=="logs":
        for name in ("runner.log","error.log"):
            path=RUN/name
            print(f"[{name}]")
            if path.exists():
                print("\n".join(path.read_text(errors="replace").splitlines()[-args.tail:]))
    elif action=="cleanup":
        cleanup()
    elif action=="report":
        with locked():
            plan=load_plan() if (RUN/"submission_manifest.json").exists() else None
            snapshot=load(RUN/"checkpoint.json") if plan else None
            generate(plan,snapshot)
    elif action=="dry-run":
        from tests_local import dry_run
        dry_run()


if __name__=="__main__":
    try:
        main()
    except (BlockingIOError, RuntimeError) as error:
        print(f"Stopped: {error}",file=sys.stderr)
        raise SystemExit(1)
