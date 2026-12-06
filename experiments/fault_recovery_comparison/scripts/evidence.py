"""Correlate worker events and platform REPORT lines without assuming unique retry IDs."""

import json
import re
from datetime import datetime, timezone

from cloud import PREFIX, delta

REPORT = re.compile(r"^REPORT RequestId: (\S+).*?Duration: ([\d.]+) ms\s+Billed Duration: (\d+) ms")
START = re.compile(r"^START RequestId: (\S+)")
METRICS = {"init_ms":r"Init Duration: ([\d.]+) ms", "max_memory_mb":r"Max Memory Used: (\d+) MB"}


def platform(events):
    """Start/REPORT correlation uses stream and sequence as well as Lambda RequestId."""
    streams = {}
    current = {}
    attempts = []
    unknown = []
    for event in sorted(events, key=lambda row: (row["timestamp"], row.get("ingestionTime", 0))):
        msg, stream = event["message"], event["logStreamName"]
        utc = datetime.fromtimestamp(event["timestamp"]/1000, timezone.utc).isoformat()
        if msg.startswith("INIT_REPORT") or msg.startswith("INIT_START"):
            streams[stream] = None
        if match := START.match(msg):
            current[stream] = {"request":match[1], "stream":stream, "start_utc":utc, "traces":[]}
        if "CMP {" in msg:
            trace = json.loads(msg.split("CMP ",1)[1])
            invocation = current.get(stream)
            if invocation and invocation["request"]==trace["request"]:
                invocation["traces"].append(trace)
        if ("Task timed out after" in msg or "Runtime.ExitError" in msg) and stream in current:
            current[stream]["runtime_error"] = msg.strip()
        if match := REPORT.match(msg):
            row = current.pop(stream, None)
            if not row or row["request"] != match[1]:
                unknown.append({"stream":stream,"request":match[1],"utc":utc,"message":msg})
                streams[stream] = None
                continue
            row.update(end_utc=utc,duration_ms=float(match[2]),billed_ms=int(match[3]),
                       timeout="Status: timeout" in msg or "Task timed out after" in row.get("runtime_error",""),
                       platform_error="Status: error" in msg or bool(row.get("runtime_error")))
            for key, pattern in METRICS.items():
                field = re.search(pattern,msg)
                row[key] = float(field[1]) if field else None
            row["temperature"] = "cold" if row["init_ms"] is not None else "warm" if streams.get(stream) else "unknown"
            streams[stream] = bool(row["traces"]) and not row["timeout"] and not row["platform_error"]
            attempts.append(row)
    return attempts, unknown


def traces(events, ident):
    return sorted((json.loads(event["message"].split("CMP ",1)[1]) for event in events
                   if "CMP {" in event["message"] and ident in event["message"]),
                  key=lambda item: item["utc"])


