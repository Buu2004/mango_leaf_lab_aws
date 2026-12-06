# Báo cáo thí nghiệm fault recovery của AWS Lambda worker

**Ngày thực hiện:** 29/11/2026. **Ngày kiểm tra và tổng hợp:** 30/11/2026. Tất cả mốc thời gian trong báo cáo dùng UTC, trừ khi ghi rõ.

## 1. Mục tiêu và kết quả chính

Thí nghiệm kiểm tra khả năng phục hồi của pipeline S3 → SQS → Lambda inference → DynamoDB khi một request gặp lỗi xử lý liên tiếp. Một request được chèn lỗi có kiểm soát ở các lần nhận SQS 1–10; lỗi được ngừng ở lần nhận 11 để worker thực hiện inference thật.

**Kết quả đo:** CloudWatch ghi nhận đúng **10 log `FAULT_TEST`**, **11 log `ATTEMPT`** với receive count liên tục từ 1 đến 11. Prediction đạt **`COMPLETED`** ở lần nhận 11, nhãn dự đoán `Healthy`. Recovery time từ lỗi chủ động đầu tiên tới `completedAt` là **7.209,036893 giây**, tương đương **2 giờ 0 phút 9,04 giây**.

Đây là **một request chịu 10 lần lỗi**, không phải 10 request độc lập. Kết quả chứng minh một ca recovery thành công trong cấu hình thử nghiệm; không đủ để khẳng định reliability tổng quát hoặc tỷ lệ thành công thống kê của ứng dụng.

## 2. Kiến trúc và môi trường

```text
Frontend localhost trên Mac → Cognito / API Gateway / API Lambda
                                    ↓
                              S3 upload bucket
                                    ↓ ObjectCreated
                                   SQS
                                    ↓
                    Lambda worker (TensorFlow inference)
                        ↓ đọc ảnh và model từ S3
                        ↓ ghi kết quả vào DynamoDB
```

Frontend chạy local vì CloudFront của account yêu cầu xác minh. Image worker được build bằng Docker trên Mac và push vào ECR vì CodeBuild chưa có quota chạy build. Các lần inference, retry, lưu ảnh và lưu kết quả đều diễn ra trên AWS. Việc đóng frontend/Terminal sau khi submit không dừng SQS–Lambda.

| Thuộc tính | Cấu hình |
|---|---|
| Region | Sydney, `ap-southeast-2` |
| Main / runtime stack | `mango-fr-phat` / `mango-fr-phat-runtime` |
| Worker | `mango-fr-phat-worker` |
| Runtime / framework | Python 3.14; `tensorflow-cpu==2.22.0rc1` |
| Kiến trúc container | Linux x86_64 (`linux/amd64`) |
| Lambda memory / timeout | 3.008 MiB / 120 giây |
| SQS visibility / retention | 720 giây / 345.600 giây (4 ngày) |
| Batch size / batch window | 1 / 0 giây |
| Maximum mapping concurrency | 2 |
| Partial batch response | `ReportBatchItemFailures` |
| Processing lease | 600 giây |
| Model | EfficientNetB0, classification head 8 lớp |
| Model S3 key | `models/efficientnetb0-mango-diseases-weights.h5` |

### Thay đổi bắt buộc cho ca 10 lỗi

Baseline chỉ cho phép tối đa 5 lần nhận trước DLQ, đồng thời worker chuyển record sang `FAILED` từ lần 5. Do đó không thể dùng nguyên baseline để thử lỗi 10 lần và recovery ở lần 11.

Script tạo **bản source/image thí nghiệm riêng**, không sửa file handler baseline trong repo:

| Tham số | Baseline | Trong ca 10 lỗi |
|---|---:|---:|
| SQS `maxReceiveCount` | 5 | 11 |
| Worker `MAX_RECEIVE_COUNT` | 5 | 11 |
| Giới hạn tham số template fault attempts | 5 | 10 |
| `MANGO_FAULT_TEST_ENABLED` | 0 | 1 |
| `MANGO_FAULT_TEST_FAIL_ATTEMPTS` | 0 | 10 |
| Allowlist prediction | Rỗng | Chỉ UUID của request thí nghiệm |

