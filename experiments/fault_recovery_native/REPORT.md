# Experiment 2 — Option A: Native Lambda Asynchronous Retry

## Trạng thái

**CONDITIONAL GO cho Option A.** Smoke test Sydney ngày 03/12/2026 đạt mục tiêu một lỗi và xác nhận được đường lưu lỗi cuối. A1 tự hồi phục sau **58,407968 giây**, thấp hơn ngưỡng 120 giây. A2 cũng hồi phục và A3 được lưu tại S3 destination sau khi hết retry. Cần đo lặp dưới tải và đo thêm cold start trước khi thay kiến trúc SQS. Lab dùng lại ảnh S3 từ ca F1 và build image Option A từ digest Option B đã đo.

Tiêu chí chính là A1 ghi COMPLETED trong tối đa **120 giây**, tính từ log NATIVE_FAULT lần đầu. AWS mô tả lần retry đầu của function error thường cách khoảng một phút, lần kế tiếp khoảng hai phút. Đây là hành vi dịch vụ để đối chiếu với log; thời gian thực tế có thể khác. [AWS Lambda async error handling](https://docs.aws.amazon.com/lambda/latest/dg/invocation-async-error-handling.html).

## Thiết kế và kiểm tra lease

Sơ đồ Option A chạy độc lập trong tài khoản cá nhân.

~~~
S3 intake riêng (uploads/native/)
  → Lambda worker riêng (async)
      → S3 model bucket hiện có (chỉ đọc H5)
      → DynamoDB riêng (claim, attempts, result)
      → S3 failure bucket riêng khi exhaust/expire
~~~

- Option B giữ S3 → SQS → worker → DynamoDB và SQS DLQ. Option A thêm bucket intake riêng, permission theo bucket ARN và account, và worker chỉ chấp nhận bốn ID đã tạo. Upload một ảnh vào bucket riêng chỉ khớp notification của Option A. Failure bucket không khai báo notification. Không thay notification trên data bucket chính và không cập nhật mapping SQS cũ.
- Dockerfile kế thừa image Option B theo digest người dùng đã chạy, thêm native entry point. Giữ EfficientNetB0, TensorFlow/Keras, H5, x86_64, 3.008 MiB và timeout 120 s. Model bucket được kiểm tra quyền sở hữu, ETag và kích thước khi preflight. Image mới nằm ở repository riêng.
- Worker hiện có dùng conditional claim, lease 600 s, token chủ sở hữu và conditional complete/failure. Option A giữ các điều kiện theo đúng object, trạng thái và lease. UpdateItem cấp claim, tăng attempt count và ghi dấu thời gian cùng lúc. Lỗi được ghi RETRYING hoặc FAILED ở attempt 3, giải phóng lease bằng conditional update theo token rồi ném lại để Lambda nhận function error.
- Worker ràng buộc lần claim đầu với S3 sequencer và async Lambda Request ID. Retry cùng request dùng chung Request ID, nhưng mỗi invocation có timestamps và REPORT riêng. Delivery có Request ID khác hoặc sequencer khác sẽ không lấy lease hoặc ghi lại kết quả. Nếu lỗi ghi DynamoDB hoặc runtime dừng đột ngột, transaction giải phóng lease có thể chưa chạy; ca hard timeout chưa nằm trong phạm vi smoke này. [CloudWatch Lambda logs](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-cloudwatchlogs-view.html), [Phân biệt retry với duplicate invocation](https://repost.aws/knowledge-center/lambda-function-duplicate-invocations).
- EventInvokeConfig của $LATEST đặt MaximumRetryAttempts=2, MaximumEventAgeInSeconds=3600 và S3 on-failure. Collector yêu cầu bản ghi A3 có request ID đúng, RetriesExhausted và approximateInvokeCount=3. Trạng thái FAILED do ứng dụng ghi là một bằng chứng khác với sự kiện destination đã được lưu. [AWS async invocation destinations](https://docs.aws.amazon.com/lambda/latest/dg/invocation-async-retain-records.html).

## Quan sát khi triển khai

Lần deploy đầu CloudFormation rollback vì Lambda từ chối quyền ghi S3 destination giới hạn theo prefix. Lần deploy lại đã thành công khi quyền PutObject được giới hạn theo đúng bucket lưu lỗi và account. Phiên bản image đã push được dùng lại. Bản chụp lỗi ban đầu nằm ở evidence/initial-deploy-failure.json.

A0 có một INIT_REPORT Phase init, Status timeout, khoảng 10 giây. Sau đó handler chạy một lần và hoàn thành; REPORT tính 110.972 ms billed. Độ trễ ban đầu có thể ảnh hưởng trải nghiệm upload dù recovery A1 đạt mục tiêu. A1 ghi RETRYING lúc 07:38:43 UTC và hoàn thành khoảng 07:39:41 UTC. Hai lần thực thi dùng cùng request ID và sequencer. Từ lỗi đến retry là 58,165151 s, từ ATTEMPT thứ hai đến kết quả là 0,242817 s. A1 dùng cùng log stream với A0, phù hợp với việc execution environment đã khởi động. So với F1, A1 phục hồi nhanh hơn khoảng 666,48 s trong hai ca đã đo. A2 chờ 65,184786 s từ lỗi đầu đến retry đầu. Hai ATTEMPT cuối cách nhau 130,204413 s, và lần xử lý thành công mất 0,255273 s.

## Smoke test và acceptance

| Ca | Lỗi dự kiến | Kết quả mong đợi | Kết quả đo |
|---|---:|---|---|
| A0 | 0 | COMPLETED ở attempt 1, 1 REPORT | COMPLETED ở lần 1; 122,651769 s E2E, 5,141466 s từ ATTEMPT tới kết quả |
| A1 | 1 | RETRYING → COMPLETED ở attempt 2, recovery ≤ 120 s | COMPLETED ở lần 2; recovery 58,407968 s, đạt mục tiêu |
| A2 | 2 | Hai lần RETRYING → COMPLETED ở attempt 3 | COMPLETED ở lần 3; recovery 195,644472 s |
| A3 | 3 | RETRYING hai lần, FAILED lần 3, có destination record | FAILED ở lần 3 sau 186,363768 s; S3 có RetriesExhausted |

Chạy một case mỗi lần, tạo bốn UUID với cùng một bộ bytes ảnh. Runner gửi PutObject đúng một lần cho mỗi ID với If-None-Match: *. Khi upload trả lỗi hoặc bị gián đoạn sau khi ghi submission marker, thu evidence và kiểm tra S3 cùng DynamoDB trước mọi quyết định. Không cho runner tự upload lại. AWS xử lý và retry độc lập với terminal.

Trong lần chạy này, mỗi upload chỉ được gửi một lần. A0, A1 và A2 đều cho nhãn Healthy. A3 ghi FAILED lúc 07:47:57.338929 UTC; invocation record có timestamp 07:47:57.468 UTC, condition RetriesExhausted và approximateInvokeCount=3. Collector đọc được bản ghi lúc 07:48:34.034036 UTC, với bucket, object key và Request ID khớp log.

Runner kiểm tra case trước có smoke_ok trước khi nhận case kế tiếp. Gate dùng chuỗi attempt, lỗi, trạng thái đã ghi vào bảng, sequencer, Request ID, số REPORT và dấu hiệu trùng delivery. Retry nhanh bất thường hoặc invocation phụ cần được điều tra trước ca tiếp theo. A1 target được ghi riêng; nếu recovery vượt 120 s nhưng retry thực sự hoạt động và state nhất quán thì vẫn có thể đo A2/A3 trong phạm vi đã chốt. Log toàn cửa sổ test có **9 dòng REPORT** khớp đúng bốn prediction, không có dấu hiệu duplicate. Tổng billed duration **111.651 ms**, tương đương **327,9748125 GB-s** ở 3.008 MiB. Đây là usage Lambda quy được từ log. Các metric CloudWatch theo phút và chi phí thực tế chưa nằm trong phép đo này.

## Khởi động lại từ Mac

Chạy từ gốc repo. Runner có thể lấy lại object S3 của F1 nếu còn trong lifecycle, rồi đóng băng bytes ảnh và cấp UUID cho bốn ca khi prepare lần đầu. Nếu object đã hết hạn, truyền đường dẫn một ảnh JPG/PNG/WebP local vào cuối lệnh prepare.

~~~zsh
aws login --profile mango-fault-browser --region ap-southeast-2
.venv/bin/python experiments/fault_recovery_native/lab.py preflight
~~~

Nếu preflight trả baseline image và model bucket đúng, tiến hành từng block. Preflight thất bại hoặc có baseline drift thì dừng. Bật Docker Desktop trước deploy. Script gọi Docker buildx, AWS CLI, jq và Python boto3 từ .venv.

~~~zsh
.venv/bin/python experiments/fault_recovery_native/lab.py prepare
bash experiments/fault_recovery_native/aws-lab.sh deploy
~~~

Gửi A0 và thu evidence. Mỗi lệnh collect chỉ đọc AWS. Có thể chạy lại collect khi logs chưa xuất đủ.

~~~zsh
.venv/bin/python experiments/fault_recovery_native/lab.py submit A0
.venv/bin/python experiments/fault_recovery_native/lab.py collect A0
~~~

Chỉ khi A0 có smoke_ok=true, gửi và thu A1.

~~~zsh
.venv/bin/python experiments/fault_recovery_native/lab.py submit A1
.venv/bin/python experiments/fault_recovery_native/lab.py collect A1
~~~

Ở A1, đợi worker retry rồi chạy collect lại nếu đang RETRYING hoặc thiếu REPORT. Khi A1 có smoke_ok=true và log/usage đúng như dự kiến, làm tương tự cho A2. Chỉ chạy A3 sau khi A2 đã kiểm chứng. A3 cần thấy destination record trước khi chốt. Nếu hết terminal, đăng nhập lại khi cần rồi dùng collect, giữ nguyên plan và ID.

~~~zsh
.venv/bin/python experiments/fault_recovery_native/lab.py submit A2
.venv/bin/python experiments/fault_recovery_native/lab.py collect A2
# Gửi A3 sau khi A2 đã được kiểm chứng
.venv/bin/python experiments/fault_recovery_native/lab.py submit A3
.venv/bin/python experiments/fault_recovery_native/lab.py collect A3
~~~

### Evidence sinh ra

- evidence/baseline-before.json lưu worker digest, queue/mapping, notification và model fingerprint. evidence/native-configuration.json lưu worker, event config và S3 notifications.
- evidence/Ax/ lưu submission, DynamoDB item, log thô, summary và terminal-failure.json nếu có record destination. Raw evidence nằm ngoài Git theo .gitignore. Chỉ chia sẻ các trường đã chọn.
- evidence/complete-window-cloudwatch.json và evidence/complete-window-summary.json đối chiếu các REPORT toàn cửa sổ. results.csv và recovery-timeline.svg lưu số đo và biểu đồ. E2E dùng mốc S3 eventTime đến DynamoDB completedAt; upload start và thời điểm client CLI xác nhận PutObject được giữ riêng. A3 dùng số giây từ lỗi đầu đến FAILED và ghi thời điểm quan sát destination riêng.
- Billed duration dùng từng REPORT của từng invocation, cộng đúng các retry mặc dù Request ID lặp. GB-s = billed milliseconds / 1000 × (3008 / 1024). Tách số log duplicate, delivery count và Request ID. Báo mức chắc chắn khi CloudWatch chưa thu đủ các dòng hoặc thiếu quan sát sau run.

## So sánh hai phương án

| Metric | Option A: Native Lambda Retry | Option B: Existing SQS Recovery |
|---|---|---|
| First retry waiting time | 58,165151 s trong A1 | 720,44 s trong F1 |
| Single-fault recovery time | 58,407968 s; đạt target ≤ 120 s | 724,89 s |
| Two-fault recovery time | 195,644472 s | 1.449,36 s |
| Maximum function-error retries | 2 theo snapshot cấu hình AWS | maxReceiveCount=5, tương ứng tối đa 4 lần giao lại theo cấu hình baseline |
| Persistent failure handling | A3 FAILED sau 186,363768 s và đã xác minh S3 RetriesExhausted | F3 FAILED và có message trong SQS DLQ |
| Worker billed duration | A0 110.972 ms, A1 277 ms, A2 331 ms, A3 71 ms | F1 log UUID thiếu REPORT; F2 có 3 REPORT tổng 13.685 ms |
| Infrastructure complexity | Thêm async config, attempt state và failure destination. Option A smoke có bucket/bảng riêng | SQS, DLQ, mapping, visibility và lease |
| Frontend polling compatibility | A1 E2E từ sự kiện S3 59,735175 s, trong cửa sổ 180 s. A2 E2E 196,733572 s, vượt cửa sổ đó. Frontend thật chưa trỏ tới bảng Option A | F1 vượt cửa sổ poll khoảng 180 s, History dùng để đọc muộn |

Một mẫu mỗi ca là smoke test. A0 E2E 122,65 s cho thấy cold start có thể khiến người dùng chờ lâu ngay cả khi không có lỗi chủ động. Cần lặp cold/warm, tăng tải có kiểm soát và kiểm tra UX History trước khi đặt recovery SLA hoặc đổi luồng production.

## Dừng thử nghiệm và cleanup

Lần chạy ngày 03/12/2026 đã tắt notification intake và fault flag. Sau khi đối chiếu và lưu bằng chứng cục bộ, hai stack mango-fr-phat-native và mango-fr-phat-native-image đều đạt DELETE_COMPLETE. Preflight sau cleanup xác nhận digest worker, cấu hình mapping SQS, queue, notification và model bucket khớp snapshot trước test. evidence/shutdown.txt và evidence/baseline-after-check.json lưu kết quả đối chiếu.

Các bước dưới đây dùng khi tái lập một lượt test mới.

Khi đã lưu evidence và không có case còn đang chờ, tắt trigger và fault flag bằng lệnh dưới. Script đọc lại baseline để đối chiếu mapping, queue, notification và model. Nếu cần dừng vì hoạt động bất thường, dừng submit ngay; việc tắt fault flag có thể ảnh hưởng event đã được xếp hàng, nên đánh dấu ca bị dừng và giữ evidence cũ.

~~~zsh
bash experiments/fault_recovery_native/aws-lab.sh disable
~~~

Sau khi xác nhận notification intake rỗng và flag 0, giữ local evidence. Xóa riêng tài nguyên thử khi đã đối soát xong. Nếu ca đã bị dừng hoặc có invocation chưa xác định, giữ failure destination trong ít nhất cửa sổ async event age 3.600 s tính từ upload cuối cộng timeout 120 s, rồi kiểm tra log và xuất evidence trước khi xóa.

1. Vào S3 Console tại Sydney. Chỉ làm trống đúng **hai bucket Option A** được in bởi lệnh disable, một intake và một failure destination. Giữ nguyên các bucket có trước của lab.
2. Vào CloudFormation tại Sydney. Xóa stack **mango-fr-phat-native** và chờ DELETE_COMPLETE. EventInvokeConfig phụ thuộc failure bucket, nên stack loại bỏ cấu hình destination trước khi xóa bucket. Trong thời gian làm trống bucket ban đầu, bucket vẫn tồn tại dưới quyền sở hữu lab.
3. Xóa stack **mango-fr-phat-native-image** để xóa riêng image repository của Option A. Mã nguồn và evidence local vẫn dùng được cho báo cáo.
4. Chạy lại preflight và kiểm tra baseline không drift. Không xóa hoặc redeploy stack mango-fr-phat hay mango-fr-phat-runtime.

Các file nguồn Option A nằm trong thư mục này. Xóa thư mục chỉ khi không còn cần mã nguồn và evidence local. Các file worker/infra Option B đã có được giữ nguyên.
