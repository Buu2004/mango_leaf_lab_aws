# Generated lab configuration; no access keys or tokens.
export AWS_PROFILE=mango-fault-lab
export AWS_REGION=ap-southeast-2
export AWS_DEFAULT_REGION=ap-southeast-2
export MANGO_LAB_REGION=ap-southeast-2
export AWS_PAGER=''
export LAB=mango-fr-phat
export MAIN_STACK=mango-fr-phat
export BUILD_STACK=mango-fr-phat-build
export WORKER_STACK=mango-fr-phat-runtime
export WORKER_NAME=mango-fr-phat-worker
export ACCOUNT_ID=236843345549
export SOURCE_BUCKET=mango-fr-phat-source-236843345549-ap-southeast-2
export DATA_BUCKET=mango-fr-phat-data-236843345549-ap-southeast-2
export MODEL_BUCKET=mango-fr-phat-model-236843345549-ap-southeast-2
export TABLE_NAME=mango-fr-phat-predictions
export QUEUE_URL=https://sqs.ap-southeast-2.amazonaws.com/236843345549/mango-fr-phat-uploads
export QUEUE_ARN=arn:aws:sqs:ap-southeast-2:236843345549:mango-fr-phat-uploads
export DLQ_URL=https://sqs.ap-southeast-2.amazonaws.com/236843345549/mango-fr-phat-uploads-dlq
export API_URL=https://jntbc7x1p2.execute-api.ap-southeast-2.amazonaws.com
export WORKER_IMAGE=236843345549.dkr.ecr.ap-southeast-2.amazonaws.com/mango-fr-phat-worker@sha256:9fb9611c95464694733a08913d3cd6e62826bfd5d370c0cb2bd3df474c2cf255
export MAPPING_ID=7af3d387-0cd0-46df-8c94-3aefc85b4f96
export MANGO_RUNTIME_TEMPLATE=/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/infra/worker-runtime.yaml
export WEIGHTS_FILE=/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/model_mango_disease.h5

stack_output() {
  aws --profile "$AWS_PROFILE" --region "$AWS_REGION" cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}
deploy_worker() {
  aws --profile "$AWS_PROFILE" --region "$AWS_REGION" cloudformation deploy --template-file "$MANGO_RUNTIME_TEMPLATE" --stack-name "$WORKER_STACK" --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides WorkerFunctionName="$WORKER_NAME" WorkerImageUri="$WORKER_IMAGE" DataBucketName="$DATA_BUCKET" ModelBucketName="$MODEL_BUCKET" PredictionsTableName="$TABLE_NAME" UploadQueueArn="$QUEUE_ARN" FaultTestEnabled="$1" FaultTestPredictionIds="$2" FaultTestFailAttempts="$3"
}