Visibility, memory, timeout và lease giữ nguyên. Đây là ca **extended retry**, không phải bằng chứng rằng baseline limit 5 tự vượt qua được 10 lỗi.

## 3. Dữ liệu và định danh tái lập

- Run ID: `20261129T075627Z-85e94132`.
- Prediction thí nghiệm: `85e94132-2d05-4c7b-8cbd-09417276bbd2`.
- Prediction nguồn ảnh: `a0e65fc0-7ad3-4eb5-80fb-883ea8081cc1`, đã hoàn tất ở ca F1 trước đó.
- Git HEAD được ghi trong snapshot: `49c274121e805adacc68a189a06c871ab094553b`.
- Baseline image digest: `sha256:9fb9611c95464694733a08913d3cd6e62826bfd5d370c0cb2bd3df474c2cf255`.
- Experimental image digest: `sha256:0798a894dd7aebba409f4c12c92e72ffb9c66a9f6e9be183ad0a396ed87fac89`.

Git HEAD không đại diện đầy đủ source đã chạy vì có thay đổi local. Snapshot có `source-changes.patch`, `source-sha256.json`, `experimental-handler.patch`, `runner-source.py` và bản source build trong `context/`; image digest xác định artifact triển khai.

Ảnh được **copy từ object S3 có sẵn sang key mới** theo `uploads/<userId>/<predictionId>.jpg`. Script tạo record `PENDING_UPLOAD` mới trước khi copy, không reset record cũ và không gửi SQS event giả. S3 phát sinh notification `ObjectCreated:Copy` thật. Object gốc được giữ nguyên và copy dùng điều kiện ETag nguồn.

Đây là fixture được tái sử dụng để kiểm tra cơ chế recovery, không phải bộ dữ liệu đánh giá độ chính xác phân loại. Chưa có ground truth hoặc thông tin nguồn/license của ảnh được xác minh trong evidence này; không dùng nhãn dự đoán để kết luận độ chính xác model.

## 4. Cách thực hiện

Script chính: [ten_fault_recovery.py](scripts/ten_fault_recovery.py).

1. Kiểm tra identity/account/region, worker active, queue nguồn rỗng và baseline có visibility 720 giây, receive limit 5.
2. Đọc source prediction đã `COMPLETED`; xác nhận ảnh/model tồn tại và S3 copy notification trỏ về queue.
3. Lưu snapshot cấu hình và image baseline; chuẩn bị image riêng với worker limit 11, build `linux/amd64`, smoke test logic lỗi 1–10 và ngừng lỗi ở 11; push ECR.
4. Tắt mapping, deploy experimental image, allowlist đúng UUID mới, fail attempts 10; đổi redrive limit thành 11 và chờ propagation 60 giây.
5. Gọi warmup bằng event `{"Records":[]}`. Warmup không phải một processing attempt của request, không làm model inference. Log warmup được lưu riêng.
6. Tạo record mới bằng conditional `PutItem`, copy ảnh trên S3 để sinh notification thật rồi bật mapping.
7. AWS tự xử lý và retry. Không poll/receive source queue thủ công, không thay đổi record hoặc bật/tắt lỗi giữa các lần retry.
8. Sau khi request kết thúc, chạy `collect` để đọc log và record, ghi CSV/summary, đợi source queue rỗng, tắt mapping và khôi phục baseline.

Các lệnh sử dụng:

```bash
python3 experiments/fault_recovery/scripts/ten_fault_recovery.py start --dry-run
python3 experiments/fault_recovery/scripts/ten_fault_recovery.py start
python3 experiments/fault_recovery/scripts/ten_fault_recovery.py status
python3 experiments/fault_recovery/scripts/ten_fault_recovery.py collect
```

Lệnh `start` tái chạy sẽ tạo một experiment mới và thay đổi AWS; chỉ chạy khi chủ ý thực hiện lại. Việc phân tích evidence đã thu không cần gọi AWS:

