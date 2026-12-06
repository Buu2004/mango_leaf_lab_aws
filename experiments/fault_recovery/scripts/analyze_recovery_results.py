"""Recompute sanitized CSVs and figures from collected local evidence; no AWS calls."""
import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import re
import statistics

ROOT = Path(__file__).resolve().parents[3]


def read(path):
    return json.loads(path.read_text())


def write_csv(path, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def seconds(end, start):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def attempts(events, prediction):
    rows = []
    for event in events:
        match = re.search(r"ATTEMPT utc=(\S+) prediction=" + re.escape(prediction) + r" receive_count=(\d+)", event["message"])
        if match:
            rows.append(dict(receive_count=int(match[2]), attempt_utc=match[1], injected_failure_utc=""))
    for row in rows:
        found = [re.search(r"FAULT_TEST utc=(\S+) prediction=" + re.escape(prediction)
                           + r" receive_count=" + str(row["receive_count"]) + r"\b", e["message"]) for e in events]
        row["injected_failure_utc"] = next((m[1] for m in found if m), "")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    run = args.run or Path(read(ROOT / "lab-private/ten-fault-recovery/latest.json")["state"]).parent
    state = read(run / "state.json")
    record = read(run / "prediction.json")
    rows = attempts(read(run / "worker-logs.json")["events"], state["prediction"])
    assert [r["receive_count"] for r in rows] == list(range(1, 12)), "Expected 11 ordered attempts"
    assert [r["receive_count"] for r in rows if r["injected_failure_utc"]] == list(range(1, 11)), "Expected 10 faults"
    assert record["status"]["S"] == "COMPLETED"
    first = rows[0]["injected_failure_utc"]
    completed = record["completedAt"]["S"]
    intervals = [seconds(rows[i]["attempt_utc"], rows[i-1]["attempt_utc"]) for i in range(1,len(rows))]
    for index,row in enumerate(rows):
        row.update(elapsed_from_first_attempt_seconds=seconds(row["attempt_utc"],rows[0]["attempt_utc"]),
                   previous_attempt_gap_seconds=intervals[index-1] if index else "",
                   outcome="INJECTED_FAILURE" if index < 10 else "COMPLETED")
    summary = dict(recovery_seconds=seconds(completed,first),
                   created_to_completed_seconds=seconds(completed,record["createdAt"]["S"]),
                   attempt11_to_completed_seconds=seconds(completed,rows[-1]["attempt_utc"]),
                   retry_gap_mean_seconds=statistics.mean(intervals), retry_gap_min_seconds=min(intervals),
                   retry_gap_max_seconds=max(intervals), retry_gap_sample_sd_seconds=statistics.stdev(intervals))
    old = read(run / "summary.json")
    assert abs(summary["recovery_seconds"]-old["recovery_seconds"]) < 1e-6
    results = ROOT / "experiments/fault_recovery/results"
    figures = ROOT / "experiments/fault_recovery/figures"
    results.mkdir(exist_ok=True);figures.mkdir(exist_ok=True)
    write_csv(results / "ten_fault_attempts.csv", rows)
    runs = [dict(run_id=run.name, scenario="TEN_FAULT_EXTENDED", prediction_id=state["prediction"],
                 injected_failures=10, observed_claimed_attempts=11, max_receive_count=11,
                 first_failure_utc=first, completed_utc=completed, recovery_seconds=summary["recovery_seconds"],
                 final_status="COMPLETED", evidence_scope="saved_logs_and_record")]
    f1 = ROOT / "lab-private/F1-a0e65fc0"
    item = read(f1 / "final-record.json")["Item"]
    f1rows = attempts(read(f1 / "worker-logs.json")["events"],item["predictionId"]["S"])
    runs.append(dict(run_id="F1-a0e65fc0", scenario="F1",prediction_id=item["predictionId"]["S"],
                     injected_failures=1, observed_claimed_attempts=len(f1rows),
                     max_receive_count=max(r["receive_count"] for r in f1rows),
                     first_failure_utc=f1rows[0]["injected_failure_utc"],completed_utc=item["completedAt"]["S"],
                     recovery_seconds=seconds(item["completedAt"]["S"],f1rows[0]["injected_failure_utc"]),
                     final_status=item["status"]["S"], evidence_scope="saved_logs_and_record"))
    write_csv(results / "extended_recovery_runs.csv",runs)
    (results / "computed_metrics.json").write_text(json.dumps(summary,indent=2)+"\n")
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/mango-report-matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(10,3.8))
    x=[r["elapsed_from_first_attempt_seconds"]/60 for r in rows]
    ax.plot(x,list(range(1,12)),color="#8794a3",linewidth=1)
    ax.scatter(x[:10],list(range(1,11)),color="#c44e52",s=45,label="Injected failure")
    ax.scatter(x[-1],11,color="#287d57",s=70,label="Successful inference")
    ax.set(xlabel="Minutes since first claimed attempt",ylabel="SQS receive count",yticks=range(1,12),
           title="One request: 10 injected failures, completion on receive 11")
    ax.grid(alpha=.2);ax.legend(loc="upper left");fig.tight_layout()
    fig.savefig(figures / "extended_recovery_timeline.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(8,3.8))
    ax.bar(range(2,12),intervals,color="#3e6e9e")
    ax.axhline(720,color="#c44e52",linestyle="--",label="Configured visibility: 720 s")
    ax.set(xlabel="Next SQS receive count",ylabel="Gap between ATTEMPT logs (s)",xticks=range(2,12),
           ylim=(710,730),title="Retry intervals for the single extended-retry request")
    ax.legend();fig.tight_layout();fig.savefig(figures / "retry_intervals.png",dpi=180);plt.close(fig)
    fig,ax=plt.subplots(figsize=(6,3.8))
    ax.bar(["F1 (n=1)","10 faults (n=1)"],[100,100],color=["#3e6e9e","#287d57"])
    ax.set(ylim=(0,115),ylabel="Observed completed requests (%)",title="Observed completion; one request per scenario")
    ax.text(0,102,"1/1",ha="center");ax.text(1,102,"1/1",ha="center")
    fig.tight_layout();fig.savefig(figures / "extended_completion_rate.png",dpi=180);plt.close(fig)
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
