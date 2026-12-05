"""Deploy the baseline worker using saved image + stack outputs, without shell state.

Uses AWS CLI, not boto3. Does not enable SQS processing or inject faults.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
IMAGE_PATTERN = re.compile(
    r"(?P<account>\d{12})\.dkr\.ecr\.(?P<region>[a-z0-9-]+)\.amazonaws\.com/"
    r"(?P<repository>[a-z0-9][a-z0-9._/-]*)@(?P<digest>sha256:[0-9a-f]{64})"
)


class LabError(Exception):
    pass


class Aws:
    def __init__(self, profile, region):
        self.prefix = ["aws", "--profile", profile, "--region", region]
        self.environment = dict(os.environ, AWS_PAGER="")
        # Explicit profile should not be shadowed by credentials from another shell session.
        for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                    "AWS_SECURITY_TOKEN", "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_ROLE_ARN",
                    "AWS_ROLE_SESSION_NAME"):
            self.environment.pop(key, None)

    def run(self, *args):
        result = subprocess.run(self.prefix + list(args), env=self.environment,
                                capture_output=True, text=True)
        if result.returncode:
            raise LabError(result.stderr.strip() or result.stdout.strip())
        return json.loads(result.stdout) if result.stdout.strip() else {}

    def outputs(self, stack, optional=False):
        try:
            result = self.run("cloudformation", "describe-stacks", "--stack-name", stack,
                              "--output", "json")
        except LabError as error:
            if optional and "does not exist" in str(error) and "ValidationError" in str(error):
                return None
            raise
        stack_info = result["Stacks"][0]
        if stack_info["StackStatus"] not in ("CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"):
            raise LabError(f"Stack {stack}: {stack_info['StackStatus']}. Check its Events before deploying.")
        return {item["OutputKey"]: item["OutputValue"] for item in stack_info.get("Outputs", [])}

    def deploy(self, *args):
        # Stream stack deployment output; do not continue when deployment fails.
        subprocess.run(self.prefix + list(args), env=self.environment, check=True)


def required(outputs, key):
    value = outputs.get(key)
    if not value or value == "None":
        raise LabError(f"Missing stack output: {key}")
    return value


def write_environment(values):
    path = ROOT / "lab-private/runtime-env.sh"
    lines = ["# Generated lab configuration; no access keys or tokens."]
    lines.extend(f"export {key}={shlex.quote(str(value))}" for key, value in values.items())
    lines.append('''
stack_output() {
  aws --profile "$AWS_PROFILE" --region "$AWS_REGION" cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}
deploy_worker() {
  aws --profile "$AWS_PROFILE" --region "$AWS_REGION" cloudformation deploy --template-file "$MANGO_RUNTIME_TEMPLATE" --stack-name "$WORKER_STACK" --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides WorkerFunctionName="$WORKER_NAME" WorkerImageUri="$WORKER_IMAGE" DataBucketName="$DATA_BUCKET" ModelBucketName="$MODEL_BUCKET" PredictionsTableName="$TABLE_NAME" UploadQueueArn="$QUEUE_ARN" FaultTestEnabled="$1" FaultTestPredictionIds="$2" FaultTestFailAttempts="$3"
}
''')
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(lines))
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="mango-fault-lab")
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--lab", default="mango-fr-phat")
    parser.add_argument("--dry-run", action="store_true", help="Read AWS configuration; do not deploy")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", args.lab):
        raise LabError("Invalid lab name")

    image_path = ROOT / "lab-private/worker-image.txt"
    if not image_path.is_file():
        raise LabError(f"Missing {image_path}. Complete image push/digest step first.")
    image = image_path.read_text().strip()
    match = IMAGE_PATTERN.fullmatch(image)
    if not match:
        raise LabError("worker-image.txt must contain one ECR image URI with a full sha256 digest, not None.")

    aws = Aws(args.profile, args.region)
    account = aws.run("sts", "get-caller-identity", "--output", "json")["Account"]
    worker = f"{args.lab}-worker"
    if (match["account"], match["region"], match["repository"]) != (account, args.region, worker):
        raise LabError("Image account/region/repository does not match the signed-in lab. No deployment made.")
    outputs = aws.outputs(args.lab)
    data = required(outputs, "DataBucketName")
    model = required(outputs, "ModelBucketName")
    table = required(outputs, "PredictionsTableName")
    queue = required(outputs, "UploadQueueUrl")
    dlq = required(outputs, "UploadDeadLetterQueueUrl")
    api = required(outputs, "ApiBaseUrl")
    queue_arn = aws.run("sqs", "get-queue-attributes", "--queue-url", queue,
                        "--attribute-names", "QueueArn", "--output", "json")["Attributes"]["QueueArn"]
    aws.run("ecr", "describe-images", "--repository-name", worker, "--image-ids",
            f"imageDigest={match['digest']}", "--output", "json")
    aws.run("s3api", "head-object", "--bucket", model, "--key",
            "models/efficientnetb0-mango-diseases-weights.h5", "--output", "json")
    runtime = f"{args.lab}-runtime"
    existing = aws.outputs(runtime, optional=True)
    if existing and existing.get("WorkerQueueMappingId"):
        state = aws.run("lambda", "get-event-source-mapping", "--uuid",
                        existing["WorkerQueueMappingId"], "--output", "json")["State"]
        if state != "Disabled":
            raise LabError(f"Existing mapping is {state}. Disable it and wait for in-flight work to finish first.")

    print(f"Account: {account}\nRegion: {args.region}\nWorker: {worker}\nImage: {image}", flush=True)
    print("Baseline: fault=0, mapping=Disabled, memory=3008, timeout=120", flush=True)
    if args.dry_run:
        print("DRY RUN: configuration checks passed; no deployment made.")
        return

    template = str(ROOT / "infra/worker-runtime.yaml")
    aws.deploy("cloudformation", "deploy", "--template-file", template,
               "--stack-name", runtime, "--capabilities", "CAPABILITY_IAM",
               "--no-fail-on-empty-changeset", "--parameter-overrides",
               f"WorkerFunctionName={worker}", f"WorkerImageUri={image}",
               f"DataBucketName={data}", f"ModelBucketName={model}",
               f"PredictionsTableName={table}", f"UploadQueueArn={queue_arn}",
               "FaultTestEnabled=0", "FaultTestPredictionIds=", "FaultTestFailAttempts=0")
    mapping = required(aws.outputs(runtime), "WorkerQueueMappingId")
    aws.run("lambda", "wait", "function-active-v2", "--function-name", worker)
    state = aws.run("lambda", "get-event-source-mapping", "--uuid", mapping, "--output", "json")
    if state["State"] != "Disabled":
        raise LabError(f"Deployment completed but mapping is {state['State']}; check it before proceeding.")
    values = dict(AWS_PROFILE=args.profile, AWS_REGION=args.region, AWS_DEFAULT_REGION=args.region,
                  MANGO_LAB_REGION=args.region, AWS_PAGER="", LAB=args.lab, MAIN_STACK=args.lab,
                  BUILD_STACK=f"{args.lab}-build", WORKER_STACK=runtime, WORKER_NAME=worker,
                  ACCOUNT_ID=account, SOURCE_BUCKET=f"{args.lab}-source-{account}-{args.region}",
                  DATA_BUCKET=data, MODEL_BUCKET=model, TABLE_NAME=table, QUEUE_URL=queue,
                  QUEUE_ARN=queue_arn, DLQ_URL=dlq, API_URL=api, WORKER_IMAGE=image,
                  MAPPING_ID=mapping, MANGO_RUNTIME_TEMPLATE=template,
                  WEIGHTS_FILE=str(ROOT / "model_mango_disease.h5"))
    path = write_environment(values)
    print(json.dumps({key: state.get(key) for key in (
        "State", "BatchSize", "FunctionResponseTypes", "ScalingConfig")}, indent=2))
    print(f"PASS: baseline worker deployed; processing remains disabled.\nNext: source {shlex.quote(str(path))}")


if __name__ == "__main__":
    try:
        main()
    except (LabError, subprocess.CalledProcessError, FileNotFoundError, KeyError,
            json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        print("For expired sessions: aws login --profile mango-fault-browser", file=sys.stderr)
        raise SystemExit(1)
