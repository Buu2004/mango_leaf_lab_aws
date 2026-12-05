# Local validation — 24/11/2026

## Helper deploy độc lập shell state — 29/11/2026

Thêm `scripts/deploy_local_worker.py` để đọc image đã lưu, lấy Outputs và deploy baseline bằng AWS CLI
với profile/region tường minh, sau đó sinh `lab-private/runtime-env.sh` để source cho F0–F3.

```text
python3 -m unittest discover -s experiments/fault_recovery/scripts -p test_deploy_local_worker.py -v
Ran 6 tests
OK
```

Các AWS subprocess được mock. Kiểm tra deployment parameters khi không có shell variables,
region/profile tường minh, không dùng credentials env cũ, dry-run không deploy,
chặn image sai account/digest thiếu, chặn mapping đang bật và dừng khi deploy thất bại.
File môi trường sinh ra đã được kiểm tra bằng `zsh -n` và source trong shell test.
Chưa chạy helper này với AWS thật; không thay đổi image worker.

## Cập nhật hướng dẫn identity — 28/11/2026

Đã đối chiếu tài liệu AWS cho IAM user, Builder ID/Project cá nhân, MFA,
browser CLI login và credential_process; liên kết nguồn đặt tại từng phần của
[AWS_IDENTITY_TUNG_BUOC_VI.md](AWS_IDENTITY_TUNG_BUOC_VI.md).
Đã kiểm tra link local và cú pháp zsh cho code blocks trong hướng dẫn identity, setup và checklist.
Không đăng nhập console của người dùng, không tạo identity/policy/role và không gọi lệnh AWS thực.
Tên nút được đối chiếu theo tài liệu, không phải ảnh chụp trực tiếp account của người dùng.
Hướng dẫn đã lược bỏ nhánh SSO của trường, invitation/team sharing và các thao tác organization;
chỉ giữ hai giao diện account cá nhân cùng quy trình đăng nhập browser.

## Cập nhật model — 28/11/2026

Đã kiểm tra file `model_mango_disease.h5` người dùng cung cấp bằng `file`, `shasum` và h5py
trong virtualenv tạm. Không thay đổi nội dung H5.

- SHA-256: `ea8d791ca72d669903982f74147cc740b8d0b4f94bb59c3abd2c52f8d725b219`.
- HDF5 weights-only; không có root attribute `model_config`.
- Metadata: Keras `2.9.0`, backend `tensorflow`; 320 datasets.
- Nhóm backbone `efficientnetb0`; BN head có 1280 phần tử.
- Dense head kernel `(1280, 256)`, output kernel `(256, 8)`, output bias `(8,)`.

Các shape head khớp với source hiện tại. Chưa kiểm tra load toàn bộ model/inference bằng TensorFlow,
thứ tự tên nhãn, preprocessing hoặc độ chính xác. Không chạy lại bộ tests ngày 24/11 trong lần cập nhật
tài liệu này; code runtime không thay đổi. Không gọi AWS.

Hướng dẫn đã dùng đúng đường dẫn model và checksum ở mục 5; checklist cho người dùng tại
[BAT_DAU_TU_DAY_VI.md](BAT_DAU_TU_DAY_VI.md).

## Kết quả chuẩn bị lab ngày 24/11/2026

Đã kiểm tra trong quá trình chuẩn bị hướng dẫn AWS lab. Không có AWS deployment hoặc live measurement.

## Worker control flow

Môi trường: Python 3.13.2, boto3 1.44.10; virtualenv tạm ngoài repository.

```text
python experiments/fault_recovery/scripts/run_unit_tests.py
Ran 20 tests in 0.010s
OK
```

Runner thay module inference/model bằng mock trước khi import worker. Toàn bộ AWS calls trong tests được mock.
Bao gồm 12 tests cũ và 8 tests mới: recovery sau 1/2 lỗi, thất bại đủ 5 lần,
prediction ngoài allowlist, duplicate completed, mặc định tắt, allowlist rỗng và cấu hình attempt không hợp lệ.
Các exception in ra trong test lỗi là có chủ đích.
Không kiểm tra TensorFlow, ảnh/H5 thật, DynamoDB conditional writes thật hoặc SQS redrive thật.

## Templates và deployment artifacts

```text
cfn-lint 1.61.0
cfn-lint -r ap-southeast-2 -t template.yaml infra/worker-build.yaml infra/worker-runtime.yaml infra/frontend-hosting.yaml
Exit code: 0; no diagnostics
```

Đã kiểm tra thêm:

- Python compile cho handler, tests và hai scripts mới: pass.
- Archive tạo từ file allowlist: có buildspec/worker/model code; không chứa H5 hoặc Python cache: pass.
- Tạo frontend từ stack-output fixtures: dùng API/Cognito/client của fixtures, có callback asset,
  không sửa config frontend gốc; chạy lại cho cùng kết quả: pass.
- Cú pháp các bash code blocks trong `AWS_SETUP_VI.md` với `zsh -n`: pass.
- `git diff --check`: pass.

## Chưa chạy

- AWS CLI/SAM deploy và kiểm tra IAM/quota/account thực.
- CodeBuild Docker build và load trained H5.
- Đăng nhập Cognito/upload qua CloudFront thật.
- F0/F1/F2/F3 live, recovery time, message vào DLQ hoặc cleanup thật.

Các bước trên cần người dùng thực hiện theo [AWS_SETUP_VI.md](AWS_SETUP_VI.md).
Không dùng kết quả unit tests hay template lint làm số liệu reliability của hệ thống chạy trên AWS.
