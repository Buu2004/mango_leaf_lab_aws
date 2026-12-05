# Các bước làm tiếp trong lúc chờ quota CodeBuild

Cập nhật 29/11/2026, theo trạng thái bạn đã gửi:

- Main stack/backend đã deploy để đi tới bước upload model và build.
- Source archive đã upload vào S3.
- Stack `mango-fr-phat-build` đã tạo thành công.
- CodeBuild chưa bắt đầu build: `Cannot have more than 0 builds in queue for the account`.
- Bạn đã gửi yêu cầu tăng quota; chưa có bằng chứng quota đã được duyệt.

**Việc làm tiếp: hoàn tất hosting frontend, đăng nhập và upload; sau đó quay lại build worker khi quota được duyệt.**
Chưa chạy mục 7 (worker) hay mục 9 (F0–F3) của hướng dẫn chính.
Bạn không cần tạo lại backend, source bucket hoặc build stack.

## 1. Kiểm tra session và chuẩn bị biến

Dùng Terminal tại repo, chạy từng lệnh. Nếu một lệnh lỗi, xử lý lỗi trước khi chạy lệnh tiếp theo.
Mỗi command dưới đây nằm trên một dòng để tránh lỗi copy.

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
export AWS_PROFILE=mango-fault-lab
export MANGO_LAB_REGION=ap-southeast-2
export AWS_REGION=ap-southeast-2
export AWS_DEFAULT_REGION=ap-southeast-2
export AWS_PAGER=""
aws sts get-caller-identity
```

STS phải trả account của project bạn đã xác nhận. Nếu báo session expired, chạy:

```bash
aws login --profile mango-fault-browser
aws sts get-caller-identity --profile mango-fault-lab
```

Chọn project **Curiosity Unlocked** khi browser mở. Sau khi STS thành công, chạy:

```bash
export LAB=mango-fr-phat
export MAIN_STACK="$LAB"
export BUILD_STACK="$LAB-build"
export HOSTING_STACK="$LAB-hosting"
export WORKER_STACK="$LAB-runtime"
export WORKER_NAME="$LAB-worker"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export ACCOUNT_ID
export SOURCE_BUCKET="$LAB-source-$ACCOUNT_ID-$AWS_REGION"
mkdir -p lab-private
aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
export WEBSITE_BUCKET="$(aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query "Stacks[0].Outputs[?OutputKey=='WebsiteBucketName'].OutputValue | [0]" --output text)"
export API_URL="$(aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query "Stacks[0].Outputs[?OutputKey=='ApiBaseUrl'].OutputValue | [0]" --output text)"
printf 'Website bucket: %s\nAPI: %s\n' "$WEBSITE_BUCKET" "$API_URL"
curl --fail "$API_URL/health"
```

**Xong bước này khi:** tên website bucket/API có giá trị thật, health trả `healthy`.
Nếu biến rỗng hoặc `None`, dừng và xem Outputs của main stack trong CloudFormation.

## 2. Deploy hosting frontend

Đây là phần tương ứng mục 8 của [hướng dẫn chính](AWS_SETUP_VI.md), được đưa lên trước worker.
Các lệnh tạo CloudFront distribution và bucket policy cho website bucket đã có; vẫn có usage/chi phí AWS.

```bash
aws cloudformation deploy --template-file infra/frontend-hosting.yaml --stack-name "$HOSTING_STACK" --no-fail-on-empty-changeset --parameter-overrides WebsiteBucketName="$WEBSITE_BUCKET"
```

**Chỉ khi lệnh deploy báo thành công**, chạy block lấy Outputs bên dưới.
Nếu deploy báo `ROLLBACK_COMPLETE`, dừng tại đây và làm mục 2.1 trước.

```bash
export SITE_URL="$(aws cloudformation describe-stacks --stack-name "$HOSTING_STACK" --query "Stacks[0].Outputs[?OutputKey=='SiteURL'].OutputValue | [0]" --output text)"
export DISTRIBUTION_ID="$(aws cloudformation describe-stacks --stack-name "$HOSTING_STACK" --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDistributionId'].OutputValue | [0]" --output text)"
aws cloudfront wait distribution-deployed --id "$DISTRIBUTION_ID"
printf 'Website URL: %s\nDistribution: %s\n' "$SITE_URL" "$DISTRIBUTION_ID"
```

**Xong bước này khi:** hosting stack hoàn tất, có URL dạng `https://....cloudfront.net`, distribution deployed.
Website có thể chưa hiển thị vì chưa upload frontend ở bước 4.
Nếu waiter hết thời gian nhưng console còn In progress, kiểm tra CloudFront status rồi chạy lại waiter;
không tạo distribution thứ hai để thay thế.

