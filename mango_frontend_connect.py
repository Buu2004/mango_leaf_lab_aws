#!/usr/bin/env python3
"""Safely add CloudFront origin to existing Mango Leaf Lab Cognito, API and S3 CORS.

Dry run by default. --apply performs live AWS changes after backups.
This is a deployment utility: mirror changes into your main SAM/CF template later.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

BASE_API = "4qftc0a3q4"
CLIENT_ID = "3vbseqmofpo7pba78g285ak1d8"
REGION = "ap-southeast-2"
MAIN_STACK = "mango-leaf-lab"
FRONT_STACK = "mango-leaf-lab-frontend-hosting"


def merged(original, extras):
    return list(dict.fromkeys([*(original or []), *extras]))


def stack_resources(cf, stack):
    out = []
    paginator = cf.get_paginator("list_stack_resources")
    for p in paginator.paginate(StackName=stack):
        out.extend(p["StackResourceSummaries"])
    return out


def by_type(resources, kind):
    return [x["PhysicalResourceId"] for x in resources
            if x["ResourceType"] == kind and "PhysicalResourceId" in x]


def optional_cors(s3, bucket):
    try:
        return s3.get_bucket_cors(Bucket=bucket).get("CORSRules", [])
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchCORSConfiguration":
            return []
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Execute verified configuration updates")
    parser.add_argument("--profile", default="mango-leaf-lab")
    parser.add_argument("--region", default=REGION)
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    cf = session.client("cloudformation")
    cognito = session.client("cognito-idp")
    api = session.client("apigatewayv2")
    s3 = session.client("s3")

    front_stack = cf.describe_stacks(StackName=FRONT_STACK)["Stacks"][0]
    if front_stack["StackStatus"] != "CREATE_COMPLETE":
        raise RuntimeError("Hosting stack is not CREATE_COMPLETE")
    outputs = {x["OutputKey"]: x["OutputValue"] for x in front_stack.get("Outputs", [])}
    site = outputs["SiteURL"].rstrip("/")
    callback = outputs["CallbackURL"]
    if site != "https://d15q1s5d81kerr.cloudfront.net" or callback != site + "/callback/index.html":
        raise RuntimeError("Unexpected hosting site/callback; refusing to edit auth configuration")

    resources = stack_resources(cf, MAIN_STACK)
    pools = by_type(resources, "AWS::Cognito::UserPool")
    api_ids = by_type(resources, "AWS::ApiGatewayV2::Api")
    data_buckets = [x["PhysicalResourceId"] for x in resources if x["LogicalResourceId"] == "DataBucket"]
    web_buckets = [x["PhysicalResourceId"] for x in resources if x["LogicalResourceId"] == "WebsiteBucket"]
    if len(pools) != 1 or BASE_API not in api_ids or len(data_buckets) != 1 or len(web_buckets) != 1:
        raise RuntimeError("Unexpected main stack resource IDs: pool/API/data/website. Review CloudFormation first")
    if web_buckets[0] != "mango-leaf-lab-website-367869362938-ap-southeast-2":
        raise RuntimeError("Unexpected website bucket")
    pool_id, data_bucket = pools[0], data_buckets[0]
    old_client = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=CLIENT_ID)["UserPoolClient"]
    if old_client.get("ClientSecret"):
        raise RuntimeError("Client has a secret; do not expose this as a public SPA client")
    shape = cognito.meta.service_model.operation_model("UpdateUserPoolClient").input_shape
    allowed = set(shape.members)
    update_client = {k: v for k, v in old_client.items() if k in allowed}
    update_client["UserPoolId"] = pool_id
    update_client["ClientId"] = CLIENT_ID
    update_client["CallbackURLs"] = merged(old_client.get("CallbackURLs"), [callback])
    update_client["LogoutURLs"] = merged(old_client.get("LogoutURLs"), [site + "/"])
    if not update_client.get("AllowedOAuthFlowsUserPoolClient") or "code" not in update_client.get("AllowedOAuthFlows", []):
        raise RuntimeError("The existing client is not enabled for OAuth authorization code flow")

    old_api = api.get_api(ApiId=BASE_API)
    old_api_cors = old_api.get("CorsConfiguration") or {}
    new_api_cors = {k: v for k, v in old_api_cors.items() if k in {"AllowOrigins", "AllowMethods", "AllowHeaders", "ExposeHeaders", "MaxAge", "AllowCredentials"}}
    new_api_cors["AllowOrigins"] = merged(old_api_cors.get("AllowOrigins"), [site])
    new_api_cors["AllowMethods"] = merged(old_api_cors.get("AllowMethods"), ["GET", "POST", "OPTIONS"])
    new_api_cors["AllowHeaders"] = merged(old_api_cors.get("AllowHeaders"), ["authorization", "content-type"])

    old_s3_cors = optional_cors(s3, data_bucket)
    new_s3_cors = [dict(r) for r in old_s3_cors]
    if not any(site in rule.get("AllowedOrigins", []) and "POST" in rule.get("AllowedMethods", []) for rule in new_s3_cors):
        new_s3_cors.append({"AllowedOrigins": [site], "AllowedMethods": ["POST"], "AllowedHeaders": ["*"], "MaxAgeSeconds": 300})

    print("Site:           ", site)
    print("Cognito pool:   ", pool_id)
    print("Cognito client: ", CLIENT_ID)
    print("API:            ", BASE_API)
    print("S3 data bucket: ", data_bucket)
    print("Cognito callbacks:", update_client["CallbackURLs"])
    print("Cognito logout URLs:", update_client["LogoutURLs"])
    print("API allowed origins:", new_api_cors["AllowOrigins"])
    print("S3 CORS rules:", len(old_s3_cors), "->", len(new_s3_cors))

    # No credentials, tokens, or user data in these backups.
    backup = {
        "CognitoClientBefore": {k: v for k, v in old_client.items() if k != "ClientSecret"},
        "ApiCorsBefore": old_api_cors,
        "DataBucketCorsBefore": old_s3_cors,
        "Site": site,
        "DataBucket": data_bucket,
        "UserPoolId": pool_id,
        "ClientId": CLIENT_ID,
        "ApiId": BASE_API,
    }
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = Path.home() / "mango-leaf-lab-aws-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / ("frontend-aws-backup-" + ts + ".json")
    backup_path.write_text(json.dumps(backup, indent=2, default=str), encoding="utf-8")
    print("Backup saved:   ", backup_path.resolve())

    allowed_scopes = old_client.get("AllowedOAuthScopes", [])
    effective_scopes = [s for s in ("openid", "email", "profile") if s in allowed_scopes]
    if "openid" not in effective_scopes:
        raise RuntimeError("Cognito app client must allow the openid scope")
    print("Frontend OAuth scopes:", " ".join(effective_scopes))
    site_dir = Path("mango-leaf-lab-scientific-frontend-configured") / "mango-leaf-lab-scientific-frontend-configured"
    if not site_dir.is_dir():
        site_dir = Path("mango-leaf-lab-scientific-frontend-configured")
    cfg_path = site_dir / "config.js"
    if not cfg_path.is_file():
        raise RuntimeError("Frontend config.js not found; run from D:\\mango_leaf_lab_aws")

    if not args.apply:
        print("DRY RUN ONLY — to apply, run: python mango_frontend_connect.py --apply")
        return

    if update_client["CallbackURLs"] != old_client.get("CallbackURLs", []) or update_client["LogoutURLs"] != old_client.get("LogoutURLs", []):
        cognito.update_user_pool_client(**update_client)
        print("UPDATED Cognito app client")
    else:
        print("UNCHANGED Cognito app client")
    if new_api_cors != old_api_cors:
        api.update_api(ApiId=BASE_API, CorsConfiguration=new_api_cors)
        print("UPDATED API Gateway CORS")
    else:
        print("UNCHANGED API Gateway CORS")
    if new_s3_cors != old_s3_cors:
        s3.put_bucket_cors(Bucket=data_bucket, CORSConfiguration={"CORSRules": new_s3_cors})
        print("UPDATED data S3 CORS")
    else:
        print("UNCHANGED data S3 CORS")

    verify_client = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=CLIENT_ID)["UserPoolClient"]
    verify_api = api.get_api(ApiId=BASE_API)
    verify_rules = optional_cors(s3, data_bucket)
    if callback not in verify_client.get("CallbackURLs", []) or site not in verify_api.get("CorsConfiguration", {}).get("AllowOrigins", []) or not any(site in r.get("AllowedOrigins", []) and "POST" in r.get("AllowedMethods", []) for r in verify_rules):
        raise RuntimeError("Configuration changed, but verification failed. Inspect AWS resources")
    print("PASS: Cognito redirect, API CORS and S3 POST CORS verified")
    cfg_text = cfg_path.read_text(encoding="utf-8")
    import re
    pattern = r'(scope:\s*["\'])([^"\']+)(["\'])'
    if not re.search(pattern, cfg_text):
        raise RuntimeError("Cannot locate OAuth scope in frontend config.js")
    cfg_new = re.sub(pattern, lambda m: m.group(1) + " ".join(effective_scopes) + m.group(3), cfg_text, count=1)
    if cfg_text != cfg_new:
        cfg_path.write_text(cfg_new, encoding="utf-8")
        print("UPDATED local config.js scopes to match Cognito client")
    else:
        print("UNCHANGED local config.js scopes")
    print("Reminder: mirror these modifications into template.yaml to prevent CloudFormation drift")


if __name__ == "__main__":
    main()