```bash
python3 experiments/fault_recovery/scripts/analyze_recovery_results.py
```

Script phân tích cần Matplotlib để tạo hình. Không cần TensorFlow cho bước phân tích.

### Cơ chế lỗi trong worker

Sau khi DynamoDB claim thành công, worker ghi `ATTEMPT`; kiểm tra allowlist và receive count **bên trong `try`**, trước khi đọc ảnh/load model. Với count 1–10, worker ghi `FAULT_TEST` và ném `RuntimeError("InjectedTransientFailure")`.

Đường xử lý exception cập nhật `RETRYING`, xóa processing token/lease và trả SQS message ID trong `batchItemFailures`. Message chưa được xác nhận xử lý thành công sẽ được SQS giao lại. Tới count 11, injection không còn áp dụng, worker đọc ảnh/model, inference và ghi `COMPLETED`.

SQS partial batch response là cơ chế retry theo từng message; không đồng nhất với việc toàn bộ Lambda invocation bị crash. Vì vậy không dùng Lambda `Errors` một mình làm thước đo số lỗi được chèn. [AWS partial batch responses](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html).

## 5. Kết quả chính: 10 lỗi rồi recovery

### Timeline đo được

Thời điểm bảng là UTC từ log `ATTEMPT`; từng thời điểm `FAULT_TEST` chính xác có trong [CSV attempt](results/ten_fault_attempts.csv).

| Lần nhận | Thời điểm ATTEMPT (UTC, 29/11/2026) | Kết quả | Khoảng cách từ attempt trước (giây) |
|---:|---|---|---:|
| 1 | 07:59:14.781612 | Lỗi chủ động | — |
| 2 | 08:11:19.288190 | Lỗi chủ động | 724,507 |
| 3 | 08:23:18.767962 | Lỗi chủ động | 719,480 |
| 4 | 08:35:19.725983 | Lỗi chủ động | 720,958 |
| 5 | 08:47:19.075009 | Lỗi chủ động | 719,349 |
| 6 | 08:59:18.801569 | Lỗi chủ động | 719,727 |
| 7 | 09:11:19.707913 | Lỗi chủ động | 720,906 |
| 8 | 09:23:18.588421 | Lỗi chủ động | 718,881 |
| 9 | 09:35:19.500629 | Lỗi chủ động | 720,912 |
| 10 | 09:47:18.349193 | Lỗi chủ động | 718,849 |
| 11 | 09:59:19.333821 | Inference thành công | 720,985 |

![Timeline recovery một request](figures/extended_recovery_timeline.png)

### Các chỉ số tính lại từ evidence

Định nghĩa: `T_recovery = completedAt − thời điểm FAULT_TEST đầu tiên`.

```text
2026-11-29T09:59:23.818728+00:00
− 2026-11-29T07:59:14.781835+00:00
= 7209.036893 giây
```

| Chỉ số | Giá trị đo |
|---|---:|
| Request độc lập trong ca mở rộng | 1 |
| Lỗi được chèn / lần xử lý có log | 10 / 11 |
| Receive count lớn nhất / số lần giao lại suy ra | 11 / 10 |
| Recovery time | 7.209,036893 giây |
| Từ tạo record tới completion | 7.213,861252 giây |
| Từ ATTEMPT 11 tới completion | 4,484907 giây |
| Khoảng cách trung bình giữa ATTEMPT, 10 khoảng | 720,455221 giây |
| Khoảng cách nhỏ nhất / lớn nhất | 718,848564 / 724,506578 giây |
| Độ lệch chuẩn mẫu của 10 khoảng | 1,670865 giây |
| Trạng thái cuối | `COMPLETED` |
| Nhãn / model score | `Healthy` / 0,3431681395 |

Khoảng ATTEMPT không phải thời gian SQS ReceiveMessage chính xác; đó là thời gian sau DynamoDB claim, nên có thể ngắn hơn 720 giây đôi chút mà không chứng minh SQS vi phạm visibility. Độ lệch chuẩn trên mô tả 10 khoảng của **cùng một request**, không phải biến thiên giữa các thí nghiệm độc lập.

