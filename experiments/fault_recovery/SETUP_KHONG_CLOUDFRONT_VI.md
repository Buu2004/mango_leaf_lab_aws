# Setup Mango lab không cần CloudFront — frontend local, backend AWS

Ngày 29/11/2026. Hướng dẫn tiếp tục từ account cá nhân/project **Curiosity Unlocked** của bạn:
main stack và build stack đã có, CodeBuild đang chờ quota, CloudFront đang yêu cầu xác minh.

Luồng dùng cho thí nghiệm:

```text
Browser → http://localhost:8000 (frontend trên Mac)
                    ↓
         Cognito + API Gateway + API Lambda
                    ↓
              S3 → SQS → Worker Lambda → DynamoDB

Docker trên Mac → ECR → Worker Lambda
```

Frontend chỉ mở trên máy bạn. Backend và luồng retry/DLQ vẫn chạy thật trên AWS.
Tài liệu này thay phần build CodeBuild và hosting CloudFront của hướng dẫn cũ;
không cần chờ hai yêu cầu đó để thử đường triển khai này. Các dịch vụ AWS còn lại vẫn chịu quota/quyền của account.

**Làm từ mục 1 đến 10.** Chạy từng lệnh; nếu lỗi thì dừng xử lý trước khi sang lệnh sau.
Copy nguyên code block, không tự Enter giữa một command hoặc giữa chuỗi trong dấu nháy.
Chưa có Docker build, push image hay AWS deployment nào được assistant thực hiện cho hướng dẫn này.

## 1. Đăng nhập AWS và khôi phục biến

Mở Terminal tại repo:

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
export AWS_PROFILE=mango-fault-lab
export MANGO_LAB_REGION=ap-southeast-2
export AWS_REGION=ap-southeast-2
export AWS_DEFAULT_REGION=ap-southeast-2
export AWS_PAGER=""
aws sts get-caller-identity
```

Nếu session hết hạn, chạy `aws login --profile mango-fault-browser`, chọn **Curiosity Unlocked**
trong browser, rồi chạy STS lại. Account phải là project account bạn đã xác nhận: `236843345549`.
Không chạy `aws login` vào profile process `mango-fault-lab`.

Sau khi STS thành công:

```bash
export LAB=mango-fr-phat
export MAIN_STACK="$LAB"
export BUILD_STACK="$LAB-build"
export WORKER_STACK="$LAB-runtime"
export WORKER_NAME="$LAB-worker"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export ACCOUNT_ID
export SOURCE_BUCKET="$LAB-source-$ACCOUNT_ID-$AWS_REGION"
mkdir -p lab-private
```

Định nghĩa helper đọc Outputs (dấu ngoặc và các dòng thân hàm giữ như block):

```bash
stack_output() {
  aws cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}
export DATA_BUCKET="$(stack_output "$MAIN_STACK" DataBucketName)"
export MODEL_BUCKET="$(stack_output "$MAIN_STACK" ModelBucketName)"
export TABLE_NAME="$(stack_output "$MAIN_STACK" PredictionsTableName)"
export QUEUE_URL="$(stack_output "$MAIN_STACK" UploadQueueUrl)"
export DLQ_URL="$(stack_output "$MAIN_STACK" UploadDeadLetterQueueUrl)"
export API_URL="$(stack_output "$MAIN_STACK" ApiBaseUrl)"
export QUEUE_ARN="$(aws sqs get-queue-attributes --queue-url "$QUEUE_URL" --attribute-names QueueArn --query Attributes.QueueArn --output text)"
curl --fail "$API_URL/health"
```

**Xong khi:** API trả `healthy`, các biến bucket/table/queue có giá trị thật. Nếu `None` hoặc rỗng,
kiểm tra main stack Outputs trước. Không tạo lại source bucket hay main stack mới.

## 2. Cấu hình backend cho localhost

```bash
sam deploy --template-file template.yaml --stack-name "$MAIN_STACK" --s3-bucket "$SOURCE_BUCKET" --s3-prefix sam --capabilities CAPABILITY_IAM --region ap-southeast-2 --no-confirm-changeset --no-fail-on-empty-changeset --parameter-overrides WebsiteOrigin=http://localhost:8000 CognitoCallbackUrl=http://localhost:8000/callback/index.html
```

Đợi lệnh hoàn tất. Lệnh update main stack hiện có, đặt API/S3 CORS về `http://localhost:8000`
và Cognito callback về `http://localhost:8000/callback/index.html`. Nếu đã đúng thì có thể không có changes.
Các lần deploy main về sau cũng phải giữ hai tham số localhost này khi dùng phương án local.