### 2.1. Nếu hosting stack đang ROLLBACK_COMPLETE

**Lỗi đã xác định trên account của bạn:** CloudFront yêu cầu account verification.
Làm theo [hướng dẫn gửi Support case và chạy frontend localhost](CLOUDFRONT_VERIFICATION_VI.md)
để đi tiếp trong lúc chờ; không cần retry CloudFront liên tục.

Lỗi này nghĩa là lần tạo stack trước thất bại và đã rollback; lệnh deploy lại không cung cấp
nguyên nhân ban đầu. `SITE_URL=None`, distribution ID `None` và waiter `NoSuchDistribution`
chỉ là lỗi kéo theo khi stack không có Outputs hợp lệ.

**Trước hết đọc nguyên nhân, chưa xóa stack hay tạo thêm distribution:**

```bash
aws cloudformation describe-stack-events --stack-name mango-fr-phat-hosting --profile mango-fault-lab --region ap-southeast-2 --query "StackEvents[?ResourceStatus=='CREATE_FAILED'].{Resource:LogicalResourceId,Type:ResourceType,Reason:ResourceStatusReason}" --output table
```

Tìm lỗi của resource thực (ví dụ WebsiteDistribution/WebsiteOriginAccessControl/WebsiteCloudFrontReadPolicy)
có lý do cụ thể; dòng `Resource creation cancelled` thường là hậu quả của resource khác thất bại.
Gửi output để xác định lỗi IAM, quota, account verification hay cấu hình; không suy ra đó là cùng lỗi CodeBuild.

Hoặc vào **CloudFormation → region Sydney → Stacks → mango-fr-phat-hosting → Events**,
tìm các dòng **CREATE_FAILED** và đọc **Status reason**.
[AWS hướng dẫn đọc stack events](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/view-stack-events.html).

Lưu evidence trước khi thực hiện recovery:

```bash
aws cloudformation describe-stack-events --stack-name mango-fr-phat-hosting --profile mango-fault-lab --region ap-southeast-2 > lab-private/hosting-failed-events.json
```

Sau khi xác định và xử lý nguyên nhân, recovery cho stack tạo mới ở trạng thái ROLLBACK_COMPLETE
thường cần xóa stack lỗi rồi tạo lại. Chỉ xử lý stack hosting, kiểm tra Resources/Events và các tài nguyên
còn lại trước khi xóa. Không xóa main stack hoặc website/data/model bucket để xử lý lỗi này.
Chưa chạy mục 3/CORS nếu `SITE_URL` còn `None` hoặc rỗng.

## 3. Kết nối Cognito và CORS với website mới

Chạy SAM update **main stack hiện có**, giữ tên stack như cũ:

```bash
sam deploy --template-file template.yaml --stack-name "$MAIN_STACK" --s3-bucket "$SOURCE_BUCKET" --s3-prefix sam --capabilities CAPABILITY_IAM --region "$AWS_REGION" --no-confirm-changeset --no-fail-on-empty-changeset --parameter-overrides WebsiteOrigin="$SITE_URL" CognitoCallbackUrl="$SITE_URL/callback/index.html"
```

**Xong bước này khi:** update thành công. Template sẽ cập nhật Cognito callback/logout URL,
API CORS và S3 POST CORS theo `SITE_URL`. Không tạo main stack tên mới.

## 4. Tạo config frontend riêng và upload website

```bash
aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
aws cloudformation describe-stacks --stack-name "$HOSTING_STACK" --query 'Stacks[0].Outputs' > lab-private/hosting-outputs.json
python3 experiments/fault_recovery/scripts/prepare_lab.py website
aws s3 sync lab-private/website/ "s3://$WEBSITE_BUCKET/" --exclude DEPLOY_CHECKLIST.txt --cache-control 'no-cache'
aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION_ID" --paths '/*'
printf '%s\n' "$SITE_URL"
```

**Xong bước này khi:** mở URL vừa in ra, thấy giao diện Mango Leaf Lab của bạn.
Nếu đang thấy trang cũ, đợi invalidation hoàn tất rồi reload.

## 5. Kiểm tra đăng nhập và một lần upload