![Khoảng cách các lần retry](figures/retry_intervals.png)

Request hoàn tất theo thời gian Đài Loan là **17:59:23 ngày 29/11/2026**. Model score 34,32% không phải accuracy và không phải kết luận chẩn đoán bệnh.

### Queue và DLQ

Snapshot trước thí nghiệm có source queue rỗng. Snapshot thu kết quả có source queue visible=0, not-visible=0, delayed=0; DLQ cũng có các count xấp xỉ bằng 0. Kết hợp với log và record, request đã hoàn tất và không có bằng chứng nó đi vào DLQ trong ca này.

**Không kết luận đã kiểm chứng positive DLQ delivery:** thí nghiệm cố ý cho request thành công trong retry budget 11. Ca lỗi kéo dài vượt budget/F3 chưa có evidence live trong bộ kết quả này. Count SQS là xấp xỉ, không thay bằng chứng body message khi cần xác nhận DLQ.

## 6. Kết quả bổ trợ trước ca 10 lỗi

| Ca | Request | Kết quả và phạm vi evidence |
|---|---|---|
| F0 baseline | `035fd849-144d-4480-87ab-b0da69317bf3` | Log đã lưu trong `timeout-recovery-5801207e/worker-logs.txt` cho thấy COMPLETED lúc 06:32:30; record query trong phiên làm việc trả Healthy. Không có bản record JSON F0 riêng trong evidence hiện tại. |
| F1, chèn 1 lỗi | `a0e65fc0-7ad3-4eb5-80fb-883ea8081cc1` | FAULT_TEST count 1; count 2 hoàn tất, recovery **724,888733 giây** từ log lỗi tới DynamoDB completedAt. Có log/config/record đã lưu. |
| Timeout tự nhiên | `5801207e-e962-498c-8d54-223c61332399` | Invocation đầu timeout; lần giao tiếp theo bị claim từ chối trước khi lease hết; count 3 inference hoàn tất lúc 06:54:24.016890. Có log và record đã lưu. |

Timeout ghi ở log độ chính xác giây lúc 06:32:25; tới completion khoảng **1.319,02 giây**. Đây là ca ngoài dự kiến, không phải lỗi chèn có kiểm soát. Có 3 lần nhận nhưng chỉ 2 ATTEMPT sau claim; do đó không áp dụng máy móc số log ATTEMPT làm số lần giao SQS cho mọi ca.

![Completion quan sát ở hai ca có record và log JSON](figures/extended_completion_rate.png)

F1 và extended retry đều có 1/1 request hoàn tất trong từng ca. Đây là tỷ lệ quan sát trên mẫu n=1, không phải ước lượng đáng tin cậy cho khả năng phục hồi khi tải lớn. [CSV tổng hợp](results/extended_recovery_runs.csv) chỉ chứa hai ca có đủ log JSON và record để tính recovery time theo cùng định nghĩa.

## 7. Kiểm tra cleanup và khôi phục

`state.json` ghi `restored=true`, `phase=finished`, khôi phục lúc **2026-11-30T12:05:57.748116+00:00**. Thời gian này là lúc collect/restore, không phải thời gian recovery của request.

Kiểm tra read-only AWS khi tổng hợp báo cáo ngày 30/11 xác nhận:

- Image worker là digest baseline `9fb9611c...cf255`; worker Active, memory 3008, timeout 120.
- Fault flag `0`, fail attempts `0`, allowlist rỗng.
- Mapping `Disabled`, batch size 1, partial batch responses bật, maximum concurrency 2.
- Queue redrive limit đã về **5**, visibility vẫn **720**; visible/not-visible đều 0 ở thời điểm kiểm tra.

`queue-after.json` trong thư mục run vẫn có limit **11** vì nó được thu **trước restore**. Điều này không mâu thuẫn với kiểm tra live sau restore. Evidence được giữ; cleanup ở đây là khôi phục cấu hình, không phải xóa toàn bộ tài nguyên AWS.

## 8. Thảo luận và giới hạn

