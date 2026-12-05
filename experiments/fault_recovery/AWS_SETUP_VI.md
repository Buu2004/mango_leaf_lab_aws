# Dựng lab trên AWS cá nhân từ đầu để test fault recovery

Tài liệu dành cho macOS (zsh/bash), chạy lệnh tại thư mục gốc `mango_leaf_lab_aws`.
Được viết sau khi kiểm tra source local ngày 24/11/2026; cập nhật file model người dùng cung cấp ngày 28/11/2026. Đây là hướng dẫn triển khai;
chưa có tài nguyên AWS nào được tạo và chưa có kết quả live experiment trong tài liệu này.

Mục tiêu: tự host website HTTPS, đăng nhập, upload ảnh, chạy inference và đo retry/DLQ.
Không cần EC2, VPS, domain riêng hoặc Docker trên máy Mac. Backend chạy serverless;
container TensorFlow được build trên CodeBuild. Toàn bộ lab được dựng trong account AWS cá nhân của bạn.
Các lệnh bên dưới dùng namespace riêng `mango-fr-phat`.

**Bắt đầu với file model đã có:** đọc [checklist thao tác](BAT_DAU_TU_DAY_VI.md), rồi thực hiện lần lượt các mục 2–11 bên dưới.
Đường dẫn model ở mục 5 đã được điền đúng file bạn cung cấp; không cần lấy lại weights hay đổi tên file local.

## 1. Kết quả kiểm tra repo và những gì đã chuẩn bị

| Thành phần | Kết quả / xử lý |
|---|---|
| `template.yaml` | Đã có S3 data/model/website, Cognito, HTTP API, API Lambda, DynamoDB, SQS + DLQ. Thêm tham số origin/callback để deploy frontend mới bằng CloudFormation. |
| `infra/worker-build.yaml` | Có ECR + CodeBuild; thêm tham số tên repository và tag để dựng lab riêng. |
| `buildspec.yml` | Đã hỗ trợ tag thử nghiệm; thêm kiểm tra import worker trước push. |
| `infra/worker-runtime.yaml` | Thêm tham số tên worker và cấu hình fault test; mapping vẫn mặc định tắt. |
| `backend/worker/handler.py` | Thêm injection sau claim, trong `try`, mặc định tắt; allowlist chính xác prediction ID, quyết định theo receive count; log UTC và số lần nhận. |
| `website/` | Frontend hiện tại; config gốc trỏ về AWS của nhóm. Script tạo bản cấu hình riêng trong `lab-private/website/`. |
| `frontend/` | Bản frontend cũ; không dùng cho hướng dẫn này. |
| Model H5 | Đã có local `model_mango_disease.h5` do người dùng cung cấp, được Git ignore. Đã kiểm tra cấu trúc weights và head 8 lớp; vẫn cần F0 xác nhận runtime/load/inference thật. |
| Helpers cũ | `mango_frontend_connect.py`, `scripts/test_batch.py`, `scripts/reconcile_uploads.py` có giả định/tên tài nguyên cũ; không chạy chúng cho lab mới. |

Các giá trị mặc định về tên cũ được giữ để tương thích; **truyền tên lab cá nhân như bên dưới**.

## 2. Bạn cần chuẩn bị trên AWS và máy Mac

**Thực hiện trước: [Tạo identity và đăng nhập AWS — từng thao tác](AWS_IDENTITY_TUNG_BUOC_VI.md).**
Tài liệu này chỉ rõ menu, nút, tên user/group, policy, MFA, CLI và budget theo giao diện account của bạn.
Qua ảnh menu bạn gửi, account hiện tại thuộc **nhánh A — Projects mới**. Làm nhánh A và bỏ nhánh B.

| Tình huống | Phần hướng dẫn identity cần làm |
|---|---|
| AWS Settings/Projects mới | Nhánh A: dùng identity chủ project của bạn, bật MFA và đăng nhập CLI. |
| AWS account truyền thống cá nhân | Nhánh B: bootstrap root/MFA, tạo group/user admin cho lab riêng, đăng nhập bằng user đó. |

Hai nhánh A/B đều dùng `aws login` qua browser với temporary credentials.
Profile dùng tiếp trong tài liệu này vẫn là `mango-fault-lab`. Không tạo access key root.
Hoàn thành kiểm tra STS/account ID và budget trong tài liệu identity trước khi sang mục 3.

Quyền deploy cần CloudFormation/SAM, IAM (gồm tạo/pass roles), S3, SQS, DynamoDB, Cognito,
API Gateway v2, Lambda, ECR, CodeBuild, CloudFront và CloudWatch Logs.

Model đã có ở `/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/model_mango_disease.h5`.
Chuẩn bị thêm ảnh JPG/PNG/WebP nhỏ hơn 5 MiB, ghi nguồn/hash;
xác nhận thứ tự nhãn và preprocessing với người train như checklist.
Đọc [ước tính chi phí](COST_ESTIMATE_VI.md) để kiểm tra credit và ngân sách; không mặc định lab hoàn toàn miễn phí.

## 3. Khởi tạo biến và kiểm tra local

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
git status --short
# Chỉ chạy nếu bạn chưa ở branch làm experiment:
git switch -c experiment/fault-recovery-aws-lab

