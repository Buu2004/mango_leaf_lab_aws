# CloudFront bị yêu cầu xác minh account — xử lý và làm tiếp

**Muốn tiếp tục chạy cả inference/recovery không phụ thuộc CloudFront/CodeBuild?**
Làm theo [hướng dẫn frontend local + Docker build worker](SETUP_KHONG_CLOUDFRONT_VI.md).

Cập nhật 29/11/2026 từ lỗi thực tế bạn gửi. Resource lỗi là `WebsiteDistribution`:

```text
Your account must be verified before you can add new CloudFront resources.
To verify your account, please contact AWS Support and include this error message.
```

Đây là yêu cầu xác minh account từ CloudFront. Deploy lại cùng template, tạo project mới hay tăng
IAM permissions không tự xử lý được yêu cầu xác minh này. Lỗi không cho biết credit đã hết.
CodeBuild quota và CloudFront verification là hai vấn đề cần theo dõi riêng.

## 1. Gửi Support case xác minh CloudFront

Theo giao diện AWS Settings trong ảnh của bạn:

1. Mở [AWS Settings](https://settings.aws.com), đăng nhập identity chủ project.
2. Menu trái → **Support**.
3. Trong **Project support**, chọn **Create case**.
4. Nếu có project selector, chọn **Curiosity Unlocked**.
5. Điền **Subject** và **Description** theo mẫu bên dưới, đính kèm ảnh lỗi nếu muốn.
6. Bấm **Create case**. Lưu case ID và theo dõi phản hồi tại **Support**.

[AWS hướng dẫn Support cho Projects](https://docs.aws.amazon.com/accounts/latest/reference/access-aws-support.html).

Nếu dùng đường link Support Center mà thông báo lỗi chỉ ra:

1. Mở [AWS Support Center](https://console.aws.amazon.com/support/home#/).
2. Chọn **Create case** → **Account and billing**.
3. Chọn phân loại account verification/activation phù hợp với các lựa chọn thực tế trên màn hình.
4. Dùng cùng nội dung bên dưới, chọn phương thức liên hệ mà account cung cấp và submit.

Account/billing support có sẵn với Basic Support; không cần mua technical support chỉ để gửi
yêu cầu xác minh account này. Nếu không thấy form phù hợp, dùng Project support nêu trên và yêu cầu
chuyển tới bộ phận xác minh CloudFront.
[AWS về loại case và Basic Support](https://docs.aws.amazon.com/awssupport/latest/user/case-example.html).

**Subject:**

```text
Account verification required to create CloudFront distribution
```

**Description:**

```text
Hello AWS Support,

I am using my personal AWS project "Curiosity Unlocked" for an academic serverless application lab.
Project account ID: 236843345549
Project home region: ap-southeast-2 (Sydney)
CloudFormation stack: mango-fr-phat-hosting
Failed resource: WebsiteDistribution (AWS::CloudFront::Distribution)

CloudFront returns:
"Your account must be verified before you can add new CloudFront resources.
To verify your account, please contact AWS Support and include this error message."

Service: CloudFront
HTTP status: 403
Request ID: acca51b8-ad1b-4406-a110-633e0da3078a

Please help verify my project account for CloudFront, or let me know what account verification information is required.
I plan to create one distribution to serve a private S3 static website using Origin Access Control.

Thank you.
```

Mẫu này chỉ để bạn gửi; assistant chưa gửi case thay bạn. Nếu AWS yêu cầu tài liệu xác minh,
chỉ cung cấp qua kênh hỗ trợ chính thức. Không đưa password, MFA codes hoặc access keys vào mô tả case.
Không có thời gian duyệt được bảo đảm; theo dõi phản hồi của AWS.

## 2. Trong lúc chờ: chạy frontend trên Mac, backend vẫn trên AWS

Bạn vẫn có thể kiểm tra Cognito/API/S3 upload bằng website local. CloudFront chưa cần hoạt động.
Worker vẫn cần CodeBuild hoặc một image build hợp lệ trước khi chạy F0–F3.

### 2.1. Chuẩn bị session và main stack

Chạy từng lệnh trên Terminal. Nếu STS báo session hết hạn, chạy
`aws login --profile mango-fault-browser`, rồi kiểm tra STS lại.

```bash
cd /Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws
export AWS_PROFILE=mango-fault-lab
export AWS_REGION=ap-southeast-2
export AWS_DEFAULT_REGION=ap-southeast-2
export MANGO_LAB_REGION=ap-southeast-2
export AWS_PAGER=""
export MAIN_STACK=mango-fr-phat
aws sts get-caller-identity
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export SOURCE_BUCKET="mango-fr-phat-source-$ACCOUNT_ID-ap-southeast-2"
mkdir -p lab-private
```

### 2.2. Đảm bảo callback và CORS dùng localhost

```bash
sam deploy --template-file template.yaml --stack-name "$MAIN_STACK" --s3-bucket "$SOURCE_BUCKET" --s3-prefix sam --capabilities CAPABILITY_IAM --region ap-southeast-2 --no-confirm-changeset --no-fail-on-empty-changeset --parameter-overrides WebsiteOrigin=http://localhost:8000 CognitoCallbackUrl=http://localhost:8000/callback/index.html
```

Main stack chỉ cập nhật cấu hình cho origin/callback local. Nếu trước đó vẫn là localhost thì có thể không có changes.
Không chạy các lệnh dùng `SITE_URL=None` từ lần CloudFront lỗi.
Cognito cho phép callback HTTP trên localhost để test.
[AWS Cognito redirect URI](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html).

### 2.3. Tạo frontend config local, không cần hosting outputs

```bash
aws cloudformation describe-stacks --stack-name "$MAIN_STACK" --query 'Stacks[0].Outputs' > lab-private/main-outputs.json
python3 experiments/fault_recovery/scripts/prepare_lab.py website --local
python3 -m http.server 8000 --bind 127.0.0.1 --directory lab-private/website
```

Giữ Terminal server chạy. Mở **http://localhost:8000/** trên browser, giữ đúng hostname `localhost`
để khớp cấu hình origin/callback. Không mở trực tiếp file HTML qua `file://`.
Nếu port 8000 đã bị dùng, tắt server cũ hoặc chọn port khác và cập nhật đồng thời origin/callback/server;
không chỉ đổi URL browser.

### 2.4. Kiểm tra

1. Đăng ký/đăng nhập qua Cognito; callback phải về `http://localhost:8000/callback/index.html`.
2. Upload một ảnh nhỏ; ghi prediction ID và kiểm tra S3 upload trả 2xx.
3. Xem record trong DynamoDB; khi chưa có worker, `PENDING_UPLOAD` là trạng thái dự kiến.
4. Ghi ID test; chưa đánh dấu F0 pass, chưa thực hiện fault injection.

Đây là frontend local gọi backend AWS thật, không phải hosting public.
API/Cognito/S3/DynamoDB vẫn có usage AWS. Dừng server local bằng `Ctrl+C` khi không dùng.

## 3. Khi AWS xác minh xong

Sau khi AWS xác nhận CloudFront được phép dùng, xử lý stack hosting tạo lỗi:

1. Lưu Events và xem **Resources** của `mango-fr-phat-hosting`.
2. Xóa **stack hosting lỗi** trong CloudFormation, đợi `DELETE_COMPLETE`.
   Stack hosting chỉ quản lý CloudFront/OAC và website bucket policy; website bucket thuộc main stack.
   Giữ main/build stacks và buckets của lab.
3. Tạo lại hosting theo mục 2 của [checklist trong lúc chờ CodeBuild](TRONG_LUC_CHO_CODEBUILD_VI.md).
4. Khi có URL CloudFront thật, cập nhật main stack callback/CORS sang URL đó theo mục 3 của checklist.
5. Tạo lại config bằng `prepare_lab.py website` (không có `--local`), sync S3, kiểm tra đăng nhập trên URL HTTPS.

Việc CloudFront được xác minh không tự duyệt quota CodeBuild. Theo dõi request CodeBuild riêng;
khi image build và worker sẵn sàng mới chạy inference/recovery.
