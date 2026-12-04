"""Draw the four required figures from the result CSVs.

Usage:
    python make_figures.py

Inputs:  results/performance_runs.csv, results/memory_summary.csv
Outputs: figures/latency_vs_memory.png, figures/cold_vs_warm.png,
         figures/cost_vs_memory.png, figures/memory_utilization.png

Every figure is drawn only from those two CSVs, so it can be reproduced.
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np
import pandas as pd

from common import FIGURES_DIR, RESULTS_DIR

BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
NEUTRAL = "#c9c9c9"
POINTS = "#9c9c9c"

plt.rcParams.update({
    "font.size": 10,
    "axes.edgecolor": NEUTRAL,
    "axes.labelcolor": TEXT_2,
    "axes.titlecolor": TEXT,
    "axes.titlesize": 12,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "xtick.color": TEXT_2,
    "ytick.color": TEXT_2,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "legend.frameon": False,
    "savefig.dpi": 200,
    "savefig.bbox": "tight",
})


def num(series):
    return pd.to_numeric(series, errors="coerce")


def failure_note(row):
    parts = []
    for column, label in (("n_oom", "OOM"), ("n_timeouts", "timeout"), ("n_errors", "error")):
        value = row.get(column)
        if value and not (isinstance(value, float) and math.isnan(value)) and int(value) > 0:
            parts.append(f"{int(value)} {label}")
    return ", ".join(parts)


def subtitle(ax, text):
    ax.text(0, 1.02, text, transform=ax.transAxes, color=TEXT_2, fontsize=9, va="bottom")


def save(fig, name):
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    path = FIGURES_DIR / name
    fig.savefig(path)
    plt.close(fig)
    print(f"Wrote {path}")


def latency_vs_memory(runs, summary):
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    memories = sorted(summary["memory_mb"])
    warm = runs[(runs["cold_classification"] == "warm") & (runs["status"] == "COMPLETED")]

    rng = np.random.default_rng(0)
    for memory in memories:
        values = num(warm.loc[warm["memory_mb"] == memory, "duration_ms"]) / 1000
        jitter = rng.uniform(-35, 35, len(values))
        ax.scatter(memory + jitter, values, s=12, color=POINTS, alpha=0.7,
                   linewidths=0, zorder=2, label=None)

    ok = summary.dropna(subset=["p50_ms"]).sort_values("memory_mb")
    ax.plot(ok["memory_mb"], ok["p50_ms"] / 1000, color=BLUE, lw=2,
            marker="o", ms=7, label="p50 (bar: 95% bootstrap CI)", zorder=3)
    if {"p50_ci_low_ms", "p50_ci_high_ms"} <= set(ok.columns):
        low = (ok["p50_ms"] - num(ok["p50_ci_low_ms"])) / 1000
        high = (num(ok["p50_ci_high_ms"]) - ok["p50_ms"]) / 1000
        ax.errorbar(ok["memory_mb"], ok["p50_ms"] / 1000, yerr=[low, high], fmt="none",
                    ecolor=BLUE, elinewidth=1.5, capsize=4, zorder=3)
    ax.plot(ok["memory_mb"], ok["p95_ms"] / 1000, color=ORANGE, lw=2,
            marker="s", ms=7, label="p95", zorder=3)

    counts = {}
    for _, row in summary.iterrows():
        note = failure_note(row)
        if pd.isna(row["p50_ms"]):
            ax.scatter(row["memory_mb"], 0, marker="x", s=60, color=TEXT, zorder=4, clip_on=False)
            ax.annotate(f"no successful\nwarm run\n{note}", (row["memory_mb"], 0),
                        xytext=(0, 12), textcoords="offset points", ha="center",
                        fontsize=8, color=TEXT)
        counts[row["memory_mb"]] = int(row["n_warm"]) if not pd.isna(row["n_warm"]) else 0

    ax.set_xticks(memories, [f"{m}\nn={counts.get(m, 0)}" for m in memories])
    ax.set_xlabel("Lambda memory (MB); n = warm, completed invocations")
    ax.set_ylabel("Warm handler duration (s)")
    ax.set_ylim(bottom=0)
    ax.set_title("Warm handler latency by Lambda memory", pad=22)
    subtitle(ax, "Measured; gray dots are individual warm, completed invocations")
    ax.legend(loc="upper right")
    save(fig, "latency_vs_memory.png")


def cold_vs_warm(runs, summary):
    fig, ax = plt.subplots(figsize=(8, 4.5))
    memories = sorted(summary["memory_mb"])
    x = np.arange(len(memories))
    width = 0.36
    gap = 0.02
    completed = runs[runs["status"] == "COMPLETED"]

    for i, memory in enumerate(memories):
        rows = completed[completed["memory_mb"] == memory]
        warm = num(rows.loc[rows["cold_classification"] == "warm", "duration_ms"]) / 1000
        cold = rows[rows["cold_classification"] == "cold"]
        cold_handler = num(cold["duration_ms"]) / 1000
        cold_init = (num(cold["init_ms"]) / 1000).fillna(0)
        cold_timeout = (num(cold["init_timeout_ms"]) / 1000).fillna(0)

        warm_x, cold_x = x[i] - width / 2 - gap / 2, x[i] + width / 2 + gap / 2
        if len(warm):
            ax.bar(warm_x, warm.median(), width, color=BLUE, zorder=3)
            ax.text(warm_x, warm.median(), f"warm\nn={len(warm)}", ha="center",
                    va="bottom", fontsize=8, color=TEXT_2)
        if len(cold):
            timeout_mean = cold_timeout.mean()
            init_mean, handler_mean = cold_init.mean(), cold_handler.mean()
            bottom = 0.0
            for value, color in ((timeout_mean, AQUA), (init_mean, ORANGE), (handler_mean, BLUE)):
                if value > 0:
                    ax.bar(cold_x, value, width, bottom=bottom, color=color,
                           edgecolor="white", linewidth=1.5, zorder=3)
                    bottom += value
            n_timeout = int((cold_timeout > 0).sum())
            label = f"cold\nn={len(cold)}" + (f"\n{n_timeout} init timeout" if n_timeout else "")
            ax.text(cold_x, bottom, label, ha="center", va="bottom", fontsize=8, color=TEXT_2)
        if not len(warm) and not len(cold):
            ax.annotate("no completed\ninvocations", (x[i], 0), xytext=(0, 8),
                        textcoords="offset points", ha="center", va="bottom",
                        fontsize=8, color=TEXT)

    handles = [
        Patch(color=BLUE, label="Handler duration (cold: incl. model load)"),
        Patch(color=ORANGE, label="Platform init duration"),
    ]
    if num(completed.get("init_timeout_ms", pd.Series(dtype=float))).fillna(0).gt(0).any():
        handles[0] = Patch(color=BLUE, label="Handler duration (cold: incl. model load, and re-run init after a timeout)")
        handles.append(Patch(color=AQUA, label="Timed-out init attempt (10 s limit)"))
    ax.set_xticks(x, [str(m) for m in memories])
    ax.set_xlabel("Lambda memory (MB)")
    ax.set_ylabel("Seconds")
    ax.set_title("Cold vs warm invocation time", pad=22)
    subtitle(ax, "Measured; warm = median, cold = mean of classified cold starts")
    ax.margins(y=0.15)
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)
    save(fig, "cold_vs_warm.png")


def cost_vs_memory(summary):
    """GB-seconds per warm and per cold invocation, in two panels.

    Normalised per invocation type, because the number of cold starts per round
    depends on Lambda's scaling and would bias a per-success average. The two
    panels have their own axes since cold invocations cost ~40x more.
    """
    ordered = summary.sort_values("memory_mb")
    labels = [str(m) for m in ordered["memory_mb"]]
    x = np.arange(len(ordered))
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))
    panels = (
        (axes[0], "warm_gb_s_per_invocation", "Per warm invocation", "{:.3f}"),
        (axes[1], "cold_gb_s_per_invocation", "Per cold invocation", "{:.1f}"),
    )
    for ax, column, title, fmt in panels:
        values = num(ordered[column])
        ax.bar(x, values.fillna(0), 0.6, color=BLUE, zorder=3)
        for i, value in enumerate(values):
            ax.text(i, 0 if pd.isna(value) else value,
                    "n/a" if pd.isna(value) else fmt.format(value),
                    ha="center", va="bottom", fontsize=9, color=TEXT)
        ax.set_xticks(x, labels)
        ax.set_xlabel("Lambda memory (MB)")
        ax.set_title(title, fontsize=11, pad=8)
        ax.margins(y=0.15)
    axes[0].set_ylabel("Mean billed GB-seconds")
    fig.suptitle("Compute consumption by Lambda memory", x=0.06, ha="left",
                 fontsize=12, fontweight="bold", color=TEXT)
    fig.text(0.06, 0.905, "Measured billed duration × memory; completed invocations; "
             "a cold invocation's billed time includes its init",
             fontsize=9, color=TEXT_2, ha="left")
    fig.subplots_adjust(top=0.78, wspace=0.25)
    save(fig, "cost_vs_memory.png")


def memory_utilization(summary):
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    ordered = summary.sort_values("memory_mb")
    x = np.arange(len(ordered))
    configured = num(ordered["memory_mb"])
    peak = num(ordered["peak_memory_mb"])
    ax.bar(x, configured, 0.6, color="white", edgecolor=NEUTRAL, linewidth=1.5,
           label="Configured memory", zorder=2)
    ax.bar(x, peak.fillna(0), 0.4, color=BLUE, label="Peak memory used", zorder=3)
    for i, (_, row) in enumerate(ordered.iterrows()):
        note = failure_note(row)
        text = f"{row['headroom_pct']:.0f}% free" if not pd.isna(row["headroom_pct"]) else ""
        if note:
            text = f"{text}\n{note}".strip()
        ax.text(i, configured.iloc[i], text, ha="center", va="bottom", fontsize=8, color=TEXT)
    ax.set_xticks(x, [str(m) for m in ordered["memory_mb"]])
    ax.set_xlabel("Lambda memory (MB)")
    ax.set_ylabel("MB")
    ax.set_title("Configured vs peak memory used", pad=22)
    subtitle(ax, "Measured Max Memory Used (REPORT lines); usage grows with the limit, "
                 "so it is not the minimum requirement")
    ax.margins(y=0.15)
    ax.legend(loc="upper left")
    save(fig, "memory_utilization.png")


def main() -> None:
    runs = pd.read_csv(RESULTS_DIR / "performance_runs.csv")
    summary = pd.read_csv(RESULTS_DIR / "memory_summary.csv")
    latency_vs_memory(runs, summary)
    cold_vs_warm(runs, summary)
    cost_vs_memory(summary)
    memory_utilization(summary)


if __name__ == "__main__":
    main()