export AWS_PROFILE=mango-fault-lab
export AWS_REGION="${MANGO_LAB_REGION:-ap-southeast-2}"
export AWS_DEFAULT_REGION="$AWS_REGION"
export AWS_PAGER=""
export LAB=mango-fr-phat
export MAIN_STACK="$LAB"
export BUILD_STACK="$LAB-build"
export WORKER_STACK="$LAB-runtime"
export HOSTING_STACK="$LAB-hosting"
export WORKER_NAME="$LAB-worker"
export ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export SOURCE_BUCKET="$LAB-source-$ACCOUNT_ID-$AWS_REGION"
export IMAGE_TAG="fault-$(date -u +%Y%m%dT%H%M%SZ)"

aws sts get-caller-identity
mkdir -p lab-private
git rev-parse HEAD > lab-private/git-sha.txt
git diff > lab-private/source-changes.patch
```

Đọc `Account`/`Arn` để chắc đúng account. Giữ `LAB` ngắn (ví dụ trên), chữ thường và dấu `-`;
không dùng `mango-leaf-lab` của nhóm. Các bucket có thêm account/region để tránh trùng tên toàn cầu.
Chạy từng block và xử lý lỗi trước khi sang bước kế tiếp. Không cần chạy các bước tạo tài nguyên
trong quá trình chỉ review hướng dẫn.

Chạy tests control flow với AWS/ML được mock:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'boto3>=1.35,<2'
python experiments/fault_recovery/scripts/run_unit_tests.py > lab-private/unit-tests.log 2>&1
cat lab-private/unit-tests.log
```

Phải thấy `OK`. Log có exception cố ý từ các ca lỗi. Runner này thay hai module ML trong process test;
không gọi AWS thật, không chứng minh TensorFlow/weights/IAM/SQS đang hoạt động.
Nếu có môi trường với đầy đủ worker dependencies, cũng có thể chạy
`python -m unittest discover -s tests -v` theo README gốc.

## 4. Tạo source bucket và deploy backend chính

Các lệnh này bắt đầu tạo tài nguyên tính phí trong account của bạn.
Mặc định dùng Sydney `ap-southeast-2`; giữ cùng `$AWS_REGION` cho backend, model, build, ECR và worker.
Nếu project mới được AWS gán region khác, dùng `MANGO_LAB_REGION` đã chọn ở tài liệu identity và ghi region đó vào report.

```bash
aws s3api create-bucket --bucket "$SOURCE_BUCKET" --region "$AWS_REGION" \
  --create-bucket-configuration LocationConstraint="$AWS_REGION"
aws s3api put-public-access-block --bucket "$SOURCE_BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

sam validate --template-file template.yaml --region "$AWS_REGION"
sam deploy --template-file template.yaml --stack-name "$MAIN_STACK" \
  --s3-bucket "$SOURCE_BUCKET" --s3-prefix sam \
  --capabilities CAPABILITY_IAM --region "$AWS_REGION" \
  --no-confirm-changeset --no-fail-on-empty-changeset \
  --parameter-overrides \
  WebsiteOrigin=http://localhost:8000 \
  CognitoCallbackUrl=http://localhost:8000/callback/index.html
```

Ở bước này localhost chỉ là cấu hình tạm; sẽ đổi sang CloudFront ở bước 8.
API không có dependency ngoài SDK runtime nên `sam deploy` có thể package `backend/api/` trực tiếp;
không cần `sam build`, Docker hay Python 3.14 trên Mac. API trên AWS vẫn dùng runtime khai báo trong template.

Định nghĩa helper đọc outputs và lấy tên tài nguyên thực:

```bash
stack_output() {
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}
export DATA_BUCKET="$(stack_output "$MAIN_STACK" DataBucketName)"
export MODEL_BUCKET="$(stack_output "$MAIN_STACK" ModelBucketName)"
export WEBSITE_BUCKET="$(stack_output "$MAIN_STACK" WebsiteBucketName)"
export TABLE_NAME="$(stack_output "$MAIN_STACK" PredictionsTableName)"
export QUEUE_URL="$(stack_output "$MAIN_STACK" UploadQueueUrl)"
export DLQ_URL="$(stack_output "$MAIN_STACK" UploadDeadLetterQueueUrl)"
export API_URL="$(stack_output "$MAIN_STACK" ApiBaseUrl)"
export QUEUE_ARN="$(aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)"
aws cloudformation describe-stacks --stack-name "$MAIN_STACK" \
  --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
curl --fail "$API_URL/health"
```

Health phải trả `healthy`. Nếu một biến nhận `None` hoặc rỗng, dừng và kiểm tra stack **Outputs**.
Health chỉ xác nhận API, chưa xác nhận model/worker.

## 5. Upload model đúng S3 key

File đã được kiểm tra local ngày 28/11/2026:

| Thuộc tính | Giá trị quan sát |
|---|---|
| File | `model_mango_disease.h5` |
| Dung lượng | Khoảng 17 MiB theo `ls -lh` |
| Định dạng | HDF5 weights-only; không có `model_config` |
| Metadata | `keras_version=2.9.0`, `backend=tensorflow` |
| Nhóm weights | `efficientnetb0`, `batch_normalization`, `dense`, `dropout`, `dense_1` |
| Head | BN 1280; Dense kernel `(1280, 256)`; output kernel `(256, 8)`, bias `(8,)` |
| SHA-256 | `ea8d791ca72d669903982f74147cc740b8d0b4f94bb59c3abd2c52f8d725b219` |

Các shape trên phù hợp phần head của `ml/model.py`; chưa phải xác nhận đã load được toàn bộ model
trong runtime TensorFlow của worker. Code hiện tại dựng kiến trúc rồi gọi `model.load_weights(...)`,
phù hợp kiểu file weights-only. Không thay sang `tf.keras.models.load_model(...)` để đọc file này.

