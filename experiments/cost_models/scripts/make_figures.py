"""Figures for Part A. Run after cost_model.py:  python -I scripts/make_figures.py <cost_models dir>"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import pandas as pd

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
RES, FIG = ROOT / "results", ROOT / "figures"
FIG.mkdir(exist_ok=True)

# reference categorical palette, fixed order
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": TEXT2, "xtick.color": TEXT2,
    "ytick.color": TEXT2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "axes.titleweight": "bold", "axes.titlesize": 11, "axes.titlecolor": TEXT,
})
usd = FuncFormatter(lambda v, _: f"${v:,.2f}" if v < 1 else f"${v:,.0f}")
cnt = FuncFormatter(lambda v, _: f"{v:,.0f}")


def note(fig, text):
    fig.text(0.01, 0.01, text, fontsize=8, color=TEXT2, ha="left", va="bottom")


ARCH = [
    ("A1 Lambda 1024 MB (serverless)", "Lambda 1,024 MB (serverless)"),
    ("B EC2 t3.medium, public subnet", "EC2 t3.medium, public subnet"),
    ("D Fargate container 1 vCPU/2 GB", "Fargate container, 1 vCPU / 2 GB"),
    ("C EC2 t3.medium, private subnet + NAT", "EC2 t3.medium + NAT gateway"),
]

# ---------------------------------------------------------------- Figure 1
cur = pd.read_csv(RES / "curve.csv")
be = pd.read_csv(RES / "break_even.csv")
fig, ax = plt.subplots(figsize=(8, 5))
for (col, label), color in zip(ARCH, C):
    ax.plot(cur["predictions_per_month"], cur[col], color=color, lw=2, label=label)
ax.set_xscale("log"); ax.set_yscale("log")
ax.xaxis.set_major_formatter(cnt); ax.yaxis.set_major_formatter(usd)
for x in (1000, 10000, 100000):
    ax.axvline(x, color=TEXT2, lw=0.8, ls=":")
b = be[(be["pricing"] == "list price (no free tier)") & (be["compared_with"] == "B EC2 t3.medium, public subnet")
       & (be["versus"] == "A1 Lambda 1024 MB")]["break_even_predictions_per_month"].iloc[0]
b = float(b)
yb = float(pd.Series(cur["B EC2 t3.medium, public subnet"]).iloc[(cur["predictions_per_month"] - b).abs().argmin()])
ax.plot([b], [yb], "o", ms=8, color=TEXT, mec="white", mew=2, zorder=5)
ax.annotate(f"break-even vs EC2:\n{b/1e6:.2f} M predictions / month", (b, yb), xytext=(-20, -75), textcoords="offset points", arrowprops=dict(arrowstyle="-", color=TEXT2, lw=0.8),
            fontsize=8.5, color=TEXT, ha="right")
ax.set_xlabel("Predictions per month (log scale)")
ax.set_ylabel("Monthly cost, USD (log scale)")
ax.set_title("Monthly cost vs prediction volume, ap-southeast-2 list prices")
ax.legend(frameon=False, fontsize=8, loc="upper left")
ax.set_xlim(100, 10_000_000 * 1.0)
fig.subplots_adjust(right=0.95, bottom=0.2)
note(fig, "Mixed: Lambda GB-s measured (Member 2, 1 cold start in 8); prices = AWS list price 2026-12; other usage estimated.\n"
          "Dotted lines = 1k / 10k / 100k scenarios. Cognito excluded (identical in all designs).")
fig.savefig(FIG / "monthly_cost.png", dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- Figure 2
sv = pd.read_csv(RES / "serverless_cost_model.csv")
sv = sv[(sv["memory_mb"] == 1024) & (sv["pricing"] == "list price (no free tier)")]
services = ["Lambda (inference worker)", "Lambda (API)", "API Gateway", "SQS", "S3", "DynamoDB",
            "CloudWatch Logs", "CloudFront", "ECR"]
fig, axes = plt.subplots(1, 4, figsize=(13, 4.2), sharey=True)
for ax, n in zip(axes, [0, 1000, 10000, 100000]):
    r = sv[sv["predictions_per_month"] == n].iloc[0]
    vals = [r[s] for s in services]
    ax.barh(services, vals, color=C[0], height=0.6)
    ax.invert_yaxis()
    tot = r["total_usd_month_excl_cognito"]
    ax.set_title(f"{n:,} predictions/month\ntotal ${tot:,.2f}")
    for i, v in enumerate(vals):
        ax.text(v, i, f" ${v:.3f}" if v < 1 else f" ${v:.2f}", va="center", fontsize=7.5, color=TEXT)
    ax.set_xlim(0, max(vals) * 1.45 if max(vals) else 1)
    ax.xaxis.set_major_formatter(usd)
    ax.grid(axis="y", visible=False)
fig.suptitle("Serverless cost by AWS service (Lambda 1,024 MB, list price, no free tier)", fontweight="bold")
fig.subplots_adjust(left=0.16, right=0.98, top=0.8, bottom=0.17, wspace=0.35)
note(fig, "Mixed: worker Lambda measured GB-s x list price; request counts from backend code; image size, log volume and "
          "web traffic estimated. SQS idle polling (~0.26 USD) assumes the SQS trigger is left enabled.")
fig.savefig(FIG / "service_breakdown.png", dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- Figure 3
ec = pd.read_csv(RES / "ec2_cost_model.csv")
ec = ec[ec["pricing"] == "list price (no free tier)"]
fig, ax = plt.subplots(figsize=(9, 4.8))
scen = [0, 1000, 10000, 100000]
w = 0.2
for j, ((col, label), color) in enumerate(zip(ARCH, C)):
    ys = [ec[ec["predictions_per_month"] == n][col].iloc[0] for n in scen]
    xs = [i + (j - 1.5) * (w + 0.02) for i in range(len(scen))]
    ax.bar(xs, ys, width=w, color=color, label=label)
    for x, y in zip(xs, ys):
        ax.text(x, y + 1, f"{y:.0f}" if y >= 10 else f"{y:.2f}", ha="center", fontsize=7.5, color=TEXT)
ax.set_xticks(range(len(scen)), [f"{n:,}" for n in scen])
ax.set_xlabel("Predictions per month")
ax.set_ylabel("Monthly cost, USD")
ax.yaxis.set_major_formatter(usd)
ax.set_title("Serverless vs container vs EC2 / NAT, monthly cost per scenario")
ax.legend(frameon=False, fontsize=8, ncol=2, loc="upper left", bbox_to_anchor=(0, 1.0))
ax.set_ylim(0, 115)
ax.grid(axis="x", visible=False)
fig.subplots_adjust(bottom=0.22)
note(fig, "Mixed: measured Lambda GB-s; always-on designs = list price x 730 h + EBS + public IPv4 (+ NAT).\n"
          "All designs share the same API, S3, DynamoDB, SQS, CloudFront costs; Cognito excluded.")
fig.savefig(FIG / "serverless_vs_ec2.png", dpi=160)
plt.close(fig)

# ---------------------------------------------------------------- Figure 4
lc = pd.read_csv(RES / "lambda_cost_per_1000.csv").sort_values("memory_mb")
fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4))
labels = [f"{m:,}" for m in lc["memory_mb"]]
a1.bar(labels, lc["usd_per_1000_mix_1_in_8_cold"], color=C[0], width=0.6)
for i, v in enumerate(lc["usd_per_1000_mix_1_in_8_cold"]):
    a1.text(i, v, f"${v:.3f}", ha="center", va="bottom", fontsize=8, color=TEXT)
a1.set_title("Worker Lambda cost per 1,000 predictions")
a1.set_ylabel("USD per 1,000 (1 cold start in 8)")
a1.grid(axis="x", visible=False)
a2.bar(labels, lc["warm_p50_ms"], color=C[0], width=0.6)
for i, v in enumerate(lc["warm_p50_ms"]):
    a2.text(i, v, f"{v:.0f} ms", ha="center", va="bottom", fontsize=8, color=TEXT)
a2.set_title("Warm latency p50 (measured)")
a2.set_ylabel("ms")
a2.grid(axis="x", visible=False)
for a in (a1, a2):
    a.set_xlabel("Lambda memory (MB)")
fig.subplots_adjust(bottom=0.22, wspace=0.3)
note(fig, "Mixed: GB-seconds and latency measured by Member 2 (16 images per setting); converted at the ap-southeast-2 "
          "list price 0.0000166667 USD/GB-s + 0.20 USD per million requests.")
fig.savefig(FIG / "lambda_cost_vs_memory.png", dpi=160)
plt.close(fig)
print("figures ok")