1. **Recovery phụ thuộc retry budget.** 10 lỗi chỉ được vượt qua sau khi chủ động nâng budget 5 → 11 ở cả worker và queue. Baseline chưa được chứng minh chịu được chuỗi 10 lỗi.
2. **Lỗi được chèn trước inference.** Các lần 1–10 không chạy model; lần 11 mới chạy inference thật. Test xác nhận error-handling/SQS retry, không mô phỏng GPU lỗi, model corruption, network outage hoặc crash giữa inference.
3. **Warmup và input được kiểm soát.** Có warmup rỗng trước request; đây không phải benchmark cold-start hoàn toàn. Chỉ dùng lại một ảnh, không đánh giá accuracy.
4. **Không đo liên tục mọi state transition.** Log lỗi, code xử lý và record cuối hỗ trợ giải thích RETRYING → COMPLETED; không có snapshot DynamoDB ở sau từng lần lỗi để tuyên bố đã quan sát trực tiếp cả 10 trạng thái trung gian.
5. **SQS không có lịch retry chính xác và có thể giao trùng.** Ca này có counts 1–11 liên tục; không suy ra mọi lần chạy khác cũng đúng 11 invocations. AWS mô tả message hiện lại sau visibility và xử lý partial failures trong [SQS configuration](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html).
6. **Không có số đo chi phí thực.** Không dùng estimate trước đó làm bill. Hai giờ elapsed chủ yếu là chờ retry, không phải hai giờ worker liên tục inference.
7. **Không có F2/F3 live trong evidence đã xét.** Unit tests hoặc ca extended retry không thay thế positive DLQ test khi báo cáo về DLQ.
8. **Cần nhiều request độc lập để đánh giá định lượng rộng hơn.** Không báo cáo confidence interval reliability hoặc kết luận không bao giờ mất request từ mẫu hiện tại.

## 9. Kết luận

Trong một ca thử có kiểm soát trên AWS cá nhân, pipeline đã giữ request qua **10 lỗi xử lý liên tiếp**, tự giao lại và inference thành công ở **lần nhận 11**. Thời gian phục hồi là **7.209,04 giây**, phù hợp với khoảng 10 chu kỳ visibility 720 giây cộng độ trễ xử lý/giao lại. Kết quả F1 bổ trợ xác nhận recovery sau một lỗi với thời gian **724,89 giây**.

Mục tiêu functional recovery đạt cho các request đã đo. Kết luận chỉ áp dụng cho cấu hình và phạm vi thử nêu trên; ca retry 10 lỗi sử dụng budget mở rộng 11. Positive DLQ, đánh giá tải và thống kê trên nhiều request là phần chưa thực hiện.

## 10. Evidence và file kết quả

| File | Vai trò |
|---|---|
| [results/extended_recovery_runs.csv](results/extended_recovery_runs.csv) | Hai ca recovery có đủ logs/record JSON |
| [results/ten_fault_attempts.csv](results/ten_fault_attempts.csv) | 11 attempt và 10 fault timestamps |
| [results/computed_metrics.json](results/computed_metrics.json) | Các số liệu tính lại từ evidence |
| [results/baseline_verification.json](results/baseline_verification.json) | Bản tóm tắt read-only trạng thái AWS sau restore, ngày 30/11 |
| [scripts/analyze_recovery_results.py](scripts/analyze_recovery_results.py) | Tái tạo CSV và biểu đồ, không gọi AWS |
| `lab-private/ten-fault-recovery/20261129T075627Z-85e94132/` | Snapshot riêng tư của ca mở rộng: logs, record, summary, config, patch, source hashes |
| `lab-private/F1-a0e65fc0/` | Log/config/record ca F1 |
| `lab-private/timeout-recovery-5801207e/` | Log/record timeout tự nhiên và log F0 |

Raw evidence có AWS resource identifiers, user ID và object key, được giữ trong thư mục Git-ignore `lab-private/`. Báo cáo/CSV không chép access keys, token, ảnh hoặc model weights. Khi nộp cho người khác, gửi report cùng thư mục `figures/` và `results/` để giữ liên kết hình và dữ liệu.