Sau khi đã tạo bucket và các biến ở mục 3–4, chạy nguyên block sau:

```bash
export WEIGHTS_FILE='/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/model_mango_disease.h5'
test -f "$WEIGHTS_FILE"
printf '%s  %s\n' \
  'ea8d791ca72d669903982f74147cc740b8d0b4f94bb59c3abd2c52f8d725b219' \
  "$WEIGHTS_FILE" | shasum -a 256 -c -
shasum -a 256 "$WEIGHTS_FILE" > lab-private/model-sha256.txt
aws s3 cp "$WEIGHTS_FILE" \
  "s3://$MODEL_BUCKET/models/efficientnetb0-mango-diseases-weights.h5"
aws s3api head-object --bucket "$MODEL_BUCKET" \
  --key models/efficientnetb0-mango-diseases-weights.h5
```

Key phía AWS **phải chính xác** như trên vì worker và IAM policy dùng key đó.
Tên local `model_mango_disease.h5` được upload thành key mà worker đang đợi; không cần đổi tên file trên Mac.
Nếu checksum không báo `OK`, dừng để kiểm tra bạn có đang dùng bản model khác không trước khi tiếp tục.
H5 phải load được vào EfficientNetB0 + BN + Dense(256) + Dropout + Dense(8) trong `ml/model.py`.
CodeBuild smoke test chỉ dựng kiến trúc, chưa load file H5 này; F0 là kiểm tra end-to-end bắt buộc.
Khi F0 lỗi, kiểm tra CloudWatch để phân biệt lỗi S3/IAM với lỗi shape/format/version Keras.
Không tăng fail attempts hay chuyển sang F1 trước khi F0 thành công.

## 6. Build worker từ source local trên CodeBuild

```bash
python3 experiments/fault_recovery/scripts/prepare_lab.py archive
shasum -a 256 lab-private/worker-source.zip > lab-private/source-archive-sha256.txt
aws s3 cp lab-private/worker-source.zip "s3://$SOURCE_BUCKET/build/worker-source.zip"

aws cloudformation deploy --template-file infra/worker-build.yaml \
  --stack-name "$BUILD_STACK" --capabilities CAPABILITY_IAM \
  --no-fail-on-empty-changeset --parameter-overrides \
  SourceBucketName="$SOURCE_BUCKET" SourceObjectKey=build/worker-source.zip \
  RepositoryName="$WORKER_NAME" ImageTag="$IMAGE_TAG"

export BUILD_PROJECT="$(stack_output "$BUILD_STACK" CodeBuildProjectName)"
export REPOSITORY_URI="$(stack_output "$BUILD_STACK" WorkerRepositoryUri)"
if BUILD_ID="$(aws codebuild start-build --project-name "$BUILD_PROJECT" --query build.id --output text)" && [ -n "$BUILD_ID" ]; then
  export BUILD_ID
  aws codebuild batch-get-builds --ids "$BUILD_ID" --query 'builds[0].{Status:buildStatus,Logs:logs.deepLink}'
else
  unset BUILD_ID
  printf '%s\n' 'Chua tao duoc build. Xu ly loi StartBuild truoc khi tiep tuc.'
fi
```

### 6.1. Nếu StartBuild báo queue limit bằng 0

**Đã gửi request và đang chờ duyệt?** Làm tiếp [checklist trong lúc chờ CodeBuild](TRONG_LUC_CHO_CODEBUILD_VI.md):
hoàn tất frontend/login/upload trước, rồi quay lại build và deploy worker khi có quota.

Ví dụ lỗi đã gặp trên account lab:

```text
AccountLimitExceededException: Cannot have more than 0 builds in queue for the account
```

