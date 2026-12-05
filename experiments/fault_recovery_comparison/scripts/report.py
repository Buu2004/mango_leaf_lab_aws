"""Render English presentation artifacts from checkpoints; never reads AWS."""
import csv
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

from cloud import ROOT, dump

BUDGET = """Planned resource and usage budget (estimates; no current bill or credit quote)
1 private ECR repository/image, 2 Lambda workers and log groups, 2 DynamoDB on-demand tables,
3 private S3 buckets, 1 Standard SQS queue plus 1 DLQ, 2 Lambda roles.
Existing personal-lab weights and Linux/x86_64 image are read only.
14 unique predictions / 14 object uploads plus 2 labelled async replay calls.
Up to 28 measured worker executions, plus at most 2 infrastructure S3 TestEvent executions.
Conservative worker envelope: 30 x 120 s x 3008/1024 GiB = 10,575 GB-s,
excluding unassigned platform initialization billing; recorded REPORTs supersede this envelope.
At most 4 outstanding single-fault predictions; 2 per architecture. 85-minute observation cap.
One image artifact in ECR; S3 at most 112 MiB of input if the 8 MiB image limit is reached.
Approximate control-plane envelope for an uninterrupted run: under 2,000 logging/STS/
queue poll requests and under 1,500 DynamoDB reads; includes polling, not an invoice.
SQS event-source polling, additional retries outside the expected scope, logs and image storage
can accrue usage independently. Tear down only after evidence and safely drained test execution.
No EC2, NAT, VPC, provisioned concurrency, FIS, training, or frontend changes."""
RAW = ("architecture","case","prediction_id","object_key","stage","latest_status","finding","event_sequencer",
       "sqs_message_id","event_utc","request_ids","fault_count","attempts","deliveries","report_rows","first_failure_utc","injection_utc","retry_utc",
       "completed_utc","terminal_utc","timeout_end_utc","retry_wait_s","recovery_s","reprocess_s","e2e_s",
       "lease_ack_count","timeout_observed","duplicate_skips","duplicate_overlap","destination","destination_utc","lease_until_epoch","billed_ms","gb_s","temperatures")
INVOCATION = ("architecture","case","prediction_id","execution_number","request","stream","start_utc","end_utc",
              "duration_ms","billed_ms","init_ms","max_memory_mb","temperature","timeout","platform_error","gb_s")


def csv_out(path, fields, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",newline="") as file:
        writer=csv.DictWriter(file,fieldnames=fields,extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k:json.dumps(v) if isinstance(v,(list,dict)) else v for k,v in row.items()})


def summarize(rows):
    aggregates=[]
    for letter in "AB":
        samples=[r for r in rows if r["case"].startswith(letter+"1-R")]
        submitted=[r for r in samples if r["stage"] not in {"NEW","SEEDING"}]
        recovered=[r for r in samples if r.get("finding")=="VERIFIED" and r.get("recovery_s") is not None]
        values=[r["recovery_s"] for r in recovered]
        usage=[r for r in samples if r.get("billed_ms") is not None]
        injected=[r for r in samples if r.get("fault_count",0)>0]
        complete=sum(r.get("latest_status")=="COMPLETED" for r in submitted)
        within=sum(x<=120 for x in values)
        aggregates.append(dict(
            architecture=letter,planned=5,submitted=len(submitted),injected=len(injected),verified_recovered=len(recovered),
            completed=complete,completion_rate_pct=100*complete/len(submitted) if submitted else None,
            recovery_rate_pct=100*len(recovered)/len(injected) if injected else None,
            mean_s=statistics.mean(values) if values else None, median_s=statistics.median(values) if values else None,
            minimum_s=min(values) if values else None, maximum_s=max(values) if values else None,
            sample_stdev_s=statistics.stdev(values) if len(values)>1 else None,
            automatic_retries_observed=sum(max(r.get("attempts",0)-1,0) for r in samples),
            observed_billed_ms=sum(r["billed_ms"] for r in usage) if usage else None,
            observed_gb_s=sum(r["gb_s"] for r in usage) if usage else None,
            usage_samples=len(usage),within_120_count=within,within_120_pct=100*within/len(injected) if injected else None,
            observed_within_polling_count=sum(r.get("e2e_s") is not None and r["e2e_s"]<=180 for r in recovered)))
    return aggregates


