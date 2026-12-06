# Phase 2 — Comparative Fault Recovery Validation

The runner has been validated offline. No Phase 2 resources were deployed and no cloud predictions were submitted during implementation. REPORT.md and the initial figures indicate that measurements are unavailable. The Phase 1 artifacts remain in their original directories.

## Audit and implementation

- Option B's baseline comes from experiments/fault_recovery/results/baseline_verification.json and the F1/F2 evidence. The pinned x86_64 container digest is the one used in those runs. The SQS entry point reuses the baseline DynamoDB claim, completion, failure and model methods. SQS receive count controls the one-shot fault; S3 sequencer, queue message ID and Lambda request ID are logged.
- Option A reuses the conditional claim, failure handler, atomic attempt tracking and native request/sequence binding from experiments/fault_recovery_native/native_handler.py. The Phase 1 on-failure bucket grant is scoped to an isolated bucket and the account. The Phase 2 template carries over that configuration.
- The 600-second lease protects mutable predictions in both paths. An ordinary caught exception releases the lease. A real Lambda timeout cannot run that code. Phase 2 records the timeout REPORT, same-request retry and lease decision. When the existing native implementation acknowledges an active lease, the experiment observes through lease expiry before describing a stranded DynamoDB prediction. It does not change the lease or artificially cause another retry.
- The original duplicate event is copied from the real S3 invocation. The runner submits two labelled synthetic replays of that identity, first while the initial processing lease is held and then after completion. It checks a terminal result fingerprint and one matching DynamoDB record. A cold replay can arrive too late for overlap, so the report can show **DUPLICATE_NO_OVERLAP**. Current production duplicate frequency cannot be inferred.
- Phase 2 uses one independently tagged runtime stack and one independently tagged image stack in the personal Sydney account. Each option has its own ingress bucket, worker, table and log group. The native failure bucket and SQS queues do not forward into the original lab. The original workers, queue mapping and H5 bucket remain read-only.

## Planned cloud footprint

| Resource | Planned usage |
|---|---|
| Lambda and CloudWatch | 2 isolated workers, 2 log groups, up to 28 measured worker executions and up to 2 infrastructure S3 TestEvents |
| Compute planning envelope | 30 × 120 s × 3,008/1,024 = 10,575 GB-s, excluding unassigned init billing. Actual matched REPORT durations can be much lower |
| Inputs | 14 unique predictions and object uploads, one frozen image. Two extra asynchronous replay invocations for one ID. Maximum 112 MiB of uploaded inputs if the image reaches the 8 MiB limit |
| Persistence | 2 on-demand DynamoDB tables, 2 S3 input buckets, 1 failure bucket, 1 Standard SQS queue and 1 DLQ |
| Deployment | 1 isolated ECR repository/image, 2 roles and two CloudFormation stacks. Reuse the existing H5 and source image |
| Observation | Up to two single-fault predictions per architecture at once. Global observation window 85 minutes; nominal three SQS waves can take about 36 minutes before other phases. Approximate envelope under 2,000 logging/STS/queue reads and 1,500 DynamoDB reads for an uninterrupted run |

Budget figures are usage estimates. SQS poll activity, storage, logging, Lambda initialization and real retry behavior affect observed usage. This experiment does not attribute AWS account charges or credit coverage. The preflight prints this inventory before the operator deploys anything.

## Operator commands

These commands run from the comparison directory. The Python worker uses the repository .venv with boto3. The plots use python3 with Matplotlib. Set CMP_PLOT_PYTHON to another interpreter if needed. Open Docker Desktop for prepare. The runner does not need Docker after deployment.

```zsh
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/experiments/fault_recovery_comparison
./run.sh dry-run
./run.sh preflight
```

Preflight reads AWS and verifies the account, Region, historical digest, runtime settings, model object and original mapping/queue configuration. It rejects drift relevant to the comparison. If the AWS session expired, renew the browser profile interactively in your terminal, then rerun preflight.