Stack build và upload source vẫn có thể thành công dù account chưa chạy được build.
Đây là giới hạn phía dịch vụ/account, không phải lỗi TensorFlow vì container chưa bắt đầu build.
Thông báo queue bằng 0 cần đối chiếu quota concurrent build của đúng compute type/region;
chưa đủ để kết luận số credit hết hoặc phải nâng plan.
Quota CodeBuild áp dụng theo account/region, và quota thực tế có thể khác giá trị mặc định công bố.
[AWS CodeBuild quotas](https://docs.aws.amazon.com/codebuild/latest/userguide/limits.html).

**Kiểm tra bằng Console:**

1. Mở AWS Console của project **Curiosity Unlocked**.
2. Chọn region **Asia Pacific (Sydney) — ap-southeast-2**.
3. Search **Service Quotas** → mở dịch vụ.
4. Menu trái → **AWS services** → tìm **AWS CodeBuild**.
5. Tìm quota **Concurrently running builds for Linux/Small environment**.
   Project của lab dùng `LINUX_CONTAINER` + `BUILD_GENERAL1_SMALL`; không chọn quota Lambda, ARM, GPU hoặc compute fleet.
6. Xem **Applied account-level quota value** (hoặc Applied quota value).
7. Nếu giá trị `0`, chọn quota → **Request increase at account-level** → nhập `1` → **Request**.
8. Xem **Request history** để theo dõi; sau khi được duyệt và quota cập nhật mới thử StartBuild lại.

[AWS hướng dẫn xin tăng quota](https://docs.aws.amazon.com/servicequotas/latest/userguide/request-quota-increase.html).

Hoặc đọc quota bằng một lệnh duy nhất (không thay đổi tài nguyên):

```bash
aws service-quotas list-service-quotas --service-code codebuild --profile mango-fault-lab --region ap-southeast-2 --query "Quotas[?contains(QuotaName, 'Linux/Small')].{Name:QuotaName,Value:Value,Code:QuotaCode,Adjustable:Adjustable}" --output table
```

Nếu quota đã từ `1` trở lên nhưng vẫn báo queue `0`, không thấy quota hoặc không có nút xin tăng,
mở **Support Center → Create case**, chọn hỗ trợ account/service quota theo lựa chọn account hiển thị.
Yêu cầu AWS kiểm tra giới hạn CodeBuild effective concurrency/queue và eligibility của account.
Không tự đổi region vì project của bạn dùng home region Sydney; không tự đổi compute type để tránh giới hạn.
Nếu AWS yêu cầu đổi plan/activate advanced features, kiểm tra tác động credit/chi phí trước khi chấp nhận.

Nội dung có thể copy vào case, tự điền account ID của project:

```text
Subject: CodeBuild StartBuild blocked by zero build queue limit
Region: ap-southeast-2
Project: mango-fr-phat-build
Environment: LINUX_CONTAINER, BUILD_GENERAL1_SMALL, on-demand
Error: AccountLimitExceededException: Cannot have more than 0 builds in queue for the account
Use case: Personal academic lab. Build one x86_64 Lambda container image for mango leaf inference.
Requested effective concurrent build capacity: 1.
Please check the account's effective concurrency/queue limits and advise whether any account eligibility restriction applies.
```

**Tiếp tục sau khi xử lý quota:** không cần tạo lại stack hoặc upload lại source nếu source chưa đổi.
Chạy block này (giữ mỗi command trên một dòng):

```bash
export BUILD_PROJECT=mango-fr-phat-build
if BUILD_ID="$(aws codebuild start-build --project-name "$BUILD_PROJECT" --profile mango-fault-lab --region ap-southeast-2 --query build.id --output text)" && [ -n "$BUILD_ID" ]; then
  export BUILD_ID
  aws codebuild batch-get-builds --ids "$BUILD_ID" --profile mango-fault-lab --region ap-southeast-2 --query 'builds[0].{Status:buildStatus,Logs:logs.deepLink}'
else
  unset BUILD_ID
  printf '%s\n' 'StartBuild van loi. Chua chuyen sang deploy worker.'
fi
```

Lỗi `Invalid length for parameter ids[0]` ngay sau StartBuild lỗi chỉ do `BUILD_ID` rỗng;
xử lý lỗi StartBuild trước, không sửa buildspec hoặc tạo một ID giả.

### 6.2. Theo dõi build và lưu image digest

Mở **CodeBuild → Build projects → project của lab → Build history → build vừa tạo → Logs**.
Chờ `SUCCEEDED`; có thể chạy lại lệnh `batch-get-builds` để kiểm tra. Không deploy runtime nếu build lỗi.
Archive chỉ chứa `buildspec.yml`, model code và worker code/Dockerfile/requirements;
không chứa credentials, ảnh, weights hay dữ liệu `lab-private/`.

Worker giữ nguyên `python:3.14` và `tensorflow-cpu==2.22.0rc1` từ repo để không tự thay baseline.
[PyPI có wheel CPython 3.14 Linux x86-64 cho bản này](https://pypi.org/project/tensorflow-cpu/2.22.0rc1/#files),
nhưng build và load model thật vẫn phải được xác nhận bằng log CodeBuild/F0. Nếu pip báo không có wheel,
không tự đổi một mình Python hoặc TensorFlow: chọn cặp phiên bản tương thích, build lại, kiểm tra load weights,
ghi version mới vào báo cáo. Container build có smoke test kiến trúc và import handler, không thay F0.

Sau `SUCCEEDED`, lấy image theo digest thay vì dựa vào mutable tag:

```bash
aws codebuild batch-get-builds --ids "$BUILD_ID" > lab-private/build.json
export IMAGE_DIGEST="$(aws ecr describe-images --repository-name "$WORKER_NAME" \
  --image-ids imageTag="$IMAGE_TAG" --query 'imageDetails[0].imageDigest' --output text)"
export WORKER_IMAGE="$REPOSITORY_URI@$IMAGE_DIGEST"
printf '%s\n' "$WORKER_IMAGE" > lab-private/worker-image.txt
```

Mỗi lần sửa worker rồi build lại, tạo `IMAGE_TAG` mới, upload archive mới và chạy lại build.
Không ghi đè tag `step8-6` hay repository của deployment cũ.

## 7. Deploy worker, để trigger tắt

Helper dưới đây truyền đầy đủ tham số mỗi lần; dùng cùng image đã kiểm tra.
Chỉ gọi khi mapping đang `Disabled`, và đợi invocation cũ hoàn tất nếu vừa tắt trigger.

```bash
deploy_worker() {
  aws cloudformation deploy --template-file infra/worker-runtime.yaml \
    --stack-name "$WORKER_STACK" --capabilities CAPABILITY_IAM \
    --no-fail-on-empty-changeset --parameter-overrides \
    WorkerFunctionName="$WORKER_NAME" WorkerImageUri="$WORKER_IMAGE" \
    DataBucketName="$DATA_BUCKET" ModelBucketName="$MODEL_BUCKET" \
    PredictionsTableName="$TABLE_NAME" UploadQueueArn="$QUEUE_ARN" \
    FaultTestEnabled="$1" FaultTestPredictionIds="$2" FaultTestFailAttempts="$3"
}
deploy_worker 0 '' 0
export MAPPING_ID="$(stack_output "$WORKER_STACK" WorkerQueueMappingId)"
aws lambda wait function-active-v2 --function-name "$WORKER_NAME"
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" \
  --query '{State:State,BatchSize:BatchSize,Responses:FunctionResponseTypes,Scaling:ScalingConfig}'
```

Phải thấy `Disabled`, batch size `1`, `ReportBatchItemFailures`, concurrency `2`.
Worker: memory `3008`, timeout `120s`; queue: visibility `720s`, max receives `5`; lease `600s`.
Giữ các giá trị này để đối chiếu baseline. AWS khuyến nghị visibility tối thiểu 6 lần Lambda timeout
(cộng batch window nếu có); lab này có batch window `0` và `720 = 6 × 120`.
[Nguồn AWS](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html).

## 8. Host frontend HTTPS và kết nối authentication/CORS

Nếu hosting stack báo `ROLLBACK_COMPLETE`, xem [cách đọc nguyên nhân rollback](TRONG_LUC_CHO_CODEBUILD_VI.md#21-nếu-hosting-stack-đang-rollback_complete)
trước khi retry; không dùng URL/distribution ID `None` để chạy các lệnh tiếp theo.

```bash
aws cloudformation deploy --template-file infra/frontend-hosting.yaml \
  --stack-name "$HOSTING_STACK" --no-fail-on-empty-changeset \
  --parameter-overrides WebsiteBucketName="$WEBSITE_BUCKET"
export SITE_URL="$(stack_output "$HOSTING_STACK" SiteURL)"
export DISTRIBUTION_ID="$(stack_output "$HOSTING_STACK" CloudFrontDistributionId)"
aws cloudfront wait distribution-deployed --id "$DISTRIBUTION_ID"

sam deploy --template-file template.yaml --stack-name "$MAIN_STACK" \
  --s3-bucket "$SOURCE_BUCKET" --s3-prefix sam \
  --capabilities CAPABILITY_IAM --region "$AWS_REGION" \
  --no-confirm-changeset --no-fail-on-empty-changeset \
  --parameter-overrides WebsiteOrigin="$SITE_URL" \
  CognitoCallbackUrl="$SITE_URL/callback/index.html"

aws cloudformation describe-stacks --stack-name "$MAIN_STACK" \
  --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
aws cloudformation describe-stacks --stack-name "$HOSTING_STACK" \
  --query 'Stacks[0].Outputs' > lab-private/hosting-outputs.json
python3 experiments/fault_recovery/scripts/prepare_lab.py website
aws s3 sync lab-private/website/ "s3://$WEBSITE_BUCKET/" \
  --exclude DEPLOY_CHECKLIST.txt --cache-control 'no-cache'
aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION_ID" --paths '/*'
printf '%s\n' "$SITE_URL"
```

Lần deploy main thứ hai cập nhật đồng thời API CORS, S3 POST CORS, Cognito callback/logout URL;
không cần sửa tay cấu hình AWS rồi để template bị lệch. Khi deploy main về sau, luôn truyền lại
origin/callback CloudFront; không dùng lại giá trị localhost.
S3 website vẫn private, CloudFront đọc qua OAC. Không bật static website/public access cho data/model buckets.

Trên trình duyệt:

1. Mở `SITE_URL`, chọn Sign in, đăng ký bằng email thật và xác nhận email.
2. Đăng nhập và xác nhận quay về `/callback/index.html` rồi workspace.
3. Nếu account hạn chế email/signup: kiểm tra Cognito → User pool → Users và trạng thái email delivery.
   Có thể tạo user test qua console và hoàn tất đổi mật khẩu; không cần bật password flow trong app client.
4. Chưa bật mapping; upload một ảnh để chuẩn bị F0 ở bước tiếp theo.

Kiểm tra thủ công trong console nếu login/upload lỗi:

| Chỗ kiểm tra | Giá trị đúng |
|---|---|
| Cognito → App client → Login pages | Callback chính xác `SITE_URL/callback/index.html`, code flow, scopes openid/email/profile, client không có secret |
| API Gateway → HTTP API → CORS | Origin `SITE_URL` không có `/` cuối; Authorization, Content-Type; GET/POST/OPTIONS |
| S3 data bucket → Permissions → CORS | Origin `SITE_URL`, POST, AllowedHeaders `*` |
| Browser Network → config.js | API/domain/client ID của lab mới |

## 9. Chạy từng scenario F0–F3

| Scenario | Cấu hình `deploy_worker` | Kỳ vọng cần kiểm chứng |
|---|---|---|
| F0 baseline | `0 '' 0` | Inference thật → COMPLETED |
| F1 transient | `1 "$PREDICTION_ID" 1` | Attempt 1 lỗi → RETRYING → attempt 2 COMPLETED |
| F2 repeated | `1 "$PREDICTION_ID" 2` | Attempt 1,2 lỗi → attempt 3 COMPLETED |
| F3 persistent | `1 "$PREDICTION_ID" 5` | Attempt 1–5 lỗi → FAILED; sau đó message vào DLQ |

Mỗi scenario dùng **prediction mới**, chạy riêng tuần tự. F0 phải thành công trước F1.
Không sửa record cũ về PENDING_UPLOAD, không gửi S3 event giả vào queue.

### 9.1. Tắt trigger trước khi tạo request

```bash
aws lambda update-event-source-mapping --uuid "$MAPPING_ID" --no-enabled
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" --query State --output text
```

Chạy lại `get-event-source-mapping` đến `Disabled`. Nếu vừa có invocation, đợi nó kết thúc
(kiểm tra CloudWatch log `REPORT`, tối đa timeout 120s cho invocation đó) trước khi đổi cấu hình fault.
Việc tắt mapping không hủy invocation đang chạy.

### 9.2. Upload ảnh qua website và lấy prediction ID

Upload đúng một ảnh, ghi ID từ response `POST /predictions` trong Browser DevTools → Network
hoặc record mới trong DynamoDB console. Frontend có thể hết thời gian poll trong lúc trigger tắt;
kiểm tra upload S3 đã trả 2xx thay vì upload lại liên tục.

```bash
export PREDICTION_ID='THAY-BANG-UUID-VUA-TAO'
export RUN_ID="F0-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "lab-private/$RUN_ID"
aws dynamodb get-item --table-name "$TABLE_NAME" --consistent-read \
  --key "{\"predictionId\":{\"S\":\"$PREDICTION_ID\"}}" \
  > "lab-private/$RUN_ID/before.json"
cat "lab-private/$RUN_ID/before.json"
export IMAGE_KEY="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["Item"]["imageKey"]["S"])' \
  "lab-private/$RUN_ID/before.json")"
aws s3api head-object --bucket "$DATA_BUCKET" --key "$IMAGE_KEY" \
  > "lab-private/$RUN_ID/upload.json"
```

Record phải `PENDING_UPLOAD` và head-object thành công. Kiểm tra queue chỉ có request thí nghiệm
đang chờ (S3 `s3:TestEvent` lúc tạo bucket là bình thường, worker bỏ qua).
Trước mỗi run, lưu số lượng source/DLQ bằng `get-queue-attributes` như mục 10 để so trước/sau.

### 9.3. Cấu hình lỗi khi trigger vẫn tắt

Chỉ chạy **một** lệnh phù hợp:

```bash
deploy_worker 0 '' 0                       # F0
# deploy_worker 1 "$PREDICTION_ID" 1        # F1
# deploy_worker 1 "$PREDICTION_ID" 2        # F2
# deploy_worker 1 "$PREDICTION_ID" 5        # F3

aws lambda wait function-updated-v2 --function-name "$WORKER_NAME"
aws lambda get-function --function-name "$WORKER_NAME" \
  > "lab-private/$RUN_ID/function.json"
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" \
  > "lab-private/$RUN_ID/mapping.json"
aws sqs get-queue-attributes --queue-url "$QUEUE_URL" --attribute-names All \
  > "lab-private/$RUN_ID/queue-before.json"
aws sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names All \
  > "lab-private/$RUN_ID/dlq-before.json"
date -u +%Y-%m-%dT%H:%M:%SZ > "lab-private/$RUN_ID/start-utc.txt"
aws lambda update-event-source-mapping --uuid "$MAPPING_ID" --enabled
```

Đổi `RUN_ID` thành F1/F2/F3 khi chạy ca tương ứng. Trong `function.json`, kiểm tra
`Code.ResolvedImageUri`, timeout/memory và ba biến `MANGO_FAULT_TEST_*`.
Giữ file riêng tư: response `get-function` có thể chứa URL tải code tạm thời;
không đưa nguyên file vào report công khai.

### 9.4. Theo dõi trạng thái, không nhận message từ source queue

Mở một terminal khác (thiết lập lại profile/region nếu cần):

```bash
aws logs tail "/aws/lambda/$WORKER_NAME" --since 2h --follow
```

Trong terminal giữ biến của run, chạy nhiều lần để xem record:

```bash
aws dynamodb get-item --table-name "$TABLE_NAME" --consistent-read \
  --key "{\"predictionId\":{\"S\":\"$PREDICTION_ID\"}}" \
  > "lab-private/$RUN_ID/latest.json"
cat "lab-private/$RUN_ID/latest.json"
```

Log `ATTEMPT` có UTC, prediction và receive count; `FAULT_TEST` là lỗi chủ động;
`Prediction ... completed` cùng `completedAt` là bằng chứng hoàn tất.
`errorCode=RuntimeError` một mình không chứng minh injection, cần đối chiếu log `FAULT_TEST`.
Không dùng nút **Poll for messages** ở source queue hoặc `sqs receive-message` trên source:
thao tác đó tăng receive count và có thể làm lệch kịch bản/DLQ.

Với visibility 720s, F1 thường cần ít nhất khoảng một chu kỳ 12 phút từ lần nhận đầu;
F2 khoảng hai chu kỳ; F3 cần các lần retry và thêm thời gian redrive (có thể hơn một giờ).
Đây là dự kiến lịch thử, không phải kết quả đo hay thời hạn được AWS đảm bảo.
`FAILED` ở lần 5 **chưa đủ** kết luận đã vào DLQ: giữ mapping bật và quan sát DLQ tới khi có bằng chứng.
Nếu dừng sớm, ghi `INCOMPLETE`, không đánh dấu pass.

## 10. Xác nhận DLQ, thu log và tính số liệu

```bash
aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
```

Các count là xấp xỉ, có độ trễ; so trước/sau và đối chiếu prediction.
Với F3, sau khi DLQ có message, có thể **nhận từ DLQ của lab riêng một lần** để kiểm tra body:

```bash
aws sqs receive-message --queue-url "$DLQ_URL" --max-number-of-messages 1 \
  --visibility-timeout 30 --wait-time-seconds 5 \
  --message-system-attribute-names All > "lab-private/$RUN_ID/dlq-message.json"
```

Tìm `IMAGE_KEY`/prediction trong S3 event JSON ở `Body`. Không delete message; sau 30s nó có thể
visible trở lại. Thao tác kiểm tra này tăng receive count của DLQ, không phải thêm lần inference;
ghi chú nó trong phương pháp. Nếu chưa nhận được hoặc body không phải prediction đang xét,
chưa đủ bằng chứng kết luận run đã tới DLQ.

Lưu log theo prediction sau mỗi run:

```bash
aws logs filter-log-events --log-group-name "/aws/lambda/$WORKER_NAME" \
  --filter-pattern "\"$PREDICTION_ID\"" > "lab-private/$RUN_ID/worker-logs.json"
aws sqs get-queue-attributes --queue-url "$QUEUE_URL" --attribute-names All \
  > "lab-private/$RUN_ID/queue-after.json"
aws sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names All \
  > "lab-private/$RUN_ID/dlq-after.json"
```

Logs Insights (thay ID thật):

```sql
fields @timestamp, @message, @logStream
| filter @message like /THAY-BANG-PREDICTION-UUID/
| sort @timestamp asc
| limit 1000
```

Tạo `experiments/fault_recovery/results/recovery_runs.csv` với header sau,
chỉ thêm dòng khi đã đo; không dùng số minh họa như kết quả thật:

```csv
run_id,scenario,prediction_id,fail_attempts,observed_attempts,max_receive_count,retries,first_failure_utc,completed_utc,recovery_seconds,final_status,dlq_verified,image_digest,git_sha
```

- `observed_attempts`: số log ATTEMPT của prediction, giữ log thô để kiểm tra trùng lặp.
- `max_receive_count`: số nhận lớn nhất đã quan sát; có thể khác số attempt có log nếu invocation chết sớm.
- `retries = max(0, observed_attempts - 1)`; ghi cách xử lý duplicate nếu có.
- `recovery_seconds = completedAt - UTC của FAULT_TEST đầu tiên`; F0 không có failure, để trống/N/A.
- F3 không hoàn tất: recovery time để trống/N/A; đo thời gian tới FAILED/DLQ riêng nếu cần.
- Completion rate và DLQ rate tính theo số request của từng scenario, không suy rộng reliability từ một mẫu.

`ReportBatchItemFailures` trả lỗi từng message qua response; Lambda `Errors` có thể không tăng
như khi handler crash. Không chỉ dựa vào metric Errors để kết luận không có lỗi.
[Nguồn AWS về partial batch responses](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html).

Một giới hạn cần ghi rõ: đường lỗi sau khi claim và trong `try` mới cập nhật RETRYING/FAILED.
Nếu DynamoDB claim lỗi hoặc Lambda timeout trước khi cập nhật, record có thể còn PROCESSING
cho tới khi lease hết, thậm chí vào DLQ mà không chuyển FAILED. Injection hiện tại kiểm chứng
handled transient inference failure, không bao phủ mọi kiểu mất mạng/timeout/lỗi nền tảng.
SQS có cơ chế giao ít nhất một lần, nên attempt count thực tế phải lấy từ bằng chứng.

## 11. Kết thúc run và khôi phục trạng thái an toàn

Sau khi đã xác nhận COMPLETED hoặc FAILED + DLQ (hay đã ghi rõ run incomplete):

```bash
aws lambda update-event-source-mapping --uuid "$MAPPING_ID" --no-enabled
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" --query State --output text
```

Đợi `Disabled` và invocation đang chạy kết thúc, rồi:

```bash
deploy_worker 0 '' 0
aws lambda get-function-configuration --function-name "$WORKER_NAME" \
  --query '{Memory:MemorySize,Timeout:Timeout,Environment:Environment.Variables}'
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" --query State --output text
```

Phải thấy flag `0`, allowlist rỗng, fail attempts `0`, memory `3008`, timeout `120`, mapping `Disabled`.
Đây là lab mới nên baseline là image digest đã lưu trong `lab-private/worker-image.txt` với injection tắt.
Nếu đổi image trong quá trình test, đặt `WORKER_IMAGE` về digest baseline rồi gọi `deploy_worker` lại.
Không có bước rollback image production vì hướng dẫn không deploy vào worker production.
Không purge queue/DLQ để làm sạch số đo; ghi lại request còn tồn và dùng prediction mới cho run sau.

## 12. Dọn toàn bộ lab khi không cần nữa

Lưu evidence cần thiết trước. Các bước dưới xóa dữ liệu và tài nguyên **lab riêng**;
kiểm tra `LAB`, account, region và tên hiển thị trong console trước mỗi lần xóa.

1. Tắt mapping theo mục 11. Xóa runtime trước để worker không còn đọc queue:

   ```bash
   aws cloudformation delete-stack --stack-name "$WORKER_STACK"
   aws cloudformation wait stack-delete-complete --stack-name "$WORKER_STACK"
   ```

2. Xóa hosting stack và chờ xong. CloudFormation xử lý disable/delete CloudFront;
   việc này có thể lâu, không xóa website bucket trước khi hosting stack xong.

   ```bash
   aws cloudformation delete-stack --stack-name "$HOSTING_STACK"
   aws cloudformation wait stack-delete-complete --stack-name "$HOSTING_STACK"
   ```

3. ECR console → repository **của lab** → chọn và xóa toàn bộ images, rồi xóa build stack:

   ```bash
   aws cloudformation delete-stack --stack-name "$BUILD_STACK"
   aws cloudformation wait stack-delete-complete --stack-name "$BUILD_STACK"
   ```

4. S3 console → **Empty** data bucket, website bucket, model bucket của lab.
   Model bucket bật versioning: phải xóa **mọi object version và delete marker**, không chỉ bản current.
   Sau khi bucket rỗng, xóa main stack:

   ```bash
   aws cloudformation delete-stack --stack-name "$MAIN_STACK"
   aws cloudformation wait stack-delete-complete --stack-name "$MAIN_STACK"
   ```

5. Source bucket được tạo ngoài stack: vào S3 → Empty → Delete bucket `SOURCE_BUCKET`.
   Kiểm tra CloudFormation/CloudWatch/S3/ECR xem có tài nguyên lab còn sót.
   Template hiện tại không đặt Retain cho bảng DynamoDB, nên bảng được xóa cùng stack.
   Nếu bạn đã thêm policy giữ dữ liệu trong lúc thử nghiệm, kiểm tra bảng `TABLE_NAME` còn tồn
   và xóa riêng bảng lab nếu không cần dữ liệu nữa.
   Nếu delete stack báo `DELETE_FAILED`, mở Events xử lý nguyên nhân (thường bucket/ECR chưa rỗng),
   rồi retry, kiểm tra đúng tên tài nguyên lab.
6. Kiểm tra billing sau đó; dữ liệu chi phí có độ trễ. File local `lab-private/` không tự bị xóa.

## 13. Lỗi hay gặp

| Hiện tượng | Kiểm tra / cách xử lý |
|---|---|
| AlreadyExists worker/ECR/log group | Kiểm tra tài nguyên đã tạo từ lần deploy trước; dùng đúng WorkerFunctionName/RepositoryName của lab. |
| CloudFormation rollback | Xem Events tìm lỗi đầu tiên; nếu stack mới ROLLBACK_COMPLETE, dọn stack lỗi trước khi deploy lại. |
| CodeBuild FAILED | Xem link logs; kiểm tra wheel TF/Python, libgomp, import handler, quota concurrent builds; chưa SUCCEEDED thì dừng. |
| ECR/Lambda permission denied | Identity deploy cần quyền ECR repository policy cần thiết cho Lambda; kiểm tra IAM/PassRole và cùng region. |
| Login redirect_mismatch | URL callback phải khớp từng ký tự `/callback/index.html`, HTTPS, không thiếu path. |
| API 401/403 | Dùng access token có scope openid qua login mới; kiểm tra audience/issuer/client của lab; hard refresh config.js. |
| Upload bị CORS/403 | Kiểm tra origin CloudFront và S3 POST CORS; presigned POST hết hạn sau 300s thì tạo request mới. |
| CloudFront 403 | Kiểm tra index.html đã sync, bucket đúng, OAC/bucket policy của hosting stack; không mở public bucket. |
| PENDING_UPLOAD mãi | Kiểm tra S3 object thật, notification uploads/, source queue, mapping Enabled, worker IAM/logs. |
| RETRYING lâu | Bình thường trong chu kỳ visibility 720s; kiểm tra receive count và timestamps, không rút ngắn timeout để ép kết quả. |
| F0 lỗi model | Kiểm tra đúng bucket/key, file H5, kiến trúc, version TF; tắt trigger để tránh retry hàng loạt trong lúc sửa. |
| Web ngừng poll nhưng backend vẫn chạy | Mở History hoặc đọc DynamoDB; test recovery lâu hơn thời gian frontend chờ không đồng nghĩa request bị mất. |
| Session AWS hết hạn | `aws login --profile mango-fault-browser`, sau đó kiểm tra identity rồi tiếp tục. |
| AWS function update conflict | Đợi function-updated-v2/stack hoàn tất, không chạy đồng thời nhiều deploy. |

Nếu mở terminal mới, export lại profile/region/LAB/các tên stack ở mục 3,
định nghĩa lại `stack_output`/`deploy_worker`, đọc outputs theo mục 4/6/7/8,
và đọc `WORKER_IMAGE` từ `lab-private/worker-image.txt`. Không tạo lại bucket/build chỉ để khôi phục biến shell.

## 14. Checklist đạt yêu cầu và tài liệu chính thức

- [ ] Website CloudFront của lab riêng đăng nhập/upload được.
- [ ] F0 chạy inference thật với đúng H5 và đạt COMPLETED.
- [ ] F1 có FAULT_TEST attempt 1, RETRYING, attempt sau COMPLETED và recovery time UTC.
- [ ] F2/F3 có evidence thực hoặc được ghi rõ chưa chạy; F3 kiểm tra đúng message trong DLQ.
- [ ] Lưu commit + patch chưa commit, image digest, region, config, nguồn/hash dataset/model.
- [ ] Viết report và figures từ số đo thật; giữ ảnh/user records/token/raw AWS responses riêng tư.
- [ ] Sau test flag tắt, mapping Disabled; sau khi không cần thì xóa lab.

Nguồn kiểm tra hành vi AWS và cài công cụ:

- [AWS CLI v2 installation](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
- [AWS SAM CLI installation](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
- [AWS CLI đăng nhập bằng browser](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html)
- [SQS event source mapping, visibility timeout và retries](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html)
- [SQS error handling và partial batch response](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html)
- [Lambda container image requirements](https://docs.aws.amazon.com/lambda/latest/dg/images-create.html)
- [Lambda Python runtimes](https://docs.aws.amazon.com/lambda/latest/dg/lambda-python.html)
- [Experiment README local](README.md)

Kết quả kiểm tra local, phạm vi và các bước chưa thực hiện được ghi tại [VALIDATION.md](VALIDATION.md).