## 3. Tạo config và mở frontend local

```bash
aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
python3 experiments/fault_recovery/scripts/prepare_lab.py website --local
python3 -m http.server 8000 --bind 127.0.0.1 --directory lab-private/website
```

Giữ terminal này chạy, gọi là **Terminal A**. Mở browser tại **http://localhost:8000/**.
Dùng đúng `localhost`, không đổi thành IP khác hoặc mở `file://`.

1. Chọn Sign in, đăng ký bằng email thật nếu chưa có user Cognito.
2. Xác nhận email rồi đăng nhập; browser phải về workspace local.
3. Chỉ cần xác nhận đăng nhập ở bước này; để ảnh baseline tới mục 8 khi worker sẵn sàng.

Cognito hỗ trợ HTTP localhost callback cho việc test.
[Nguồn AWS](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html).

Để làm tiếp, mở **Terminal B** tại repo, làm lại mục 1 để có session/biến/helper trong terminal này.
Không chạy lại HTTP server trong Terminal B. Nếu chỉ cần kiểm tra login/upload, có thể dừng ở đây;
để chạy inference/F0–F3, tiếp tục mục 4–9.

## 4. Cài và kiểm tra Docker trên Mac

1. Apple menu → **About This Mac**, xem **Chip/Processor**.
2. Mở [trang cài Docker Desktop cho Mac](https://docs.docker.com/desktop/setup/install/mac-install/).
3. Tải bản **Apple silicon** nếu dùng M1/M2/M3/M4…; bản **Intel** nếu máy Intel.
4. Mở file `.dmg`, kéo Docker vào **Applications**.
5. Mở **Applications → Docker**, hoàn tất thiết lập theo màn hình và đợi engine chạy.
6. Trong Terminal B:

```bash
docker version
docker info
docker buildx version
```

Phải thấy Docker Server hoạt động. Nếu báo không kết nối daemon, mở Docker Desktop và đợi engine sẵn sàng.
Chưa cần mua instance EC2 hoặc tạo CodeBuild project mới.

## 5. Build container worker trên Mac

### 5.1. Chuẩn bị build context chỉ chứa source cần thiết

Nếu vừa mở Terminal B, kiểm tra thư mục hiện tại: các lệnh phải chạy trong `mango_leaf_lab_aws`,
không phải thư mục cha `cloud_computing_final`. Block dưới đặt lại đường dẫn và tên worker để tránh
biến rỗng trong terminal mới. Không cần activate venv để chạy helper này vì nó chỉ dùng Python standard library.

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
pwd
export WORKER_NAME=mango-fr-phat-worker
mkdir -p lab-private
python3 experiments/fault_recovery/scripts/prepare_lab.py archive
shasum -a 256 lab-private/worker-source.zip > lab-private/source-archive-sha256.txt
mkdir -p lab-private/local-build-context
python3 -m zipfile -e lab-private/worker-source.zip lab-private/local-build-context
export IMAGE_TAG="local-fault-$(date -u +%Y%m%dT%H%M%SZ)"
export LOCAL_IMAGE="$WORKER_NAME:$IMAGE_TAG"
```

Build context được lấy từ archive allowlist của helper, không cần đưa repo credentials/ảnh/H5 vào image.
Lưu tag dùng cho lần build này:

```bash
printf '%s\n' "$IMAGE_TAG" > lab-private/local-image-tag.txt
```

### 5.2. Build đúng kiến trúc Lambda

```bash
docker buildx build --platform linux/amd64 --provenance=false --sbom=false --load --progress plain --file lab-private/local-build-context/backend/worker/Dockerfile --tag "$LOCAL_IMAGE" lab-private/local-build-context
docker image inspect "$LOCAL_IMAGE" --format '{{.Os}}/{{.Architecture}}'
```

**Xong khi:** build thành công và inspect trả `linux/amd64`.
Trên Mac Apple silicon, Docker chạy build x86 qua emulation, có thể chậm và dùng nhiều RAM/ổ đĩa.
Giữ nguyên runtime Python/TensorFlow trong Dockerfile/requirements để so baseline.
Nếu pip, dnf hoặc build lỗi, chưa push/deploy image; giữ log để sửa lỗi thực.

Lambda cần image single architecture phù hợp worker `x86_64`;
AWS hướng dẫn build với `--platform linux/amd64` và tắt provenance.
[AWS Python container images](https://docs.aws.amazon.com/lambda/latest/dg/python-image.html).

### 5.3. Kiểm tra import và load model thật trong container

```bash
export WEIGHTS_FILE='/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/model_mango_disease.h5'
test -f "$WEIGHTS_FILE"
docker run --rm --platform linux/amd64 --entrypoint python --mount "type=bind,source=$WEIGHTS_FILE,target=/tmp/lab-model.h5,readonly" "$LOCAL_IMAGE" -c 'import tensorflow as tf; import backend.worker.handler; from ml.model import load_model; model = load_model("/tmp/lab-model.h5"); assert model.output_shape == (None, 8); print("MODEL_LOAD_OK", tf.__version__, model.output_shape)'
```

Phải thấy `MODEL_LOAD_OK` và output shape `(None, 8)`. H5 chỉ mount read-only cho test local,
không được copy vào image. Test này chưa chứng minh IAM/S3/SQS trên AWS hoạt động; F0 vẫn bắt buộc.
Nếu lỗi load weights/shape/Keras version, dừng ở đây, gửi log; không deploy model chưa load được.

## 6. Push image lên ECR đã được tạo

Build stack thành công trước đó đã tạo repository; dùng lại repository đó, không cần StartBuild:

```bash
export REPOSITORY_URI="$(stack_output "$BUILD_STACK" WorkerRepositoryUri)"
export REGISTRY="${REPOSITORY_URI%%/*}"
printf 'Repository: %s\nTag: %s\n' "$REPOSITORY_URI" "$IMAGE_TAG"
```

URI phải trỏ tới account project/Sydney và repository `mango-fr-phat-worker`.
Nếu URI `None`, kiểm tra Outputs build stack trước khi tiếp tục.

```bash
aws ecr get-login-password --region ap-southeast-2 | docker login --username AWS --password-stdin "$REGISTRY"
docker tag "$LOCAL_IMAGE" "$REPOSITORY_URI:$IMAGE_TAG"
docker push "$REPOSITORY_URI:$IMAGE_TAG"
```

Đợi push hoàn tất rồi lấy digest:

```bash
export IMAGE_DIGEST="$(aws ecr describe-images --repository-name "$WORKER_NAME" --image-ids imageTag="$IMAGE_TAG" --query 'imageDetails[0].imageDigest' --output text)"
export WORKER_IMAGE="$REPOSITORY_URI@$IMAGE_DIGEST"
printf '%s\n' "$WORKER_IMAGE" > lab-private/worker-image.txt
printf 'build_method=local_docker\nplatform=linux/amd64\nimage=%s\n' "$WORKER_IMAGE" > lab-private/build-method.txt
```

Digest phải có dạng `sha256:...`; không deploy khi digest rỗng/None.
Việc build local dùng CPU/RAM của Mac; ECR lưu image và backend AWS vẫn có usage/chi phí.
[AWS ECR push workflow](https://docs.aws.amazon.com/AmazonECR/latest/userguide/docker-push-ecr-image.html).

## 7. Deploy worker với trigger tắt

Để tránh mất biến khi mở Terminal mới, bước này dùng script tự đọc lại cấu hình.
Không cần export lại `WORKER_STACK`, `DATA_BUCKET` hay tự định nghĩa `stack_output`.
Script dùng profile `mango-fault-lab`, region Sydney, stack `mango-fr-phat`,
và image digest đã lưu trong `lab-private/worker-image.txt`.

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
python3 experiments/fault_recovery/scripts/deploy_local_worker.py
```

Nếu session hết hạn: `aws login --profile mango-fault-browser`, rồi chạy script lại.
Script kiểm tra account/region của image, đọc Outputs, xác nhận image ở ECR và model ở S3,
rồi deploy baseline. Mọi AWS command đều truyền profile/region cụ thể.
Nếu stack runtime đã tồn tại với mapping đang bật, script dừng để bạn hoàn tất/tắt run cũ trước.
Nếu deploy lỗi, script dừng thay vì chạy tiếp waiter với các biến rỗng.

Muốn chỉ kiểm tra read-only trước: thêm `--dry-run` vào lệnh Python.
Không cần build/push lại image chỉ để dùng script deploy này.

**Xong khi:** stack runtime thành công, mapping `Disabled`, batch size `1`, partial batch response bật,
maximum concurrency `2`. Worker phải có memory `3008`, timeout `120s`, fault flag `0`.
Nếu gặp quota/permission của Lambda, đọc Events để xử lý; build local chỉ loại bỏ phụ thuộc CodeBuild.

Sau khi script báo `PASS`, nạp cấu hình và helper cho các lệnh F0–F3 tiếp theo:

```bash
source lab-private/runtime-env.sh
```

File được script tạo, chứa tên tài nguyên và helper `stack_output`/`deploy_worker`, không có access key/token.
Khi mở Terminal mới sau này, source lại file để có biến trong đúng terminal.

Kiểm tra model trên S3 mà worker thật sẽ tải (file test local thành công không thay thế S3 object):

```bash
aws s3api head-object --bucket "$MODEL_BUCKET" --key models/efficientnetb0-mango-diseases-weights.h5
```

Nếu chưa upload model, dùng file đã có:

```bash
aws s3 cp "$WEIGHTS_FILE" "s3://$MODEL_BUCKET/models/efficientnetb0-mango-diseases-weights.h5"
```

## 8. F0 — kiểm tra inference thật, không chèn lỗi

1. Đảm bảo server ở Terminal A vẫn chạy và mapping đang `Disabled`.
2. Mở **http://localhost:8000/**, đăng nhập, upload một ảnh nhỏ.
3. DevTools → Network → response **POST /predictions**, lấy `predictionId`.
4. Kiểm tra S3 upload đã trả 2xx, record mới trong DynamoDB đang `PENDING_UPLOAD`.
5. Trong Terminal B, thay UUID ví dụ bằng ID thật:

```bash
export PREDICTION_ID='THAY-BANG-UUID-THAT'
export RUN_ID="F0-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "lab-private/$RUN_ID"
aws dynamodb get-item --table-name "$TABLE_NAME" --consistent-read --key "{\"predictionId\":{\"S\":\"$PREDICTION_ID\"}}" > "lab-private/$RUN_ID/before.json"
aws lambda get-function --function-name "$WORKER_NAME" > "lab-private/$RUN_ID/function.json"
aws sqs get-queue-attributes --queue-url "$QUEUE_URL" --attribute-names All > "lab-private/$RUN_ID/queue-before.json"
aws sqs get-queue-attributes --queue-url "$DLQ_URL" --attribute-names All > "lab-private/$RUN_ID/dlq-before.json"
date -u +%Y-%m-%dT%H:%M:%SZ > "lab-private/$RUN_ID/start-utc.txt"
aws lambda update-event-source-mapping --uuid "$MAPPING_ID" --enabled
```

Mapping sẽ xử lý cả ảnh test cũ còn trong queue. Ghi rõ backlog nếu có; không coi cả batch là một request F0.
Không dùng `receive-message`/Poll source queue để xem message vì sẽ thay đổi receive count.

Chạy lệnh sau mỗi khi cần xem prediction, hoặc xem record trong DynamoDB Console:

```bash
aws dynamodb get-item --table-name "$TABLE_NAME" --consistent-read --key "{\"predictionId\":{\"S\":\"$PREDICTION_ID\"}}" > "lab-private/$RUN_ID/latest.json"
cat "lab-private/$RUN_ID/latest.json"
```

CloudWatch Console → Logs → Log groups → **/aws/lambda/mango-fr-phat-worker** để đọc lỗi/attempt/completion.
**F0 pass khi:** record `COMPLETED`, có prediction thật và log thành công. Frontend hết thời gian poll
thì kiểm tra DynamoDB/History, không upload lại để ép kết quả.

Sau khi đã thu evidence của F0, tắt mapping:

```bash
aws logs filter-log-events --log-group-name "/aws/lambda/$WORKER_NAME" --filter-pattern "\"$PREDICTION_ID\"" > "lab-private/$RUN_ID/worker-logs.json"
aws lambda update-event-source-mapping --uuid "$MAPPING_ID" --no-enabled
aws lambda get-event-source-mapping --uuid "$MAPPING_ID" --query State --output text
```

Đợi `Disabled` và invocation đang chạy kết thúc trước khi đổi cấu hình worker.

## 9. F1–F3 — test lỗi và recovery

Tiếp tục [mục 9–11 trong hướng dẫn thí nghiệm](AWS_SETUP_VI.md#9-chạy-từng-scenario-f0f3),
dùng website **http://localhost:8000/** thay cho website CloudFront.
Giữ các biến/helper ở Terminal B; không chạy lại mục build CodeBuild/hosting của tài liệu cũ.

Quy trình mỗi run:

1. Mapping `Disabled`; upload ảnh mới, lấy prediction ID mới và xác nhận `PENDING_UPLOAD`/object tồn tại.
2. Đặt `PREDICTION_ID`, `RUN_ID` theo run mới.
3. Cấu hình đúng một ca:

| Ca | Lệnh cấu hình khi mapping tắt | Kết quả cần đo |
|---|---|---|
| F1 | `deploy_worker 1 "$PREDICTION_ID" 1` | Lần 1 lỗi, retry rồi COMPLETED |
| F2 | `deploy_worker 1 "$PREDICTION_ID" 2` | Hai lần lỗi, sau đó COMPLETED |
| F3 | `deploy_worker 1 "$PREDICTION_ID" 5` | FAILED và xác nhận đúng message vào DLQ |

4. Đợi worker update xong, lưu cấu hình/trạng thái đầu run, rồi enable mapping.
5. Theo dõi ATTEMPT/FAULT_TEST/completed, trạng thái DynamoDB và DLQ; lưu log/UTC theo mục 10 hướng dẫn chính.
6. Thu đủ evidence rồi tắt mapping, đợi invocation kết thúc, gọi `deploy_worker 0 '' 0`.

Không cần rebuild Docker image chỉ để đổi fail attempts/allowlist.
Retry visibility giữ `720s`, nên F1 có thể cần hơn 12 phút cho chu kỳ retry; F3 có thể cần hơn một giờ.
Chưa quan sát đủ thì ghi INCOMPLETE, không ghi pass theo dự đoán.
Record FAILED chưa tự chứng minh message đã tới DLQ.

## 10. Kết thúc và dùng lại vào hôm khác

- Tắt mapping, tắt fault flag/allowlist theo mục 11 hướng dẫn chính.
- Server localhost dừng bằng `Ctrl+C` ở Terminal A. Dừng frontend không tự dừng AWS worker.
- Giữ digest/version model/source archive và ghi `build_method=local_docker` trong báo cáo.
- Khi không cần lab nữa, cleanup các stack/buckets/ECR theo mục 12 hướng dẫn chính;
  hosting stack đang rollback là stack lỗi riêng, kiểm tra Resources trước khi xóa.
- Không cần biến CodeBuild `BUILD_ID` cho phương án này.

Nếu mở Terminal mới sau khi deploy thành công: đăng nhập lại browser khi cần, khôi phục cấu hình bằng:

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
source lab-private/runtime-env.sh
```

Không tự chạy lại script deploy nếu chỉ đang muốn theo dõi run hiện tại.
Mở lại frontend bằng lệnh HTTP server ở mục 3.

## Các lỗi cần phân biệt

| Lỗi | Cách kiểm tra |
|---|---|
| Docker daemon chưa chạy | Mở Docker Desktop; `docker info` phải thành công. |
| Build/import TensorFlow lỗi | Giữ Dockerfile/requirements baseline, xem log build; xác nhận đang build linux/amd64. |
| H5 load lỗi | Gửi log mục 5.3 để kiểm tra Keras/shape/format; không tự đổi nhãn/model architecture. |
| ECR push access denied | Kiểm tra STS account, repository URI, login ECR và quyền push; session có thể hết hạn. |
| Lambda báo image manifest không hỗ trợ | Kiểm tra single architecture, build với provenance/sbom tắt và push đúng image/tag/digest. |
| Login redirect mismatch/CORS | Origin phải `http://localhost:8000`; callback `/callback/index.html`; chạy lại mục 2 nếu config đang là CloudFront/None. |
| Upload thành công nhưng pending | Kiểm tra mapping, S3 event, IAM worker và CloudWatch; khi mapping tắt thì pending là dự kiến. |

Tài liệu này đã được kiểm tra cú pháp lệnh và liên kết local; build Docker/load H5/push/deploy/inference thật
cần được bạn thực hiện và xác nhận qua output, không được xem là đã pass chỉ vì có hướng dẫn.
