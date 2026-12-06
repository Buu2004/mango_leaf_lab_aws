"""Part A cost model: serverless (Lambda) vs container (Fargate) vs EC2 (+/- NAT).

Inputs
  scripts/pricing.json                       AWS list prices, ap-southeast-2
  data/performance/memory_summary.csv        Member 2 (Alex) measurements
  data/performance/performance_runs.csv      Member 2 per-invocation data

Outputs (results/)
  pricing_assumptions.json      every price + workload assumption used
  lambda_cost_per_1000.csv      worker Lambda cost per 1,000 predictions by memory
  measured_experiment_cost.csv  modeled cost of the 80 invocations Alex measured
  serverless_cost_model.csv     per-service monthly cost, 4 scenarios
  ec2_cost_model.csv            architecture comparison, 4 scenarios
  break_even.csv                break-even volumes
  curve.csv                     monthly cost vs volume (for the figure)

Run:  python -I scripts/cost_model.py <cost_models dir>
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
P = json.loads((ROOT / "scripts" / "pricing.json").read_text())
OUT = ROOT / "results"
OUT.mkdir(exist_ok=True)
H = P["hours_per_month"]
MB_PER_GB = 1024.0

# ---------------------------------------------------------------- assumptions
# Measured values come from Member 2. Everything below marked "assumed" is an
# estimate that the report lists explicitly; change it here and re-run.
A = {
    "scenarios": [0, 1000, 10000, 100000],
    "recommended_memory_mb": 1024,          # Member 2 recommendation
    "baseline_memory_mb": 3008,             # repository baseline
    "cold_mix": "1 cold start in 8 requests (Member 2 fixed mix)",
    # browser -> API
    "api_requests_per_prediction": 4,       # assumed: 1 POST + ~2 status polls (3.5 s interval) + 1 history view amortised
    "api_lambda_memory_mb": 256,            # template.yaml
    "api_lambda_billed_ms": 100,            # assumed: not measured
    # storage
    "image_mb": 1.0,                        # assumed phone photo; Member 2 test images were 15-55 KB; frontend cap 5 MiB
    "s3_upload_retention_days": 7,          # template.yaml lifecycle rule
    "model_weights_gb": 0.02,               # assumed ~20 MB H5 (EfficientNetB0 + head)
    "website_gb": 0.0002,                   # repository website/ is ~100 KB
    "ecr_image_gb": 0.6,                    # Member 2 report: 596 MB image
    "ddb_item_kb": 1.0,                     # assumed
    # per prediction request counts (from backend code)
    "sqs_requests_per_prediction": 3,       # S3 event SendMessage + Receive + Delete
    "s3_post_per_prediction": 1,            # presigned POST upload
    "s3_get_per_prediction": 1,             # worker reads image
    "ddb_wru_per_prediction": 3,            # API PutItem + worker claim UpdateItem + COMPLETED UpdateItem
    "ddb_rru_per_prediction": 4,            # worker GetItem + ~2 API polls + history (consistent reads)
    "log_kb_per_prediction": 4.5,           # assumed: worker START/END/REPORT + info lines, API lines
    # website traffic
    "predictions_per_session": 8,           # assumed: one visit uploads ~8 images
    "page_kb_per_session": 150,             # website/ ~100 KB + Cognito hosted UI
    "cloudfront_requests_per_session": 15,  # assumed
    "users_per_month_per_1000_predictions": 25,  # assumed, for Cognito MAU
    # idle
    "sqs_idle_poll_requests_month": 5 * 3 * 60 * H,  # assumed: ~5 long-poll connections, 20 s each, while mapping enabled
    # EC2 / container alternatives: replace ONLY the inference worker; API, S3,
    # DynamoDB, SQS, Cognito, CloudFront stay identical (fairness rule).
    "ec2_instance": "t3.medium (2 vCPU, 4 GiB)",
    "ec2_ebs_gb": 20,
    "ec2_sqs_poll_requests_month": 1 * 3 * 60 * H,  # one 20 s long-poll loop
    "nat_gb_per_prediction_no_endpoint": 1.0 / 1024 + 0.00002,  # image fetched from S3 through NAT (no S3 gateway endpoint)
    "fargate_vcpu": 1.0,
    "fargate_gb": 2.0,
}


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


summary = {int(r["memory_mb"]): r for r in read_csv(ROOT / "data/performance/memory_summary.csv")}
runs = read_csv(ROOT / "data/performance/performance_runs.csv")


def write_csv(name, rows):
    with open(OUT / name, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------- 1. worker Lambda cost per 1,000
lam_rows = []
for mem in sorted(summary, reverse=True):
    r = summary[mem]
    gbs_mix = float(r["gb_s_per_1000_cold_1_in_8"])
    gbs_cold = float(r["gb_s_per_1000_all_cold"])
    gbs_warm = float(r["warm_gb_s_per_invocation"]) * 1000
    req = 1000 * P["lambda_request"]  # 1.0 invocation per image measured (no retries)
    lam_rows.append({
        "memory_mb": mem,
        "warm_p50_ms": r["p50_ms"],
        "cold_total_mean_ms": r["cold_mean_total_ms"],
        "gb_s_per_1000_mix": round(gbs_mix, 1),
        "usd_per_1000_all_warm": round(gbs_warm * P["lambda_gb_second"] + req, 5),
        "usd_per_1000_mix_1_in_8_cold": round(gbs_mix * P["lambda_gb_second"] + req, 5),
        "usd_per_1000_all_cold": round(gbs_cold * P["lambda_gb_second"] + req, 5),
        "source": "measured GB-s (Member 2) x list price",
    })
write_csv("lambda_cost_per_1000.csv", lam_rows)

# ----------------------------- 2. modeled cost of the experiment itself (RQ1)
exp_rows = []
for run_id in sorted({r["run_id"] for r in runs}):
    rr = [r for r in runs if r["run_id"] == run_id]
    gbs = sum(float(r["gb_seconds"]) for r in rr)
    exp_rows.append({
        "run_id": run_id,
        "memory_mb": rr[0]["memory_mb"],
        "invocations": len(rr),
        "gb_seconds": round(gbs, 2),
        "usd_list_price": round(gbs * P["lambda_gb_second"] + len(rr) * P["lambda_request"], 5),
    })
tot = sum(e["gb_seconds"] for e in exp_rows)
exp_rows.append({"run_id": "TOTAL", "memory_mb": "", "invocations": sum(e["invocations"] for e in exp_rows),
                 "gb_seconds": round(tot, 2),
                 "usd_list_price": round(sum(e["usd_list_price"] for e in exp_rows), 5)})
write_csv("measured_experiment_cost.csv", exp_rows)


# ------------------------------------------------ 3. serverless monthly model
def worker_lambda(n, mem):
    gbs = float(summary[mem]["gb_s_per_1000_cold_1_in_8"]) / 1000 * n
    return gbs, n  # GB-s, requests


def serverless_services(n, mem, free_tier=False):
    """Monthly cost per service for n predictions/month."""
    a = A
    w_gbs, w_req = worker_lambda(n, mem)
    api_req = n * a["api_requests_per_prediction"]
    api_gbs = api_req * a["api_lambda_memory_mb"] / MB_PER_GB * a["api_lambda_billed_ms"] / 1000
    tot_gbs, tot_req = w_gbs + api_gbs, w_req + api_req
    if free_tier:
        bill_gbs = max(0.0, tot_gbs - P["lambda_free_gb_seconds"])
        bill_req = max(0.0, tot_req - P["lambda_free_requests"])
    else:
        bill_gbs, bill_req = tot_gbs, tot_req
    lam_total = bill_gbs * P["lambda_gb_second"] + bill_req * P["lambda_request"]
    # split Lambda between worker and API proportionally to list cost
    w_list = w_gbs * P["lambda_gb_second"] + w_req * P["lambda_request"]
    a_list = api_gbs * P["lambda_gb_second"] + api_req * P["lambda_request"]
    share = w_list / (w_list + a_list) if (w_list + a_list) else 0
    sqs_req = n * a["sqs_requests_per_prediction"] + a["sqs_idle_poll_requests_month"]
    if free_tier:
        sqs_req = max(0.0, sqs_req - P["sqs_free_requests"])
    s3_storage_gb = (n * a["image_mb"] / MB_PER_GB) * a["s3_upload_retention_days"] / 30 \
        + a["model_weights_gb"] + a["website_gb"]
    s3 = s3_storage_gb * P["s3_storage_gb_month"] \
        + n * a["s3_post_per_prediction"] * P["s3_put_post_request"] \
        + n * a["s3_get_per_prediction"] * P["s3_get_request"]
    ddb = n * a["ddb_wru_per_prediction"] * P["ddb_write_request_unit"] \
        + n * a["ddb_rru_per_prediction"] * P["ddb_read_request_unit"]  # storage < 25 GB free
    log_gb = n * a["log_kb_per_prediction"] / MB_PER_GB / MB_PER_GB
    if free_tier:
        log_gb = max(0.0, log_gb - P["cw_logs_free_ingest_gb"])
    cw = log_gb * P["cw_logs_ingest_gb"] + log_gb * 7 / 30 * P["cw_logs_storage_gb_month"]
    sessions = n / a["predictions_per_session"]
    cf_gb = sessions * a["page_kb_per_session"] / MB_PER_GB / MB_PER_GB
    cf_req = sessions * a["cloudfront_requests_per_session"]
    if free_tier:
        cf_gb = max(0.0, cf_gb - P["cloudfront_free_out_gb"])
        cf_req = max(0.0, cf_req - P["cloudfront_free_requests"])
    cf = cf_gb * P["cloudfront_au_out_gb"] + cf_req * P["cloudfront_https_request"]
    mau = n / 1000 * a["users_per_month_per_1000_predictions"]
    cognito = max(0.0, mau - P["cognito_free_mau"]) * P["cognito_mau_tier1"] if free_tier \
        else mau * P["cognito_mau_tier1"]
    return {
        "Lambda (inference worker)": lam_total * share,
        "Lambda (API)": lam_total * (1 - share),
        "API Gateway": api_req * P["apigw_http_request"],
        "SQS": sqs_req * P["sqs_standard_request"],
        "S3": s3,
        "DynamoDB": ddb,
        "CloudWatch Logs": cw,
        "CloudFront": cf,
        "ECR": a["ecr_image_gb"] * P["ecr_storage_gb_month"],
        "Cognito": cognito,
    }


svc_rows = []
for mem in (A["recommended_memory_mb"], A["baseline_memory_mb"]):
    for ft in (False, True):
        for n in A["scenarios"]:
            s = serverless_services(n, mem, ft)
            row = {"memory_mb": mem, "pricing": "after always-free allowances" if ft else "list price (no free tier)",
                   "predictions_per_month": n}
            row.update({k: round(v, 4) for k, v in s.items()})
            tot = sum(v for k, v in s.items() if k != "Cognito")
            row["total_usd_month_excl_cognito"] = round(tot, 4)
            row["usd_per_1000_predictions"] = round(tot / n * 1000, 4) if n else ""
            row["note"] = "Cognito shown for reference only: identical in every architecture and free up to 10,000 MAU"
            svc_rows.append(row)
write_csv("serverless_cost_model.csv", svc_rows)

# Cognito MAU is identical across architectures and dominates at list price if
# no free tier is assumed; keep it in the table but out of the comparison so
# the comparison isolates the inference choice.
COMMON_EXCLUDE = {"Cognito"}


def serverless_total(n, mem, ft=False):
    s = serverless_services(n, mem, ft)
    return sum(v for k, v in s.items() if k not in COMMON_EXCLUDE)


def shared_non_worker(n, ft=False):
    """Everything except the inference worker (identical in every architecture)."""
    s = serverless_services(n, A["recommended_memory_mb"], ft)
    return sum(v for k, v in s.items() if k not in COMMON_EXCLUDE | {"Lambda (inference worker)", "SQS", "ECR"})


def sqs_cost(n, poll_requests, ft=False):
    req = n * A["sqs_requests_per_prediction"] + poll_requests
    if ft:
        req = max(0.0, req - P["sqs_free_requests"])
    return req * P["sqs_standard_request"]


def ec2_fixed_parts(nat):
    inst = P["ec2_hourly"][A["ec2_instance"]] * H
    ebs = A["ec2_ebs_gb"] * P["ebs_gp3_gb_month"]
    ipv4 = P["public_ipv4_hour"] * H  # instance public IP (B) or NAT's Elastic IP (C)
    natgw = P["nat_gateway_hour"] * H if nat else 0.0
    return inst, ebs, ipv4, natgw


def arch_costs(n, ft=False):
    base = shared_non_worker(n, ft)
    ecr = A["ecr_image_gb"] * P["ecr_storage_gb_month"]
    lam_rec = serverless_total(n, A["recommended_memory_mb"], ft)
    lam_base = serverless_total(n, A["baseline_memory_mb"], ft)
    inst, ebs, ipv4, _ = ec2_fixed_parts(False)
    sqs_ec2 = sqs_cost(n, A["ec2_sqs_poll_requests_month"], ft)
    ec2_b = base + inst + ebs + ipv4 + sqs_ec2 + ecr
    natgw = P["nat_gateway_hour"] * H
    nat_data = n * A["nat_gb_per_prediction_no_endpoint"] * P["nat_gateway_gb_processed"]
    ec2_c = base + inst + ebs + ipv4 + natgw + nat_data + sqs_ec2 + ecr
    ec2_c_ep = base + inst + ebs + ipv4 + natgw + n * 0.00002 * P["nat_gateway_gb_processed"] + sqs_ec2 + ecr
    farg = (A["fargate_vcpu"] * P["fargate_vcpu_hour"] + A["fargate_gb"] * P["fargate_gb_hour"]) * H
    fargate = base + farg + P["public_ipv4_hour"] * H + sqs_ec2 + ecr
    return {
        "A1 Lambda 1024 MB (serverless)": lam_rec,
        "A2 Lambda 3008 MB (serverless baseline)": lam_base,
        "B EC2 t3.medium, public subnet": ec2_b,
        "C EC2 t3.medium, private subnet + NAT": ec2_c,
        "C2 EC2 t3.medium, private subnet + NAT + S3 gateway endpoint": ec2_c_ep,
        "D Fargate container 1 vCPU/2 GB": fargate,
    }


ec2_rows = []
for ft in (False, True):
    for n in A["scenarios"]:
        c = arch_costs(n, ft)
        row = {"pricing": "after always-free allowances" if ft else "list price (no free tier)",
               "predictions_per_month": n}
        row.update({k: round(v, 2) for k, v in c.items()})
        ec2_rows.append(row)
write_csv("ec2_cost_model.csv", ec2_rows)

# fixed-cost breakdown of the always-on alternatives
inst, ebs, ipv4, _ = ec2_fixed_parts(False)
fixed_rows = [
    {"item": f"EC2 {A['ec2_instance']} x {H} h", "usd_month": round(inst, 2), "applies_to": "B, C"},
    {"item": f"EBS gp3 {A['ec2_ebs_gb']} GB", "usd_month": round(ebs, 2), "applies_to": "B, C"},
    {"item": "Public IPv4 address (instance in B, NAT Elastic IP in C, task in D)", "usd_month": round(ipv4, 2), "applies_to": "B, C, D"},
    {"item": f"NAT gateway x {H} h", "usd_month": round(P['nat_gateway_hour'] * H, 2), "applies_to": "C"},
    {"item": "NAT data processing per 1,000 predictions (image via NAT)", "usd_month": round(1000 * A['nat_gb_per_prediction_no_endpoint'] * P['nat_gateway_gb_processed'], 4), "applies_to": "C (variable)"},
    {"item": f"Fargate {A['fargate_vcpu']} vCPU + {A['fargate_gb']} GB x {H} h", "usd_month": round((A['fargate_vcpu'] * P['fargate_vcpu_hour'] + A['fargate_gb'] * P['fargate_gb_hour']) * H, 2), "applies_to": "D"},
    {"item": "ECR image storage", "usd_month": round(A['ecr_image_gb'] * P['ecr_storage_gb_month'], 3), "applies_to": "all"},
]
for k, v in P["ec2_hourly"].items():
    fixed_rows.append({"item": f"(sensitivity) EC2 {k} x {H} h", "usd_month": round(v * H, 2), "applies_to": "B/C alternative"})
write_csv("always_on_fixed_costs.csv", fixed_rows)

# ---------------------------------------------------------- 4. break-even
def break_even(arch, ft):
    lo, hi = 0, 50_000_000
    if arch_costs(hi, ft)["A1 Lambda 1024 MB (serverless)"] < arch_costs(hi, ft)[arch]:
        return None
    while hi - lo > 100:
        mid = (lo + hi) // 2
        c = arch_costs(mid, ft)
        if c["A1 Lambda 1024 MB (serverless)"] < c[arch]:
            lo = mid
        else:
            hi = mid
    return hi


be_rows = []
for ft in (False, True):
    for arch in ("B EC2 t3.medium, public subnet", "C EC2 t3.medium, private subnet + NAT",
                 "C2 EC2 t3.medium, private subnet + NAT + S3 gateway endpoint", "D Fargate container 1 vCPU/2 GB"):
        v = break_even(arch, ft)
        be_rows.append({"pricing": "after always-free allowances" if ft else "list price (no free tier)",
                        "compared_with": arch, "versus": "A1 Lambda 1024 MB",
                        "break_even_predictions_per_month": v if v else "none below 50M",
                        "per_day": round(v / 30.4) if v else "",
                        "per_minute_avg": round(v / H / 60, 1) if v else ""})
# same for baseline 3008 MB and cheaper EC2 sizes (sensitivity)
def be_generic(lam_mem, fixed_alt, var_alt_per_pred):
    lam_var = (float(summary[lam_mem]["gb_s_per_1000_cold_1_in_8"]) / 1000) * P["lambda_gb_second"] + P["lambda_request"]
    return fixed_alt / max(1e-12, lam_var - var_alt_per_pred)


for mem in (A["baseline_memory_mb"], 512):
    fixed_b = inst + ebs + ipv4 + A["ec2_sqs_poll_requests_month"] * P["sqs_standard_request"] \
        - A["sqs_idle_poll_requests_month"] * P["sqs_standard_request"]
    v = be_generic(mem, fixed_b, 0)
    be_rows.append({"pricing": "list price (no free tier)", "compared_with": "B EC2 t3.medium, public subnet",
                    "versus": f"Lambda {mem} MB", "break_even_predictions_per_month": round(v, -2),
                    "per_day": round(v / 30.4), "per_minute_avg": round(v / H / 60, 1)})
small = P["ec2_hourly"]["t3.small (2 vCPU, 2 GiB)"] * H + ebs + ipv4
v = be_generic(1024, small, 0)
be_rows.append({"pricing": "list price (no free tier)", "compared_with": "B EC2 t3.small (2 GiB), public subnet",
                "versus": "Lambda 1024 MB", "break_even_predictions_per_month": round(v, -2),
                "per_day": round(v / 30.4), "per_minute_avg": round(v / H / 60, 1)})
write_csv("break_even.csv", be_rows)

# ---------------------------------------------------------- 5. curve
curve = []
import math
for i in range(0, 81):
    n = int(round(10 ** (2 + i * 5 / 80)))  # 100 .. 10,000,000
    c = arch_costs(n)
    row = {"predictions_per_month": n}
    row.update({k: round(v, 4) for k, v in c.items()})
    curve.append(row)
write_csv("curve.csv", curve)

(OUT / "pricing_assumptions.json").write_text(json.dumps({"prices": P, "assumptions": A}, indent=2))
print("ok")
