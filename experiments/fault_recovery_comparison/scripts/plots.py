"""Render PNG figures with Matplotlib from a local JSON report input."""
import json
from datetime import datetime
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLORS={"A":"#205A9E","B":"#B3552C"}
NAMES={"A":"Native Lambda","B":"SQS"}
FILES=("recovery_time_comparison","recovery_time_distribution","retry_wait_vs_processing",
       "recovery_timeline","compute_usage_comparison")


def chart(name,out,title,draw=None):
    fig,ax=plt.subplots(figsize=(9,4.8))
    ax.set_title(title,loc="left",fontweight="bold")
    if draw:
        draw(ax)
        ax.spines[["right","top"]].set_visible(False)
        ax.grid(axis="x",alpha=.22)
    else:
        ax.set_axis_off()
        ax.text(.5,.46,"No Phase 2 measurements available",ha="center",va="center",transform=ax.transAxes)
    fig.tight_layout()
    fig.savefig(out/(name+".png"),dpi=160,facecolor="white")
    plt.close(fig)


def render(payload,out):
    rows=payload["rows"]
    measured=[r for r in rows if r["case"][1:5]=="1-R0" and r.get("finding")=="VERIFIED"
              and r.get("recovery_s") is not None]
    agg=[r for r in payload["aggregates"] if r["median_s"] is not None]
    usages=[r for r in payload["aggregates"] if r["observed_gb_s"] is not None]
    timelines=[r for r in rows if r.get("event_utc") and r.get("invocations")]

    def median(ax):
        ax.barh([NAMES[r["architecture"]] for r in agg],[r["median_s"] for r in agg],
                color=[COLORS[r["architecture"]] for r in agg])
        ax.axvline(120,color="#444",linestyle="--",label="120-second target")
        ax.legend(frameon=False)
        ax.set_xlabel("Median verified recovery (seconds)")

    def distribution(ax):
        for i,a in enumerate("AB"):
            samples=[r["recovery_s"] for r in measured if r["architecture"]==a]
            ax.scatter(samples,[i+(j-(len(samples)-1)/2)*.04 for j in range(len(samples))],color=COLORS[a])
        ax.set_yticks([0,1],labels=[NAMES[a] for a in "AB"])
        ax.axvline(120,color="#444",linestyle="--")
        ax.set_xlabel("Individual verified recovery (seconds)")

    def breakdown(ax):
        by_mode={}
        for a in "AB":
            parts=[r for r in measured if r["architecture"]==a and r.get("retry_wait_s") is not None
                   and r.get("reprocess_s") is not None]
            if parts:
                by_mode[a]=(sum(r["retry_wait_s"] for r in parts)/len(parts),
                            sum(r["reprocess_s"] for r in parts)/len(parts))
        labels=[NAMES[a] for a in by_mode]
        waits=[x[0] for x in by_mode.values()]
        ax.barh(labels,waits,color="#405F8A",label="Wait for retry")
        ax.barh(labels,[x[1] for x in by_mode.values()],left=waits,color="#389875",label="Successful reprocessing")
        ax.legend(frameon=False)
        ax.set_xlabel("Mean time (seconds)")

    def timeline(ax):
        for i,r in enumerate(timelines):
            origin=datetime.fromisoformat(r["event_utc"])
            for inv in r["invocations"]:
                start=(datetime.fromisoformat(inv["start_utc"])-origin).total_seconds()
                end=(datetime.fromisoformat(inv["end_utc"])-origin).total_seconds()
                ax.hlines(i,start,end,color=COLORS[r["architecture"]],lw=3)
                ax.scatter([end],[i],color="#A3293D" if inv["timeout"] else COLORS[r["architecture"]],s=17)
        ax.set_yticks(range(len(timelines)),labels=[r["case"] for r in timelines],fontsize=7)
        ax.invert_yaxis()
        ax.set_xlabel("Seconds since each S3 event · red marker indicates platform timeout")

    def compute(ax):
        ax.barh([NAMES[r["architecture"]] for r in usages],[r["observed_gb_s"] for r in usages],
                color=[COLORS[r["architecture"]] for r in usages])
        ax.set_xlabel("Matched worker compute for single-fault cases (GB-seconds)")

    titles=("Median single-fault recovery","Single-fault sample distribution","Retry waiting and reprocessing",
            "Observed invocation timeline","Observed worker compute")
    for name,title,enabled,plot in zip(FILES,titles,(agg,measured,measured,timelines,usages),
                                        (median,distribution,breakdown,timeline,compute)):
        chart(name,out,title,plot if enabled else None)


if __name__=="__main__":
    render(json.loads(Path(sys.argv[1]).read_text()),Path(sys.argv[2]))