def case_metrics(case, item, events, invocations, destination=None, post_completion_only=False):
    ident = case["id"]
    seen = traces(events,ident)
    matching = [row for row in invocations if any(t.get("id")==ident for t in row["traces"])]
    kinds = {kind:[t for t in seen if t["kind"]==kind] for kind in
             ("attempt","fault","timeout_injected","delivery","lease_ack","duplicate_skip","failure_written")}
    attempted, failures, deliveries = kinds["attempt"], kinds["fault"], kinds["delivery"]
    retry = attempted[1]["utc"] if len(attempted)>1 else None
    first_failure = (failures or kinds["timeout_injected"] or [{}])[0].get("utc")
    completion = item.get("completedAt")
    first_event = deliveries[0]["event_utc"] if deliveries else None
    destination_context = destination["record"].get("requestContext",{}) if destination else {}
    destination_id = destination_context.get("requestId")
    destination_count = destination_context.get("approximateInvokeCount")
    report_rows = [row for row in matching if any(t["kind"]=="delivery" for t in row["traces"])]
    status = item.get("status")
    active_requests = {t["request"] for t in attempted}
    same_delivery = len({(t.get("sequencer"), t.get("message") if case["architecture"]=="B" else t["request"])
                         for t in attempted}) == 1
    expected = 2 if case["mode"]=="single" else 1
    # A complete normal case needs both persistent state and all corresponding platform reports.
    normal_ok = (status=="COMPLETED" and len(attempted)==expected and len(deliveries)==expected
                 and len(report_rows)==expected and len(failures)==expected-1 and same_delivery
                 and [t["attempt"] for t in attempted]==list(range(1,expected+1))
                 and not any(row["timeout"] for row in report_rows)
                 and (expected==1 or
                      (len(kinds["failure_written"])==1 and kinds["failure_written"][0]["status"]=="RETRYING")))
    did_timeout = bool(kinds["timeout_injected"] and any(
        row["timeout"] and any(t["kind"]=="timeout_injected" for t in row["traces"]) for row in report_rows))
    acknowledged = [t for t in kinds["lease_ack"] if t["request"] in active_requests]
    retry_delivery = deliveries[1]["utc"] if len(deliveries)>1 else None
    lease_expired = (item.get("leaseUntil") is not None and
                     datetime.now(timezone.utc).timestamp() >= int(item["leaseUntil"]) + 25)
    verified_ack = any(not row["timeout"] and not row["platform_error"] and any(
        t["kind"]=="lease_ack" and t["request"] in active_requests for t in row["traces"]) for row in report_rows)
    replayed = {t["replay"]:t for t in kinds["duplicate_skip"] if t.get("replay")}
    stable_duplicate = (status=="COMPLETED" and len(attempted)==1 and len(deliveries)==3 and len(report_rows)==3
                        and len({t["sequencer"] for t in deliveries})==1
                        and {"during","after"} <= replayed.keys() and replayed["after"]["status"]=="COMPLETED")
    stable_post_replay = (post_completion_only and status=="COMPLETED" and len(attempted)==1
                          and len(deliveries)==len(report_rows)==2
                          and len({t["sequencer"] for t in deliveries})==1
                          and set(replayed)=={"after"} and replayed["after"]["status"]=="COMPLETED")
    finding = None
    if case["mode"]=="timeout" and did_timeout:
        if verified_ack and lease_expired and status=="PROCESSING":
            finding = "LEASE_BLOCKED_RETRY_ACKNOWLEDGED"
        elif (destination_id in active_requests and destination_context.get("condition")=="RetriesExhausted"
              and destination_count==len(deliveries)==len(report_rows)
              and all(t["request"]==destination_id for t in deliveries)
              and len({t["sequencer"] for t in deliveries})==1):
            finding = "TIMEOUT_FAILURE_CAPTURED"
        elif status=="COMPLETED" and len(report_rows)>=2 and retry:
            finding = "TIMEOUT_RECOVERED"
    if case["mode"]=="duplicate" and stable_duplicate:
        finding = "DUPLICATE_CONCURRENT_AND_AFTER" if replayed["during"]["status"]=="PROCESSING" else "DUPLICATE_NO_OVERLAP"
    if case["mode"]=="duplicate" and stable_post_replay:
        finding = "DUPLICATE_POST_COMPLETION_ONLY"
    if case["mode"] in ("baseline","single") and normal_ok:
        finding = "VERIFIED"
    if case["mode"]=="timeout" and not retry:
        retry = retry_delivery
    if case["mode"]=="timeout" and did_timeout:
        # The timeout fault starts at the logged injection; preserve platform end separately.
        hard_end = next(row["end_utc"] for row in report_rows if row["timeout"])
        injection_utc = first_failure
        first_failure = hard_end
    else:
        hard_end = None
        injection_utc = first_failure
    return {
        "architecture":case["architecture"],"case":case["name"],"prediction_id":ident,"object_key":case["key"],
        "event_sequencer":deliveries[0]["sequencer"] if deliveries else None,
        "sqs_message_id":deliveries[0]["message"] if deliveries else None,"event_utc":first_event,
        "latest_status":status,"finding":finding,"attempts":len(attempted),
        "deliveries":len(deliveries),"fault_count":len(failures)+len(kinds["timeout_injected"]),
        "report_rows":len(report_rows),"request_ids":sorted({d["request"] for d in deliveries}),
        "retry_utc":retry,"first_failure_utc":first_failure,"injection_utc":injection_utc,"completed_utc":completion,
        "terminal_utc":item.get("updatedAt") if status=="FAILED" else None,"timeout_end_utc":hard_end,
        "retry_wait_s":delta(first_failure,retry) if first_failure and retry else None,
        "recovery_s":delta(first_failure,completion) if first_failure and completion else None,
        "reprocess_s":delta(attempted[-1]["utc"],completion) if completion and attempted and len(attempted)>=expected else None,
        "e2e_s":delta(first_event,completion) if first_event and completion else None,
        "lease_ack_count":len(acknowledged),"timeout_observed":did_timeout,
        "duplicate_skips":len(kinds["duplicate_skip"]),"duplicate_overlap":replayed.get("during",{}).get("status")=="PROCESSING",
        "destination":destination.get("key") if destination else None,
        "destination_utc":destination.get("record",{}).get("timestamp") if destination else None,
        "lease_until_epoch":item.get("leaseUntil"),
        "billed_ms":sum(row["billed_ms"] for row in report_rows) if report_rows else None,
        "gb_s":sum(row["billed_ms"] for row in report_rows)*3008/1024000 if report_rows else None,
        "temperatures":[row["temperature"] for row in report_rows],"invocations":report_rows,
    }