def fmt(value):
    return "Unavailable" if value is None else f"{value:,.3f}" if isinstance(value,float) else str(value)


def percent(value):
    return fmt(value) + "%" if value is not None else "Unavailable"


def generate(plan,state,out=ROOT,plots=True):
    rows=[]
    invocations=[]
    if plan and state:
        for case in plan["cases"]:
            entry=state["cases"][case["name"]]
            item=dict(entry.get("metrics",{}))
            item.update(architecture=case["architecture"],case=case["name"],prediction_id=case["id"],
                        object_key=case["key"],stage=entry["stage"])
            rows.append(item)
            invocations.extend({**inv,"architecture":case["architecture"],"case":case["name"],
                                "prediction_id":case["id"],"execution_number":i,
                                "gb_s":inv["billed_ms"]*3008/1024000}
                               for i,inv in enumerate(item.get("invocations",[]),1))
    results=out/"results"
    figures=out/"figures"
    figures.mkdir(parents=True,exist_ok=True)
    aggregates=summarize(rows)
    a,b=aggregates
    csv_out(results/"raw_results.csv",RAW,rows)
    csv_out(results/"invocations.csv",INVOCATION,invocations)
    csv_out(results/"aggregated_results.csv",list(a),aggregates)
    usable=a["median_s"] is not None and b["median_s"] is not None and a["median_s"]>0 and b["median_s"]>0
    contrast=({"absolute_median_difference_s":b["median_s"]-a["median_s"],"median_speedup_b_over_a":b["median_s"]/a["median_s"],
               "median_reduction_pct":100*(1-a["median_s"]/b["median_s"])} if usable else {})
    comparison=[
        ("Architecture","S3 → Lambda async → DynamoDB","S3 → SQS → Lambda → DynamoDB","isolated resources"),
        ("Single-fault median (s)",a["median_s"],b["median_s"],"Only verified recoveries"),
        ("Single-fault target <=120 s (%)",a["within_120_pct"],b["within_120_pct"],"Denominator: observed injected predictions"),
        ("Observed E2E <=180 s",a["observed_within_polling_count"],b["observed_within_polling_count"],"S3 event → DynamoDB; not UI poll timing"),
        ("Observed worker compute (GB-s)",a["observed_gb_s"],b["observed_gb_s"],"Single-fault cases with matched reports"),
        ("Retry controls","2 function-error retries, age 3600 s","720 s visibility, 5 receives","Queue visibility and native delays have different semantics"),
        ("Failure handling","S3 async on-failure destination","SQS DLQ","Conditional skip may acknowledge an async retry; see timeout finding"),
        ("Operational trade-off","Fewer queue settings","Queue depth, replay and redrive controls","Application-level recovery only"),
    ]
    comparison.extend((name,value,"","Phase 2 single-fault median comparison") for name,value in contrast.items())
    csv_out(results/"architecture_comparison.csv",("metric","option_a","option_b","basis"),
            [dict(metric=m,option_a=x,option_b=y,basis=z) for m,x,y,z in comparison])
    config=results/"configuration_snapshots.json"
    if not config.exists():
        dump(config,{"status":"expected_only","region":"ap-southeast-2","worker_memory_mib":3008,
                     "worker_timeout_s":120,"lease_s":600,"A":{"retries":2,"event_age_s":3600},
                     "B":{"visibility_s":720,"max_receives":5,"batch_size":1,"maximum_concurrency":2}})
    timeout=next((r for r in rows if r["case"]=="A-HardTimeout"),{})
    duplicate=next((r for r in rows if r["case"]=="A-Duplicate"),{})
    current=state["state"] if state else "NOT RUN"
    timeout_finding=timeout.get("finding") or "No verified Phase 2 finding"
    duplicate_finding=duplicate.get("finding") or "No verified Phase 2 finding"
    if current in {"COMPLETE","CLEANED"} and a["verified_recovered"]==5 and a["within_120_count"]==5:
        recommendation="CONDITIONAL GO for short recoverable exceptions. Validate hard-timeout handling, concurrent delivery and production load before replacing SQS."
    elif current in {"COMPLETE","CLEANED"}:
        recommendation="NO-GO for replacing SQS under the proposed 120-second recovery requirement based on this run."
    else:
        recommendation="No deployment recommendation from Phase 2 yet. Historical smoke results are separate."
    table="\n".join(f"| {r['architecture']} | {r['submitted']}/5 | {r['completed']} ({percent(r['completion_rate_pct'])}) | {r['verified_recovered']} ({percent(r['recovery_rate_pct'])}) | "
                    f"{fmt(r['mean_s'])} | {fmt(r['median_s'])} | {fmt(r['minimum_s'])} / {fmt(r['maximum_s'])} | "
                    f"{fmt(r['sample_stdev_s'])} | {fmt(r['within_120_pct'])} | {fmt(r['observed_gb_s'])} |"
                    for r in aggregates)
    case_table="\n".join(f"| {r['case']} | {r['stage']} | {r.get('latest_status') or '–'} | "
                         f"{fmt(r.get('recovery_s'))} | {r.get('finding') or '–'} |" for r in rows)
    failure_reason=state.get("error") if state else None
    (out/"REPORT.md").write_text(f"""# Phase 2 — Comparative Fault Recovery Validation

Run status **{current}**.{(' ' + failure_reason) if failure_reason else ''}

## 1. Objective

Compare automatic recovery after one controlled worker exception without a manual retry or user re-upload. The primary target is completion within 120 seconds after the first injected fault. Run the true-timeout and controlled duplicate cases separately.

## 2. Architectures

```mermaid
flowchart LR
  SA[Private S3 intake A] --> LA[Lambda async worker]
  LA --> DA[DynamoDB A]
  LA --> FA[S3 on-failure destination]
  SB[Private S3 intake B] --> Q[SQS Standard]
  Q -->|Batch 1, concurrency at most 2| LB[Lambda worker]
  LB --> DB[DynamoDB B]
  Q --> DLQ[SQS dead-letter queue]
```

## 3. Controlled configuration

Same reference image digest, TensorFlow/Keras EfficientNetB0, H5 object fingerprint and image bytes. Both workers use x86_64, Sydney, 3,008 MiB and a 120-second timeout. Option A has two function-error retries and a 3,600-second maximum event age. Option B has 720-second visibility, five receives, batch size one and mapping concurrency two. Both retain the 600-second processing lease and token-guarded writes. Work proceeds in bounded waves with at most two active single-fault predictions per architecture and gates on both baselines. No inference traffic from the shared team environment is involved.

The previous smoke measurements were A 58.407968 s vs B 724.888733 s for one fault, and A 195.644472 s vs B 1,449.363366 s for two faults. These values are context and remain outside Phase 2 statistics.

## 4. Repeated single-fault results

| Option | Submitted | Completed / rate | Verified recovered / rate | Mean s | Median s | Min / max s | Sample SD s | ≤120 s % | Observed GB-s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{table}

Recovery time is DynamoDB completion minus the first fault timestamp. Retry waiting and reprocessing time are recorded separately. Rates use submitted predictions for completion and observed intentionally failed predictions for recovery and the target. Raw rows retain unsubmitted, failed and incomplete cases. Sample standard deviation requires at least two verified measurements.

{('| Case | Stage | DynamoDB | Recovery s | Finding |' + chr(10) + '|---|---|---|---:|---|' + chr(10) + case_table) if rows else 'No Phase 2 predictions have been submitted.'}

## 5. Hard-timeout finding

**{timeout_finding}**. Platform timeout observed: {timeout.get('timeout_observed','unavailable')}. Same-request retries acknowledged while the lease was active: {timeout.get('lease_ack_count','unavailable')}. Final DynamoDB status: {timeout.get('latest_status') or 'unavailable'}. Failure destination evidence: {timeout.get('destination') or 'unavailable'}.

An abruptly terminated worker cannot execute its lease-release code. The same async request can be acknowledged when a retry sees a still-active lease. In that case the platform may have no further function-error retry to schedule and no exhausted-retry destination record. The runner observes through lease expiry before classifying this outcome. A future separate experiment can test a shorter, bounded lease or deliberately returning an error for a lease collision, with persistence and redrive policy reviewed together.

## 6. Controlled duplicate finding

**{duplicate_finding}**. Recognized duplicate skips: {duplicate.get('duplicate_skips','unavailable')}. Replay observed during a live claim: {duplicate.get('duplicate_overlap','unavailable')}. Replays use the same recorded S3 event in a labelled synthetic envelope. A delayed replay that arrives after completion cannot establish concurrent protection on AWS, even when it shows post-completion idempotency. The collector checks one successful claim and the terminal record rather than treating identical output labels as proof.

## 7. Latency and worker usage

Median absolute difference in seconds **{fmt(contrast.get('absolute_median_difference_s'))}**, speedup B/A **{fmt(contrast.get('median_speedup_b_over_a'))}**, reduction **{percent(contrast.get('median_reduction_pct'))}** when both medians exist. The 180-second comparison uses event-to-DynamoDB E2E and excludes initial browser work and the next polling tick. No frontend configuration changes are part of this test.

Each completed CloudWatch REPORT contributes billed duration × 3,008 / 1,024 to observed GB-seconds after converting to seconds. Matched usage is distinct from this planning budget and from AWS account charges or credits. No account bill has been attributed.

## 8. Limitations

Five samples per architecture are a small comparison and do not support a production reliability claim or tail percentile estimates. Lambda temperature is classified as cold when an Init Duration is reported, warm when a preceding successful handler on the same execution stream is observed with no intervening reset evidence, and unknown otherwise. The classification is observational. Timing reflects this AWS region, queue settings, selected image and periods of local observation. Reported concurrency does not exercise or measure physical Availability Zone failover.

## 9. Architectural trade-offs

Native async retry removes the external queue from the path and exposes an async failure destination. SQS adds visibility, DLQ/redrive and explicit queue state that can be monitored. Mapping concurrency and delivery bounds differ by design. A valid timed-out invocation followed by a lease-blocked acknowledgement indicates a correctness limitation independent of single-fault latency gains.

## 10. Recommendation

{recommendation}

## Evidence

See results/raw_results.csv, results/invocations.csv, results/aggregated_results.csv, results/architecture_comparison.csv, results/configuration_snapshots.json and figures/. Raw evidence stays under evidence/ for each run; sensitive IDs and S3 event details should be redacted before sharing. No measured value is imputed for a missing or incomplete observation.
""")
    if plots:
        plot_python=os.environ.get("CMP_PLOT_PYTHON") or "python3"
        payload={"rows":rows,"aggregates":aggregates}
        try:
            env={**os.environ,"MPLCONFIGDIR":os.environ.get("MPLCONFIGDIR", "/tmp/mango-phase2-matplotlib")}
            with tempfile.TemporaryDirectory(prefix="mango-plot-") as directory:
                plot_data=Path(directory)/"plot.json"
                dump(plot_data,payload)
                subprocess.run([plot_python,str(ROOT/"scripts/plots.py"),str(plot_data),str(figures)],
                               check=True,env=env)
        except (OSError,subprocess.CalledProcessError) as error:
            print(f"Text and CSV saved. Plot generation blocked: {error}",file=sys.stderr)