```zsh
aws login --profile mango-fault-browser --region ap-southeast-2
./run.sh preflight
```

After reviewing the resource inventory and preflight, **prepare** manually deploys the isolated stacks and verifies them. It first freezes the F1 S3 image locally if the object still exists. Use the alternate command with a local image if the F1 upload expired. Run one of the two prepare commands.

```zsh
./run.sh prepare
# Alternative when reusing a local image
./run.sh prepare --image /absolute/path/to/test-image.jpg
```

Start is the only normal command that begins submitting cases. The optional caffeinate wrapper blocks idle sleep while the detached process runs.

```zsh
./run.sh start --caffeinate
./run.sh status
./run.sh logs --tail 60
```

On another platform or without idle-sleep prevention, use `./run.sh start`. Closing the terminal is safe after start returns. The runner uses a separate process session and locks one local run directory. Closing the Mac lid, system sleep, shutdown or terminating the process can interrupt local orchestration. AWS will continue processing accepted uploads. For operation that must survive Mac shutdown, move orchestration to a persistent, authorized host with the same run files and credentials; avoid running both copies.

### Pause and resume

```zsh
./run.sh pause
./run.sh status
./run.sh logs
# Renew authentication only if status indicates an authentication problem.
aws login --profile mango-fault-browser --region ap-southeast-2
./run.sh resume --caffeinate
```

Pause stops new submissions at the next check and lets any in-progress AWS call finish. In-flight AWS retries continue. Wait for the status lock to show idle before resuming. A restart rechecks isolated configuration and polls evidence. If an S3 upload intent exists, resume verifies the object metadata and DynamoDB record. An uncertain upload or synthetic invoke is never issued again. If no evidence can resolve the intent, the runner pauses or completes as incomplete and retains the original UUID. Observation deadlines are wall-clock windows so long pauses can exhaust the budget. The global time limit allows a final read on resume and prevents fresh submissions after expiry.

If a window ended with `INCOMPLETE` solely because the global observation deadline was reached, open a new observation window explicitly.

```zsh
./run.sh resume --new-window --caffeinate
```

The new window retains the run ID, original log collection start, and verified results. Before scheduling untouched cases it verifies the existing lab configuration and checks those case IDs and object keys against AWS. It stops if any case has an unresolved submission or if an allegedly unsubmitted case already exists. No new stacks or predictions outside the manifest are created by this command.

The manifest records all IDs before work starts. runtime/checkpoint.json stores action intents, facts observed so far and run state. runtime/progress.json lists the current phase, latest status, latest attempt, pending cases, elapsed time and authentication status. runtime/runner.pid is present while the detached worker holds its lock. Standard output and standard error go to runtime/runner.log and runtime/error.log.

### Report and cleanup

The English report and figures are rendered when the runner exits. When the lock is idle they can also be regenerated locally.

```zsh
./run.sh report
./run.sh status
./run.sh cleanup
```

Cleanup is explicit. It requires all cases and evidence to be verified, including a valid negative hard-timeout finding when observed. It disables only the isolated triggers, verifies empty SQS source/DLQ and expected bucket contents, deletes only the tagged stacks by full stack ID, and checks the original mapping and model afterward. Local evidence remains. Incomplete, blocked, unexpected and partially deployed runs use rollback/README.md.

## Metrics and evidence

results/raw_results.csv includes all planned cases and their actual stage. results/invocations.csv records each correlated execution and aggregate usage is in results/aggregated_results.csv. results/architecture_comparison.csv includes median difference, speedup and reduction when both sides have data. Each full raw run writes to evidence/<run-id> with CloudWatch, DynamoDB and failure evidence. The report derives success metrics from measured logs; historical smoke data and estimated resources are always shown separately.

No physical Availability Zone failover, production load testing or frontend cutover is in scope. A 180-second E2E comparison is against the existing approximate frontend polling window, with S3 event to DynamoDB completion as the observed interval.
