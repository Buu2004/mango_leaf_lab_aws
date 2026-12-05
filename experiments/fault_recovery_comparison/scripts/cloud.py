"""AWS ownership, configuration, deployment and evidence queries for the comparison."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
PROFILE = "mango-fault-lab"
ACCOUNT = "236843345549"
REGION = "ap-southeast-2"
BASE = "mango-fr-phat"
PREFIX = "uploads/comparison/"
MODEL_KEY = "models/efficientnetb0-mango-diseases-weights.h5"
PIN = "sha256:9fb9611c95464694733a08913d3cd6e62826bfd5d370c0cb2bd3df474c2cf255"
BUCKET_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def now():
    return datetime.now(timezone.utc).isoformat()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        try:
            json.dump(value, handle, default=str, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(handle.name, path)
        finally:
            Path(handle.name).unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text())


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def delta(begin, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(begin)).total_seconds()


class AWS:
    def __init__(self):
        self.session = boto3.Session(profile_name=PROFILE, region_name=REGION)
        # In particular, do not retry a PutObject or Invoke automatically.
        self.config = Config(connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1})
        self.clients = {}

    def __call__(self, name):
        if name not in self.clients:
            self.clients[name] = self.session.client(name, config=self.config)
        return self.clients[name]

    def identity(self):
        require(self("sts").get_caller_identity()["Account"] == ACCOUNT, "Wrong AWS account; Sydney personal lab required")

    def table(self, name):
        return self.session.resource("dynamodb", config=self.config).Table(name)

    def stack(self, name, run=None, ready=True):
        stack = self("cloudformation").describe_stacks(StackName=name)["Stacks"][0]
        require(stack["StackId"].split(":")[3:5] == [REGION, ACCOUNT], "Stack owner or region mismatch")
        if run is not None:
            require({"Key": "ComparisonRun", "Value": run} in stack.get("Tags", []), "Stack is not owned by this run")
        if ready:
            require(stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}, f"{name}: {stack['StackStatus']}")
        return stack, {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}


def original(aws):
    aws.identity()
    _, outputs = aws.stack(BASE)
    client = aws("lambda")
    function = client.get_function(FunctionName=BASE + "-worker")
    cfg = function["Configuration"]
    image = function["Code"]["ResolvedImageUri"]
    require(image.startswith(f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/") and image.endswith("@" + PIN),
            "Previous worker digest drift")
    require((cfg["MemorySize"], cfg["Timeout"], cfg["Architectures"]) == (3008, 120, ["x86_64"]), "Baseline runtime drift")
    env=cfg["Environment"]["Variables"]
    require(env["MODEL_BUCKET"] == outputs["ModelBucketName"], "Baseline model bucket drift")
    require(env.get("MANGO_FAULT_TEST_ENABLED","0")=="0" and not cfg.get("VpcConfig",{}).get("VpcId"),
            "Original worker fault gate or network differs from the baseline snapshot")
    mappings = client.list_event_source_mappings(FunctionName=BASE + "-worker")["EventSourceMappings"]
    require(len(mappings) == 1, "Baseline mapping count drift")
    mapping = mappings[0]
    require((mapping["State"],mapping["BatchSize"],mapping.get("MaximumBatchingWindowInSeconds",0),
             mapping["ScalingConfig"]["MaximumConcurrency"],mapping["FunctionResponseTypes"]) ==
             ("Disabled",1,0,2,["ReportBatchItemFailures"]), "Baseline mapping differs from the saved disabled snapshot")
    queue = aws("sqs").get_queue_attributes(QueueUrl=outputs["UploadQueueUrl"],
                AttributeNames=["VisibilityTimeout", "RedrivePolicy", "QueueArn"])["Attributes"]
    require(queue["VisibilityTimeout"] == "720" and json.loads(queue["RedrivePolicy"])["maxReceiveCount"] == 5
            and queue["QueueArn"] == mapping["EventSourceArn"], "Baseline queue redrive or visibility drift")
    s3 = aws("s3")
    model = s3.head_object(Bucket=outputs["ModelBucketName"], Key=MODEL_KEY, ExpectedBucketOwner=ACCOUNT)
    history = REPO / "experiments/fault_recovery_native/evidence/baseline-before.json"
    if history.exists():
        reference = load(history)
        require(reference["modelETag"] == model["ETag"] and reference["modelSize"] == model["ContentLength"]
                and reference.get("modelVersion") == model.get("VersionId"), "Model differs from Phase 1")
    return {"image": image, "model_bucket": outputs["ModelBucketName"], "model_etag": model["ETag"],
            "model_size": model["ContentLength"], "model_version": model.get("VersionId"),
            "data_bucket": outputs["DataBucketName"], "queue": queue,
            "mapping": {k: mapping.get(k) for k in ("UUID","State","BatchSize","EventSourceArn",
                                                   "ScalingConfig","FunctionResponseTypes")}}


def cli(*args, stdin=None, capture=False):
    return subprocess.run(["aws", "--profile", PROFILE, "--region", REGION, *args], check=True,
                          stdin=stdin, text=True, capture_output=capture, env={**os.environ, "AWS_PAGER": ""})


def deploy(plan, aws, state_dir):
    """Invoked only by the user's explicit prepare command."""
    repo_stack = plan["stack"] + "-image"
    cli("cloudformation", "deploy", "--stack-name", repo_stack, "--template-file",
        str(REPO / "experiments/fault_recovery_native/image-repository.yaml"),
        "--no-fail-on-empty-changeset", "--tags", "ComparisonRun=" + plan["run"])
    _, repo = aws.stack(repo_stack, plan["run"])
    uri = repo["RepositoryUri"]
    registry = uri.split("/")[0]
    require(registry == f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com", "Image repository ownership mismatch")
    image_file = state_dir / "image.json"
    if image_file.exists():
        image = load(image_file)["image"]
        require(image.startswith(uri + "@"), "Checkpoint image does not belong to this repository")
    else:
        auth = ["aws", "--profile", PROFILE, "--region", REGION, "ecr", "get-login-password"]
        password = subprocess.check_output(auth)
        subprocess.run(["docker", "login", "--username", "AWS", "--password-stdin", registry],
                       input=password, check=True)
        with tempfile.TemporaryDirectory(prefix="mango-compare-build-") as context:
            target = Path(context)
            for source in (ROOT/"Dockerfile", ROOT/"scripts/worker.py",
                           REPO/"experiments/fault_recovery_native/native_handler.py"):
                shutil.copyfile(source, target/source.name)
            tag = plan["run"]
            existing = aws("ecr").list_images(repositoryName=repo["RepositoryName"])["imageIds"]
            if not any(item.get("imageTag") == tag for item in existing):
                subprocess.run(["docker","buildx","build","--platform","linux/amd64","--provenance=false","--sbom=false",
                                "--build-arg","BASELINE_IMAGE="+plan["baseline"]["image"],
                                "--tag",uri+":"+tag,"--push",context],check=True)
            detail = aws("ecr").describe_images(repositoryName=repo["RepositoryName"],
                                               imageIds=[{"imageTag": tag}])["imageDetails"][0]
            image = uri + "@" + detail["imageDigest"]
            dump(image_file, {"image": image})
    configure_stack(plan, image, True)


def configure_stack(plan, image, enabled):
    modes = {letter: {case["id"]: case["mode"] for case in plan["cases"] if case["architecture"] == letter}
             for letter in "AB"}
    cli("cloudformation","deploy","--stack-name",plan["stack"],"--template-file",str(ROOT/"stack.json"),
        "--capabilities","CAPABILITY_IAM","--no-fail-on-empty-changeset","--tags","ComparisonRun="+plan["run"],
        "--parameter-overrides","WorkerImage="+image,"ModelBucket="+plan["baseline"]["model_bucket"],
        "ModesA="+json.dumps(modes["A"],separators=(",",":")),"ModesB="+json.dumps(modes["B"],separators=(",",":")),
        "EnableTest="+str(int(enabled)))


def isolated(aws, plan, image, enabled=True):
    stack, resources = aws.stack(plan["stack"], plan["run"])
    snapshots = {"original": plan["baseline"], "stack_id": stack["StackId"], "outputs": resources}
    require(len(set(resources[k] for k in ("IntakeA","IntakeB","FailureBucket"))) == 3, "Bucket isolation failed")
    for letter in "AB":
        function = aws("lambda").get_function(FunctionName=resources["Worker"+letter])
        cfg = function["Configuration"]
        env = cfg["Environment"]["Variables"]
        expected_modes = {item["id"]: item["mode"] for item in plan["cases"] if item["architecture"] == letter}
        require((cfg["MemorySize"],cfg["Timeout"],cfg["Architectures"],function["Code"]["ResolvedImageUri"]) ==
                (3008,120,["x86_64"],image) and not cfg.get("VpcConfig",{}).get("VpcId"), "Isolated runtime drift")
        require((env["CMP_ARCH"],env["DATA_BUCKET"],env["PREDICTIONS_TABLE"],env["MODEL_BUCKET"],json.loads(env["CMP_MODES"])) ==
                (letter,resources["Intake"+letter],resources["Table"+letter],plan["baseline"]["model_bucket"],expected_modes),
                "Isolated worker environment drift")
        require(resources["Intake"+letter] == f"{plan['stack']}-{ACCOUNT}-{letter.lower()}" and
                resources["Worker"+letter] == plan["stack"] + "-" + letter.lower(), "Unexpected physical names")
        mappings = aws("lambda").list_event_source_mappings(FunctionName=resources["Worker"+letter])["EventSourceMappings"]
        notice = aws("s3").get_bucket_notification_configuration(Bucket=resources["Intake"+letter],ExpectedBucketOwner=ACCOUNT)
        notice.pop("ResponseMetadata", None)
        expected_kind = "LambdaFunction" if letter=="A" else "Queue"
        triggers = notice.get(expected_kind+"Configurations",[])
        if enabled:
            require(set(notice)=={expected_kind+"Configurations"} and len(triggers)==1
                    and triggers[0]["Events"]==["s3:ObjectCreated:*"]
                    and [(rule["Name"].lower(),rule["Value"]) for rule in triggers[0]["Filter"]["Key"]["FilterRules"]]
                        == [("prefix",PREFIX)], "Isolated notification drift")
        else:
            require(not notice,"A disabled stack still has an upload trigger")
        if letter=="A":
            require(not mappings,"Native function has an unexpected event source mapping")
            config = aws("lambda").get_function_event_invoke_config(FunctionName=resources["WorkerA"],Qualifier="$LATEST")
            dest = config["DestinationConfig"]
            require((config["MaximumRetryAttempts"],config["MaximumEventAgeInSeconds"])==(2,3600)
                    and dest.get("OnFailure",{}).get("Destination")=="arn:aws:s3:::"+resources["FailureBucket"]
                    and not dest.get("OnSuccess"),"Native retry configuration drift")
            if enabled:
                require(triggers[0]["LambdaFunctionArn"]==cfg["FunctionArn"],"Incorrect native notification target")
            snapshots["native_async"] = {k:v for k,v in config.items() if k!="ResponseMetadata"}
        else:
            require(len(mappings)==1,"Queue worker mapping drift")
            mapping=mappings[0]
            attributes=aws("sqs").get_queue_attributes(QueueUrl=resources["Queue"],
                       AttributeNames=["QueueArn","VisibilityTimeout","RedrivePolicy"])["Attributes"]
            dlq=aws("sqs").get_queue_attributes(QueueUrl=resources["DeadLetterQueue"],AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
            require((mapping["UUID"],mapping["State"],mapping["BatchSize"],mapping["ScalingConfig"]["MaximumConcurrency"],
                     mapping["FunctionResponseTypes"],mapping["EventSourceArn"]) ==
                    (resources["Mapping"],"Enabled" if enabled else "Disabled",1,2,["ReportBatchItemFailures"],attributes["QueueArn"]),
                    "Isolated queue mapping drift or transition")
            require(attributes["VisibilityTimeout"]=="720" and json.loads(attributes["RedrivePolicy"])==
                    {"deadLetterTargetArn":dlq,"maxReceiveCount":5},"Comparison queue visibility/redrive drift")
            if enabled:
                require(triggers[0]["QueueArn"]==attributes["QueueArn"],"Incorrect SQS notification target")
            snapshots["comparison_queue"] = attributes
            snapshots["comparison_mapping"] = mapping
        snapshots[letter] = {"image":image,"memory_mib":3008,"timeout_s":120,"notifications":notice,"lease_s":600}
    failure = aws("s3").get_bucket_notification_configuration(Bucket=resources["FailureBucket"],ExpectedBucketOwner=ACCOUNT)
    require(set(failure)=={"ResponseMetadata"},"Failure bucket must not trigger a function")
    return snapshots


def image_bytes(aws, baseline, image):
    if image:
        suffix = image.suffix.lower()
        data = image.read_bytes()
        source = image.name
    else:
        evidence = load(REPO/"lab-private/F1-a0e65fc0/final-record.json")
        key = evidence["Item"]["imageKey"]["S"]
        require(key.startswith("uploads/"),"Unexpected F1 object key")
        with aws("s3").get_object(Bucket=baseline["data_bucket"],Key=key,ExpectedBucketOwner=ACCOUNT)["Body"] as body:
            data = body.read(8*1024*1024+1)
        suffix, source = Path(key).suffix.lower(), "F1 S3 object"
    require(suffix in BUCKET_TYPES and 0 < len(data) <= 8*1024*1024, "Expected a JPG, PNG or WebP at most 8 MiB")
    meta={"source":source,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data),
          "suffix":".jpg" if suffix==".jpeg" else suffix,"content_type":BUCKET_TYPES[suffix]}
    return data,meta


def list_keys(aws, bucket, prefix=""):
    return [item["Key"] for page in aws("s3").get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix, ExpectedBucketOwner=ACCOUNT) for item in page.get("Contents",[])]


def head(aws, bucket, key):
    try:
        return aws("s3").head_object(Bucket=bucket,Key=key,ExpectedBucketOwner=ACCOUNT)
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"404","NoSuchKey","NotFound"}:
            raise
        return None
