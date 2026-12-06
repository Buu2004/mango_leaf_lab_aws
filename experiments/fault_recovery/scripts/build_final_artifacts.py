"""Rebuild the final SQS CSV and presentation figures from archived evidence. No AWS calls."""
import csv
import json
import os
from pathlib import Path
import re
from datetime import datetime
from statistics import median
from urllib.parse import unquote_plus

ROOT = Path(__file__).resolve().parents[3]
SQS = ROOT / "experiments/fault_recovery"
PRIVATE = ROOT / "lab-private"
COMPARISON = ROOT / "experiments/fault_recovery_comparison"


def read(path):
    return json.loads(path.read_text())


def seconds(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def timestamps(messages, marker, ident):
    pattern = rf"{marker} utc=(\S+) prediction={re.escape(ident)} receive_count=(\d+)"
    return {int(m[2]): m[1] for line in messages if (m := re.search(pattern, line))}


def sqs_rows():
    f1 = PRIVATE / "F1-a0e65fc0"
    f0_id = "035fd849-144d-4480-87ab-b0da69317bf3"
    f0_logs = (PRIVATE / "timeout-recovery-5801207e/worker-logs.txt").read_text().splitlines()
    f0_end = next(re.search(r"\S+ \[INFO\]\s+(\S+)", line)[1]
                  for line in f0_logs if f"Prediction {f0_id} completed" in line)
    yield make_row("F0", f0_id, f0_logs, f0_end, "", False, 5, "completion_log_only")
    f1_item = read(f1 / "final-record.json")["Item"]
    yield make_row("F1", f1_item["predictionId"]["S"], messages(f1),
                   f1_item["completedAt"]["S"], "", False, 5, "saved_logs_and_record", f1.name)
    for name in ("F2", "F3"):
        directory, = (PRIVATE / "f2-f3-recovery").glob(f"*-{name}-*")
        summary = read(directory / "summary.json")
        item = {k: v["S"] if isinstance(v, dict) and "S" in v else v
                for k, v in read(directory / "prediction.json").items()}
        dlq = False
        if name == "F3":
            saved, = directory.glob("dlq-observation-*.json")
            dlq = any(unquote_plus(record["s3"]["object"]["key"]) == item["imageKey"]
                      for envelope in read(saved)
                      for record in json.loads(envelope["Body"])["Records"])
            assert dlq and summary["dlq_verified"] and item["status"] == "FAILED"
        yield make_row(name, summary["prediction_id"], messages(directory), item.get("completedAt", ""),
                       item["updatedAt"] if dlq else "", dlq, 5,
                       "saved_logs_record_and_matching_dlq" if dlq else "saved_logs_and_record")
    directory, = (PRIVATE / "ten-fault-recovery").glob("2026*")
    summary = read(directory / "summary.json")
    yield make_row("TEN_FAULT_EXTENDED", summary["prediction_id"], messages(directory),
                   summary["completed_utc"], "", False, 11, "saved_logs_and_record", directory.name)


def messages(directory):
    return [e["message"] for e in read(directory / "worker-logs.json")["events"]]


def make_row(scenario, ident, logs, completed, failed, dlq, configured, scope, run_id=None):
    attempts = timestamps(logs, "ATTEMPT", ident)
    faults = timestamps(logs, "FAULT_TEST", ident)
    first_fault = faults.get(1, "")
    ending = completed or failed
    assert attempts and ending and sorted(attempts) == list(range(1, len(attempts) + 1))
    return dict(run_id=run_id or scenario, scenario=scenario, prediction_id_prefix=ident.split("-")[0],
                injected_failures=len(faults), observed_claimed_attempts=len(attempts),
                max_receive_count=max(attempts), first_failure_utc=first_fault, completed_utc=completed,
                recovery_seconds=round(seconds(first_fault, completed), 6) if first_fault and completed else "",
                final_status="COMPLETED" if completed else "FAILED", evidence_scope=scope,
                failed_utc=failed, terminal_failure_seconds=round(seconds(first_fault, failed), 6) if failed else "",
                first_attempt_utc=attempts[1], retry_count=len(attempts) - 1, configured_max_receive_count=configured,
                dlq_observed=dlq, attempt_offsets=[seconds(attempts[1], value) for value in attempts.values()],
                outcome_offset=seconds(attempts[1], ending))


def save_figures(rows, samples):
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/mango-final-report-matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    plt.rcParams.update({"font.size": 11, "axes.titleweight": "bold", "axes.spines.top": False,
                         "axes.spines.right": False, "figure.facecolor": "white"})
    output = SQS / "figures"
    blue, green, orange, gray = "#225C93", "#17785F", "#AD4426", "#53677D"

    def finish(fig, filename):
        fig.tight_layout()
        fig.savefig(output / filename, dpi=180, bbox_inches="tight")
        plt.close(fig)

    primary = rows[:4]
    fig, ax = plt.subplots(figsize=(9.6, 4))
    for i, row in enumerate(primary):
        ax.hlines(i, 0, row["outcome_offset"] / 60, color="#B8C5D1")
        ax.scatter([x / 60 for x in row["attempt_offsets"]], [i] * len(row["attempt_offsets"]),
                   color=blue, label="Worker attempt" if i == 0 else None, zorder=3, s=27)
        done = row["final_status"] == "COMPLETED"
        ax.scatter(row["outcome_offset"] / 60, i + .16, color=green if done else orange,
                   marker="s" if done else "X", zorder=4, s=45,
                   label="Completed" if i == 0 else "Failed" if not done else None)
    ax.set(yticks=range(4), yticklabels=[r["scenario"] for r in primary],
           xlabel="Minutes since first worker attempt", title="SQS recovery timeline")
    ax.invert_yaxis()
    ax.legend(loc="upper right", frameon=False)
    ax.grid(axis="x", alpha=.2)
    finish(fig, "recovery_timeline.png")

    fig, ax = plt.subplots(figsize=(8.2, 4))
    for i, row in enumerate(primary):
        done = row["final_status"] == "COMPLETED"
        if done:
            ax.bar(i, 100, width=.56, color=green)
            ax.text(i, 104, "1/1", ha="center")
        else:
            ax.scatter(i, 0, color=orange, marker="X", s=70, clip_on=False)
            ax.text(i, 8, "0/1 · FAILED + DLQ", ha="center", color=orange)
    ax.set(xticks=range(4), xticklabels=[r["scenario"] for r in primary], ylim=(0, 115),
           ylabel="Successful completion (%)", title="SQS completion by failure scenario")
    finish(fig, "completion_rate.png")

    fig, ax = plt.subplots(figsize=(8.7, 4.2))
    for row in primary[1:]:
        recovered = row["recovery_seconds"] != ""
        value = row["recovery_seconds"] if recovered else row["terminal_failure_seconds"]
        ax.scatter(row["retry_count"], value, s=80, color=green if recovered else orange,
                   marker="o" if recovered else "X",
                   label="Recovery time" if row["scenario"] == "F1" else
                   "Time to FAILED" if not recovered else None)
        ax.annotate(f"{row['scenario']} · {value:,.2f} s", (row["retry_count"], value),
                    xytext=(9, 0), textcoords="offset points", va="center")
    ax.set(xlim=(.6, 5.05), xticks=[1, 2, 3, 4], xlabel="Automatic redeliveries before outcome",
           ylabel="Seconds since first injected failure", title="SQS retries and time to outcome")
    ax.grid(alpha=.2)
    ax.legend(frameon=False)
    finish(fig, "retry_vs_recovery.png")

    fig, ax = plt.subplots(figsize=(9.7, 3.5))
    for y, (letter, values) in enumerate(samples.items()):
        color = blue if letter == "A" else orange
        for index, value in enumerate(values):
            ax.scatter(value, y + (index - 2) * .055, color=color, alpha=.65, s=28)
        ax.scatter(median(values), y, color=color, marker="D", edgecolor="white", s=85, zorder=3)
        x, align = (142, "left") if letter == "A" else (median(values) - 25, "right")
        ax.text(x, y + .18, f"Median {median(values):.2f} s", color=color, ha=align)
    ax.axvline(120, linestyle="--", color=gray, label="Additional target: 120 s")
    ax.set(yticks=[0, 1], yticklabels=["Native Lambda", "SQS"], xlim=(0, 870), ylim=(-.34, 1.42),
           xlabel="Recovery time (seconds)", title="Single-fault recovery by architecture")
    ax.invert_yaxis()
    ax.legend(loc="lower center", frameon=False)
    ax.grid(axis="x", alpha=.2)
    finish(fig, "native_vs_sqs_median_recovery.png")

    fig, ax = plt.subplots(figsize=(10, 3.5))
    ax.set(xlim=(0, 10), ylim=(0, 4.2))
    ax.axis("off")

    def box(x, y, label, color):
        ax.add_patch(FancyBboxPatch((x, y), 1.65, .48, boxstyle="round,pad=.04",
                                    facecolor="white", edgecolor=color, linewidth=1.4))
        ax.text(x + .825, y + .24, label, ha="center", va="center", color=color, fontsize=10)

    def arrow(x1, y1, x2, y2, color):
        ax.annotate("", (x2, y2), (x1, y1), arrowprops={"arrowstyle": "->", "color": color, "lw": 1.3})

    for y, title, color in [(3.15, "Primary architecture · SQS-triggered worker", blue),
                            (1.3, "Alternative · Lambda asynchronous invocation", green)]:
        ax.text(.15, y + .73, title, color=color, weight="bold")
        box(.15, y, "S3 upload", color)
        box(5.15, y, "Worker Lambda", color)
        box(7.85, y, "DynamoDB", color)
        arrow(6.83, y + .24, 7.8, y + .24, color)
        if y > 2:
            box(2.65, y, "SQS source queue", color)
            arrow(1.83, y + .24, 2.6, y + .24, color)
            arrow(4.33, y + .24, 5.1, y + .24, color)
            box(2.65, y - .85, "SQS DLQ", orange)
            arrow(3.475, y - .03, 3.475, y - .32, orange)
        else:
            arrow(1.83, y + .24, 5.1, y + .24, color)
            box(5.15, y - .85, "S3 failure destination", orange)
            arrow(5.975, y - .03, 5.975, y - .32, orange)
    finish(fig, "architecture_comparison.png")


def main():
    rows = list(sqs_rows())
    with (COMPARISON / "results/raw_results.csv").open() as f:
        samples = {letter: [] for letter in "AB"}
        for row in csv.DictReader(f):
            letter = row["architecture"]
            if row["case"].startswith(letter + "1-R") and row["stage"] == "VERIFIED":
                assert abs(seconds(row["first_failure_utc"], row["completed_utc"]) - float(row["recovery_s"])) < 1e-6
                samples[letter].append(float(row["recovery_s"]))
    assert all(len(values) == 5 for values in samples.values())
    fields = [key for key in rows[0] if key not in {"attempt_offsets", "outcome_offset"}]
    with (SQS / "results/recovery_runs.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    save_figures(rows, samples)


if __name__ == "__main__":
    main()
