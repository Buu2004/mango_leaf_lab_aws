"""Presentation figures for Part B, built from the Kaggle notebook output.
Run:  python -I scripts/make_figures_partB.py <partB dir>     (reads kaggle_results/, writes figures/)
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np
import pandas as pd

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
RES, FIG = ROOT / "kaggle_results", ROOT / "figures"
FIG.mkdir(exist_ok=True)

C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]   # fixed order = MODELS order
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": TEXT2, "xtick.color": TEXT2,
    "ytick.color": TEXT2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "axes.titleweight": "bold", "axes.titlesize": 11, "axes.titlecolor": TEXT,
})
MODELS = ["MobileNetV2", "EfficientNetB0", "ResNet50", "EfficientNetB5", "EfficientNetB7"]
LABEL = {m: (m + " (baseline)" if m == "EfficientNetB0" else m) for m in MODELS}
COL = dict(zip(MODELS, C))


def note(fig, text):
    fig.text(0.01, 0.01, text, fontsize=8, color=TEXT2, ha="left", va="bottom")


cmp_ = pd.read_csv(RES / "model_comparison.csv").set_index("model").loc[MODELS]
cost = pd.read_csv(RES / "estimated_deployment_cost.csv").set_index("model").loc[MODELS]

# ---------------------------------------------------------------- 1. quality vs estimated cost
fig, ax = plt.subplots(figsize=(8, 5))
for m in MODELS:
    x = cost.loc[m, "est_cost_per_1000_usd"]
    yp, yo = cmp_.loc[m, "published_test_acc"], cmp_.loc[m, "acc_own_test"]
    ax.plot([x, x], [yp, yo], color=GRID, lw=2, zorder=1)
    ax.scatter(x, yp, s=90, color=COL[m], edgecolor="white", linewidth=2, zorder=3)
    ax.scatter(x, yo, s=90, facecolor="white", edgecolor=COL[m], linewidth=2, zorder=3)
    star = "*" if m == "EfficientNetB7" else ""
    off, ha = ((-10, 4), "right") if m == "EfficientNetB0" else ((10, 4), "left")
    ax.annotate(LABEL[m] + star, (x, max(yp, yo)), xytext=off, textcoords="offset points", fontsize=9, color=TEXT, ha=ha)
ax.scatter([], [], s=70, color=TEXT2, label="Published test accuracy (authors' own split)")
ax.scatter([], [], s=70, facecolor="white", edgecolor=TEXT2, linewidth=2, label="Our re-evaluation on Kaggle (split not verified)")
ax.legend(frameon=False, fontsize=8, loc="lower right")
ax.set_xlabel("Estimated Lambda worker cost per 1,000 predictions (USD, list price)")
ax.set_ylabel("Test accuracy")
ax.set_ylim(0.90, 1.005); ax.set_xlim(0.015, 0.095)
ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:.3f}"))
ax.set_title("EfficientNetB5 / B7 cost 2-3x more than the baseline without higher accuracy")
fig.subplots_adjust(bottom=0.2)
note(fig, "Cost is ESTIMATED from Member 2's AWS-measured EfficientNetB0 run (0.0279 USD/1,000) scaled by Kaggle-measured differences; 1 cold start in 8.\n"
          "* EfficientNetB7's published accuracy was measured on augmented (darkened) test images.")
fig.savefig(FIG / "b1_accuracy_vs_estimated_cost.png", dpi=170); plt.close(fig)

# ---------------------------------------------------------------- 2. computational resources (small multiples)
panels = [("forward_p50_ms", "CPU latency p50, batch 1 (ms)", "{:.0f}"),
          ("peak_rss_mb", "Peak memory incl. TensorFlow (MB)", "{:,.0f}"),
          ("fp32_file_mb", "Model file, FP32 .keras (MB)", "{:.0f}"),
          ("model_load_s", "Model loading time (s)", "{:.1f}")]
fig, axes = plt.subplots(2, 2, figsize=(10, 6.2))
y = np.arange(len(MODELS))[::-1]
for ax, (col, title, fmt) in zip(axes.flat, panels):
    v = cmp_[col].values
    base = cmp_.loc["EfficientNetB0", col]
    ax.barh(y, v, color=[COL[m] for m in MODELS], height=0.62, edgecolor="white", linewidth=2)
    ax.set_yticks(y, [LABEL[m].replace(" (baseline)", "\n(baseline)") for m in MODELS], fontsize=8)
    ax.set_title(title, loc="left", fontsize=10); ax.grid(axis="y", visible=False)
    for yi, vi in zip(y, v):
        ax.text(vi + v.max() * 0.015, yi, fmt.format(vi) + f"  (x{vi / base:.1f})", va="center", fontsize=8, color=TEXT)
    ax.set_xlim(0, v.max() * 1.35)
    ax.tick_params(axis="x", labelsize=8)
fig.suptitle("Computational resources per model (x = relative to the EfficientNetB0 baseline)", fontweight="bold", fontsize=11, x=0.01, ha="left")
fig.tight_layout(rect=(0, 0.05, 1, 0.95))
note(fig, "Kaggle-measured: Intel Xeon 2.20 GHz, CPU only, 1 thread, batch size 1, 10 warm-up + 3 x 50 timed runs, fresh process per repetition.")
fig.savefig(FIG / "b2_resources.png", dpi=170); plt.close(fig)

# ---------------------------------------------------------------- 3. monthly Lambda cost vs EC2
n = np.logspace(3, 6.3, 200)
fig, ax = plt.subplots(figsize=(8, 5))
for m in MODELS:
    ax.plot(n, n / 1000 * cost.loc[m, "est_cost_per_1000_usd"], color=COL[m], lw=2, label=LABEL[m])
ec2 = cost["est_ec2_monthly_usd"].iloc[0]
ax.axhline(ec2, color=TEXT2, lw=1.5, ls="--")
ax.text(1.4e4, ec2 * 1.15, f"EC2 t3.medium always on: ${ec2:.2f}/month", fontsize=8, color=TEXT2)
for m in ["EfficientNetB0", "EfficientNetB7"]:
    be = cost.loc[m, "est_break_even_vs_ec2_per_month"]
    ax.scatter(be, ec2, s=60, color=COL[m], edgecolor="white", linewidth=2, zorder=4)
    ax.annotate(f"break-even\n{be / 1e3:,.0f}k / month", (be, ec2), xytext=(0, -34), textcoords="offset points",
                ha="center", fontsize=8, color=TEXT, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none"))
ax.set_xscale("log"); ax.set_yscale("log")
ax.set_xlabel("Predictions per month"); ax.set_ylabel("Estimated monthly cost (USD)")
ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1e3:,.0f}k" if v < 1e6 else f"{v / 1e6:,.0f}M"))
ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:,.2f}" if v < 1 else f"${v:,.0f}"))
ax.legend(frameon=False, fontsize=8, loc="lower right")
ax.set_title("Larger models reach the EC2 break-even 3x sooner")
fig.subplots_adjust(bottom=0.2)
note(fig, "ESTIMATED. Worker Lambda only, ap-southeast-2 list price, free tier not applied, 1 cold start in 8.\n"
          "EC2 = t3.medium on-demand (730 h), enough RAM for every model.")
fig.savefig(FIG / "b3_monthly_cost_vs_ec2.png", dpi=170); plt.close(fig)

# ---------------------------------------------------------------- 4. data leakage in random splits
ls = pd.read_csv(RES / "leakage_sensitivity.csv").set_index("embedding_threshold")
rows = [("off (MD5+dHash only)", "Identical / near-identical pixels"),
        ("0.98", "Embedding similarity >= 0.98"),
        ("0.95", "Embedding similarity >= 0.95")]
nbs = [("abdallahwagih_test_leaked_pct", "EfficientNetB0 notebook"),
       ("diaakotb_test_leaked_pct", "MobileNetV2 / ResNet50 / B5 notebook"),
       ("salihkorkmaz_test_leaked_pct", "EfficientNetB7 notebook")]
fig, ax = plt.subplots(figsize=(8, 4.6))
w = 0.26
x = np.arange(len(rows))
for i, (col, lab) in enumerate(nbs):
    vals = [ls.loc[r, col] for r, _ in rows]
    bars = ax.bar(x + (i - 1) * w, vals, width=w - 0.02, color=["#f47230", "#999999", "#ee7fac"][i], label=lab, edgecolor="white", linewidth=2)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}%", ha="center", fontsize=8, color=TEXT, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none"))
ax.set_xticks(x, [r[1] for r in rows], fontsize=9)
ax.set_ylabel("Test images with a near-duplicate\nin the training set (%)")
ax.set_ylim(0, 100); ax.grid(axis="x", visible=False)
ax.legend(frameon=False, fontsize=8, loc="upper left")
ax.set_title("Random splits of MangoLeafBD leak the same leaf into train and test")
fig.subplots_adjust(bottom=0.22)
note(fig, "Kaggle-measured on all 4,000 images with each notebook's split rule reconstructed. Visual check: most pairs at 0.95-0.98 are the same leaf\n"
          "rotated or cropped, so the 0.98 row is a lower bound. Only 22-36 images are free of near-duplicates for all models at once.")
fig.savefig(FIG / "b4_data_leakage.png", dpi=170); plt.close(fig)

print("figures written to", FIG)
