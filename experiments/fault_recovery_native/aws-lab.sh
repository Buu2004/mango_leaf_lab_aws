#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
scope=experiments/fault_recovery_native
local_state=lab-private/native-retry
profile=mango-fault-lab
region=ap-southeast-2
stack=mango-fr-phat-native
repo_stack=mango-fr-phat-native-image
export AWS_PAGER=''

aws_lab() {
  aws --profile "$profile" --region "$region" "$@"
}

stack_output() {
  aws_lab cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}

stack_status() {
  aws_lab cloudformation describe-stacks --stack-name "$1" \
    --query 'Stacks[0].StackStatus' --output text
}

show_cleanup() {
  local intake failure
  intake="$(stack_output "$stack" IntakeBucket)"
  failure="$(stack_output "$stack" FailureBucket)"
  aws_lab s3api get-bucket-notification-configuration --bucket "$intake"
  aws_lab lambda get-function-configuration --function-name "$stack" \
    --query 'Environment.Variables.NATIVE_FAULT_ENABLED'
  printf 'Isolated intake bucket: %s\nIsolated failure bucket: %s\n' "$intake" "$failure"
}

action="${1:-}"
case "$action" in
  deploy|disable) ;;
  *) printf 'Usage: bash %s deploy|disable\n' "$0" >&2; exit 2 ;;
esac

baseline_json="$(.venv/bin/python "$scope/lab.py" preflight)"
model="$(jq -er .modelBucket <<< "$baseline_json")"
baseline_image="$(jq -er .baselineImage <<< "$baseline_json")"
case_ids="$(jq -er '.ids | [.A0,.A1,.A2,.A3] | join(",")' "$local_state/plan.json")"

if [[ "$action" == deploy ]]; then
  if compgen -G "$scope/evidence/A*/submission.json" >/dev/null; then
    printf 'A measured case exists. Preserve the running configuration.\n' >&2
    exit 1
  fi
  docker info --format '{{.ServerVersion}}' >/dev/null
  aws_lab cloudformation deploy --template-file "$scope/image-repository.yaml" \
    --stack-name "$repo_stack" --no-fail-on-empty-changeset
  repo_uri="$(stack_output "$repo_stack" RepositoryUri)"
  repo_name="$(stack_output "$repo_stack" RepositoryName)"
  [[ -n "$repo_uri" && "$repo_uri" != None && -n "$repo_name" && "$repo_name" != None ]]
  registry="${repo_uri%%/*}"
  [[ "$registry" == "${baseline_image%%/*}" ]]
  aws_lab ecr get-login-password | docker login --username AWS --password-stdin "$registry"
  tag="native-$(date -u +%Y%m%dT%H%M%SZ)"
  docker buildx build --platform linux/amd64 --provenance=false --sbom=false \
    --build-arg "BASELINE_IMAGE=$baseline_image" --tag "$repo_uri:$tag" --push "$scope"
  digest="$(aws_lab ecr describe-images --repository-name "$repo_name" --image-ids "imageTag=$tag" \
    --query 'imageDetails[0].imageDigest' --output text)"
  [[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
  worker_image="$repo_uri@$digest"
  test_enabled=1
else
  [[ "$(stack_status "$stack")" =~ ^(CREATE_COMPLETE|UPDATE_COMPLETE)$ ]]
  worker_image="$(aws_lab lambda get-function --function-name "$stack" --query 'Code.ResolvedImageUri' --output text)"
  test_enabled=0
fi

.venv/bin/python "$scope/lab.py" preflight >/dev/null
aws_lab cloudformation deploy --template-file "$scope/stack.yaml" --stack-name "$stack" \
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
  --parameter-overrides WorkerImage="$worker_image" ModelBucket="$model" CaseIds="$case_ids" EnableTest="$test_enabled"

if [[ "$action" == disable ]]; then
  show_cleanup | tee "$scope/evidence/shutdown.txt"
  .venv/bin/python "$scope/lab.py" preflight > "$scope/evidence/baseline-after-check.json"
fi
