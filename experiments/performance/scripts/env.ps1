# Set up a PowerShell session for the performance experiment.
#
# Usage, from the scripts folder (note the leading dot and space):
#     . .\env.ps1
# If PowerShell refuses to run scripts, first run:
#     Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
#
# No secrets here: the access key stays in ~/.aws, created by `aws configure`.

$cli = "C:\Program Files\Amazon\AWSCLIV2"
if ((Test-Path $cli) -and -not (($env:Path -split ";") -contains $cli)) {
    $env:Path += ";$cli"
}

$env:AWS_PROFILE = "mango-leaf-lab"
$env:AWS_DEFAULT_REGION = "ap-southeast-2"

$venv = Join-Path $PSScriptRoot ".venv\Scripts\Activate.ps1"
if (Test-Path $venv) { . $venv } else { Write-Warning "No .venv found in $PSScriptRoot" }

$global:ACCOUNT = aws sts get-caller-identity --query Account --output text
if (-not $ACCOUNT) { Write-Warning "AWS credentials not working (aws sts get-caller-identity failed)"; return }
$global:ARTIFACTS = "mango-leaf-lab-artifacts-$ACCOUNT-ap-southeast-2"
$global:MAP = aws lambda list-event-source-mappings --function-name mango-leaf-lab-worker --query "EventSourceMappings[0].UUID" --output text
$resolved = aws lambda get-function --function-name mango-leaf-lab-worker --query "Code.ResolvedImageUri" --output text
$global:DIGEST = ($resolved -split "@")[-1]
$state = aws lambda get-event-source-mapping --uuid $MAP --query State --output text
$memory = aws lambda get-function-configuration --function-name mango-leaf-lab-worker --query MemorySize --output text

Write-Host "Account  : $ACCOUNT"
Write-Host "Digest   : $DIGEST"
Write-Host "Worker   : $memory MB, SQS mapping $state"