1. Mở `SITE_URL` trong browser.
2. Chọn **Sign in**, đăng ký bằng email của bạn nếu chưa có Cognito user.
3. Xác nhận email, đăng nhập, kiểm tra quay lại workspace.
4. Mở DevTools → **Network** để quan sát request.
5. Upload **một ảnh** JPG/PNG/WebP nhỏ hơn 5 MiB.
6. Kiểm tra `POST /predictions` trả `201`, ghi lại `predictionId` và `upload.fields.key`.
7. Kiểm tra request POST tới S3 trả `2xx`.
8. Trong AWS Console → DynamoDB → Tables → bảng `mango-fr-phat-predictions` → **Explore table items**,
   tìm record theo `predictionId`. Record dự kiến còn `PENDING_UPLOAD` khi chưa có worker.
9. S3 → data bucket của lab → tìm object theo key đã ghi để xác nhận file tồn tại.

**Dừng ở đây:** chưa có worker nên chưa có kết quả phân loại; frontend có thể hết thời gian poll.
Đây chỉ là kiểm tra đăng nhập/API/upload, không phải F0 thành công.
Không upload nhiều lần để chờ kết quả. Đừng poll/receive message từ source SQS queue bằng tay,
vì thao tác đó có thể tăng receive count trước khi thí nghiệm bắt đầu.

Ảnh thử sẽ tạo message chờ trong queue. Ghi lại ID này; sau khi có worker, có thể dùng chính request đó
cho baseline nếu object/record/message còn tồn và receive count chưa bị thao tác kiểm tra làm lệch.
Nếu thời gian chờ quá lâu, source queue giữ message 4 ngày và uploads có lifecycle 7 ngày;
hãy kiểm tra lại trước khi dùng hoặc tạo một prediction mới cho F0.

## 6. Theo dõi yêu cầu quota

1. AWS Console → **Service Quotas**, region Sydney.
2. **AWS services → AWS CodeBuild → Request history**.
3. Mở request bạn đã gửi, xem status và applied quota.
4. Nếu có support case, theo dõi thông tin AWS phản hồi trong case.

`Pending`/`Quota requested` nghĩa là chưa thể suy ra đã có capacity.
Chỉ tiếp tục khi request được duyệt và quota áp dụng đã cập nhật; AWS có thể duyệt, từ chối hoặc duyệt một phần,
không có thời điểm duyệt cố định được bảo đảm.
[Quy trình quota chính thức](https://docs.aws.amazon.com/servicequotas/latest/userguide/request-quota-increase.html).

Không cần gửi lại nhiều request giống nhau. Nếu bị từ chối hoặc có hạn chót gấp,
liên hệ Support theo case hiện có để hỏi effective capacity và account eligibility.

## 7. Khi quota được duyệt, quay lại đâu?

1. Quay lại [mục 6.1 của hướng dẫn chính](AWS_SETUP_VI.md#61-nếu-startbuild-báo-queue-limit-bằng-0),
   chạy block **Tiếp tục sau khi xử lý quota** để start build; không tạo lại build stack/source bucket.
2. Chờ CodeBuild `SUCCEEDED`, lưu image digest ở mục 6.2.
   Giữ `IMAGE_TAG` đã cấu hình trong build project. Nếu mở Terminal mới, lấy lại bằng lệnh:

   ```bash
   export IMAGE_TAG="$(aws codebuild batch-get-projects --names "$BUILD_STACK" --query "projects[0].environment.environmentVariables[?name=='IMAGE_TAG'].value | [0]" --output text)"
   export REPOSITORY_URI="$(aws cloudformation describe-stacks --stack-name "$BUILD_STACK" --query "Stacks[0].Outputs[?OutputKey=='WorkerRepositoryUri'].OutputValue | [0]" --output text)"
   ```

3. Mục 7: deploy worker với fault flag `0`, mapping `Disabled`.
   Nếu đã mở terminal mới, lấy lại các biến data/model/table/queue ở mục 4 hướng dẫn chính
   bằng phần đọc Outputs; không chạy lại block tạo source bucket.
4. Mục 8 frontend đã làm xong thì không cần làm lại, trừ khi bạn thay cấu hình.
5. Mục 9: kiểm tra request baseline, bật mapping đúng quy trình, chạy F0 trước rồi F1–F3.

Trong thời gian chờ, ECR/S3/CloudWatch và các dịch vụ đã deploy vẫn có thể có usage.
Giữ budget cảnh báo và kiểm tra Bills; chưa cần tạo thêm tài nguyên build để thử quota.
