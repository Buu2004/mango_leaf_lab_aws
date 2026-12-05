# Mango Leaf Lab — End-to-End Experiment Readiness & Results Audit

Audit ngày 03/12/2026 (Asia/Taipei). Thời gian thí nghiệm trong báo cáo dùng UTC. Phạm vi xác minh chính là lab cá nhân Sydney (ap-southeast-2), tiền tố mango-fr-phat. README còn mô tả một môi trường mango-leaf-lab của nhóm. Truy vấn AWS chỉ đọc ngày audit dừng ở bước xác thực vì phiên mango-fault-lab hết hạn. Kết luận triển khai dựa vào snapshot và log có mốc thời gian. Audit không sửa source, đổi AWS, chạy thêm thí nghiệm hay gọi Cost Explorer API.

## 1. Mức sẵn sàng và quyết định

| Experiment | Implementation Status | Existing Results | Available Evidence | Missing Metrics | Readiness |
|---|---|---|---|---|---|
| 1. Scalability | Pipeline đã hoạt động. Chưa tìm thấy Locustfile hoặc runner đo đầy đủ 10–500 concurrent users | README nhóm ghi 13/13 thành công trong batch chức năng. Chưa có số liệu cho bất kỳ mức tải nào 10–500 | README, website, scripts/test_batch.py, các ca inference | RPS, concurrency thực, API p50/p95/p99, E2E latency, API/worker concurrency, throttles, errors, completion theo tải | **BLOCKED · NO-GO** cho benchmark 10–500 |
| 2. Fault recovery | Lỗi có kiểm soát theo ID, SQS redelivery, DynamoDB lease/idempotency, DLQ | F1 phục hồi ở lần 2 sau 724,889 s; F2 ở lần 3 sau 1.449,363 s; F3 FAILED lần 5 và có DLQ; ca mở rộng thành công lần 11; một timeout thật đã phục hồi | CloudWatch, DynamoDB, SQS/DLQ và cấu hình snapshot | Chạy lặp độc lập để thống kê; ca duplicate có kiểm soát trên AWS; chủ động tạo timeout nếu rubric yêu cầu | **READY WITH RESULTS · GO** trình bày recovery theo SQS |
| 3. Performance | Có worker và runbook memory sweep; chưa có benchmark training hay timing từng pha inference | Có REPORT thực tế ở 3.008 MiB với duration, billed duration, memory và init ở một số invocation | Runbook performance, CloudWatch REPORT | CPU/GPU timing và hardware, model load, preprocessing, forward pass, cold/warm và memory sweep | **PARTIAL · NO-GO** cho kết luận speedup, cold/warm hoặc memory tối ưu |
| 4. Cost | Có runbook, dự toán lab và một phần usage worker | 23 Lambda REPORT đối soát được, 229,626 giây billed tương đương 674,526 GB-s; chưa có bill quy về thí nghiệm | Runbook cost, dự toán fault lab, CloudWatch REPORT | Usage/billing/credits, cost/prediction, cost/1.000 và so sánh cùng workload | **PARTIAL · NO-GO** cho kết luận chi phí thực trả hoặc phương án rẻ nhất |

**Có thể trình bày kiến trúc đã chạy và fault recovery ngay. Chưa đủ bằng chứng để báo cáo đã benchmark xong cả bốn thí nghiệm.**

## 2. Kiến trúc đã xác minh

| Thành phần dự kiến | Hiện thực trong repo | Triển khai và bằng chứng |
|---|---|---|
| CloudFront + S3 frontend private | infra/frontend-hosting.yaml khai báo distribution HTTPS, OAC và quyền đọc bucket private | Lab cá nhân dùng frontend localhost. Lần tạo CloudFront nhận 403 yêu cầu xác minh account, hosting stack ở ROLLBACK_COMPLETE theo CLI đã cung cấp. README ghi website CloudFront của nhóm đã triển khai; audit chưa xác minh môi trường nhóm |
| Cognito Code Flow + PKCE | template.yaml bật OAuth code grant; website/auth.js tạo challenge S256, kiểm tra state và đổi code | CloudFormation output đã lưu có user pool/client/hosted UI. Có luồng browser đã sử dụng trong lab; chưa có trace xác thực riêng hoặc test JWT âm tính |
| API Gateway JWT + API Lambda | HTTP API Cognito issuer/audience, scope openid ở routes prediction, health công khai; backend/api/app.py tạo prediction, kiểm tra user, ký POST và truy vấn kết quả/lịch sử | Có API base URL trong snapshot main stack và thao tác create/upload đã chạy; chưa có cấu hình authorizer live hoặc metric export |
| Browser upload thẳng S3 | website/app.js gửi ảnh qua presigned multipart POST tới data bucket, sau đó poll GET prediction | Người dùng đã kiểm tra object bằng S3 HEAD và đối chiếu record inference. F2/F3 và ca mở rộng dùng CopyObject từ ảnh có sẵn sang key mới, kiểm tra phần pipeline từ S3 trở đi |
| S3 kích hoạt Worker | S3 ObjectCreated theo prefix uploads/ → SQS Standard → Lambda event-source mapping → worker → DynamoDB, có SQS DLQ | Đã xác minh qua queue/mapping snapshots, worker logs, record DynamoDB và message DLQ của F3. Sơ đồ trình bày cần thể hiện SQS |
| MobileNetV3-Small và ONNX Runtime | Worker thực tế dùng **EfficientNetB0 + TensorFlow/Keras**, container x86_64, H5, RGB 224×224, 8 lớp | Có inference trên AWS và artifact H5. MobileNetV3-Small là ứng viên trong runbook model comparison. Không có artifact ONNX hoặc ONNX Runtime trong đường chạy được audit |
| S3 model bucket và DynamoDB | S3 private lưu H5; worker cache model trong execution environment. DynamoDB theo prediction ID, GSI theo user cho lịch sử | CloudFormation output có bucket/bảng, worker trả nhãn Healthy từ các ca hoàn thành. Chưa có đo riêng API History |
| CloudWatch | Log groups API/worker, platform logs, log ATTEMPT/FAULT_TEST của worker | Có REPORT và ứng dụng logs đã thu. Templates chưa khai báo CloudWatch dashboard/alarm hoặc API Gateway access logs; chưa tìm thấy metric export của dashboard |
| Kaggle training | Repo có định nghĩa model và H5 đã huấn luyện | Chưa có notebook, export của Kaggle, log training hoặc cấu hình phần cứng để xác minh |
| Network và availability | Worker template không có VpcConfig; không khai báo custom VPC, private subnet, NAT hay Gateway Endpoint | Thiết kế dùng dịch vụ AWS managed. Thí nghiệm đo application-level recovery; chưa có kiểm thử failover AZ |

Snapshot ngày 30/11 ghi worker Active, fault injection tắt, mapping **Disabled** sau cleanup. State F3 ghi đã restore ngày 02/12 lúc 09:20:54 UTC, với mapping ban đầu Disabled. Đây là mốc lịch sử. Trước demo cần xác minh trạng thái hiện tại. README nhóm ghi callback Cognito và CORS live từng được chỉnh ngoài giá trị mặc định localhost của SAM.

## 3. Experiment 1 — Scalability

Frontend bao phủ login, create, ký POST, upload S3, chờ inference và lấy kết quả. scripts/test_batch.py nhận tối đa 20 prediction ID đã tạo, dùng profile/stack cố định của nhóm, bật mapping, đọc DynamoDB trực tiếp và tắt mapping khi xong. Script không tạo concurrent users hoặc đo login, API latency, upload và E2E. Batch **13/13** do README nhóm ghi là kiểm tra chức năng; không có dữ liệu thô để tính RPS, percentile hay performance ở nấc 10, 25, 50, 100, 250 hoặc 500.

Trước khi chạy, viết workload Locust đi qua create → presigned POST → upload → polling/result. Đo login riêng với một cohort nhỏ hoặc chuẩn bị token trước cho bài tải chính và ghi cách cấp, refresh và phạm vi đo. Dùng ảnh cố định và ID mới. Ghi mốc create, upload 2xx, DynamoDB completedAt và lúc client thấy terminal status. Đo users thực tế, RPS và p50/p95/p99 theo route, p50/p95/p99 E2E, completion rate trên ID upload thành công, số mẫu, lỗi và các ID pending khi kết thúc cả giai đoạn tải lẫn drain.

Thu CloudWatch API Gateway Count, Latency, IntegrationLatency, 4xx/5xx. Thu riêng API Lambda và Worker Lambda về Invocations, ConcurrentExecutions, Errors, Throttles và Duration. Theo dõi SQS visible/in-flight, age of oldest message và DLQ. Tính invocation error rate theo Errors/Invocations, đồng thời đếm lỗi message ở worker vì partial batch response có thể trả thành công ở cấp invocation. Mapping hiện giới hạn **2** worker concurrently, nên cần đo cả backlog và prediction/s hoàn thành bên cạnh API RPS. Chỉ tăng tải sau pilot có giới hạn số ảnh, budget, quota, backlog và tiêu chí dừng. Chưa thể suy ra latency sẽ giữ nguyên ở mức concurrency cao.

## 4. Experiment 2 — Fault recovery

S3 đưa event vào SQS; Lambda event-source mapping poll queue và gọi worker đồng bộ theo batch. Luồng upload và nhận kết quả của người dùng chạy bất đồng bộ. Worker báo batchItemFailures, SQS giao lại message sau visibility timeout và redrive tới DLQ. Cấu hình đã lưu gồm worker **120 s timeout**, SQS **720 s visibility**, DynamoDB **600 s lease**, batch size 1, window 0, mapping cap 2, ReportBatchItemFailures, maxReceiveCount 5. Template đặt retention queue nguồn 4 ngày và DLQ 14 ngày. [AWS Lambda với SQS](https://docs.aws.amazon.com/lambda/latest/dg/with-sqs.html), [Cấu hình queue và event-source mapping](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html).

| Ca / tiền tố UUID | Lỗi chủ động | SQS receive count cuối / số lần giao lại suy ra | Kết quả | Thời gian đo được |
|---|---:|---:|---|---|
| F0 / 035fd849 | 0 | 1 / 0 | COMPLETED; worker log và kết quả truy vấn Healthy từ phiên làm việc | Completion 29/11 06:32:30 UTC; thiếu mốc client/upload để tính E2E |
| F1 / a0e65fc0 | 1 | 2 / 1 | RETRYING → COMPLETED | **724,888733 s** từ lỗi tới completedAt |
| F2 / b5b8bec9 | 2 | 3 / 2 | COMPLETED tại lần 3 | **1.449,363366 s** từ lỗi tới completedAt |
| F3 / aa4b4830 | 5 | 5 / 4 | FAILED tại lần 5; message DLQ đã đối chiếu đúng S3 object key | **2.884,978592 s** từ lỗi đầu tới FAILED. Message thu vào 02/12 09:19:53 UTC; chưa đo chính xác giờ vào DLQ |
| TEN_FAULT_EXTENDED / 85e94132 | 10 | 11 / 10 | COMPLETED tại lần 11, với image riêng và maxReceiveCount/worker threshold tạm nâng lên 11 | **7.209,036893 s** từ lỗi đầu tới completedAt |
| Timeout tự nhiên / 5801207e | 0; có timeout thật | 3 / 2; quan sát 2 lần claim thành công | Lần 1 timeout thực thi 120 s; lần giao kế tiếp bị từ chối claim khi lease còn hiệu lực; lần 3 COMPLETED | Khoảng **1.319 s** từ REPORT timeout 06:32:25 đến completedAt 06:54:24.016890; mốc đầu có độ phân giải giây |

**F1 trả lời trực tiếp câu hỏi người dùng chờ bao lâu.** Log lỗi ở 07:12:18.918688, lần retry bắt đầu ở 07:24:19.363056, DynamoDB ghi COMPLETED lúc 07:24:23.807421. Ca này chờ **720,444368 s** trước khi worker nhận lại và mất thêm **4,444365 s** tới kết quả. Tổng **12 phút 4,89 giây** tính từ lúc lỗi. Frontend poll mỗi 3,5 s với cửa sổ khoảng 180 s, rồi hướng người dùng xem History. Chưa đo được lúc người dùng mở History và thực sự thấy kết quả.

- Tập audit có 6 prediction ID, mỗi ID xử lý một object S3; 3 ca runner copy lại ảnh đã có. Có **5/6 COMPLETED**, **1/6 FAILED với DLQ**, và 0 ca mất dấu trong tập này. 4 ID được chèn lỗi, tổng 18 lần chèn lỗi. **3/4** ID chèn lỗi phục hồi nếu gồm cả ca được thiết kế vào DLQ; **3/3** cho các ca chèn lỗi được thiết kế sẽ phục hồi. Đây là các ca chọn có chủ đích với một ID/ca. Không ngoại suy thành tỷ lệ phục hồi của production.
- Fault hook đọc allowlist prediction ID và ApproximateReceiveCount của SQS. DynamoDB lưu trạng thái, lease và processing token qua các invocation. Conditional claim và conditional write bảo vệ record; worker bỏ qua prediction đã COMPLETED. SQS receive count gắn với từng message; một notification S3 trùng có message mới và counter riêng. Chưa có counter attempt toàn cục bền vững theo prediction ID.
- Nối CloudWatch với DynamoDB qua prediction ID, RequestId, UTC và imageKey. F2, F3 và ca mở rộng có cùng SQS message ID lặp lại trong các log lỗi của từng ca, củng cố bằng chứng redelivery. F3 có bucket/key khớp trong raw DLQ message. Log ATTEMPT hiện chưa ghi SQS message ID và S3 sequencer đồng thời. Chưa thể đo duplicate rate hoặc chứng minh số duplicate results trên môi trường triển khai; unit test kiểm tra skip record đã hoàn thành.
- F1/F2/F3 và ca mở rộng chủ động ném RuntimeError trước inference. Ca timeout tự nhiên là invocation thực sự chạm giới hạn. Nếu rubric bắt buộc cố tình gây hard timeout, cần thêm phép đo có kiểm soát sau audit. Nếu rubric dùng cụm “Lambda asynchronous retry”, trình bày chính xác SQS redelivery bởi kiến trúc chạy thực tế.

## 5. Experiment 3 — Performance

| Invocation ghép theo RequestId | Duration ms | Billed ms | Init Duration ms | Max Memory Used MB theo log |
|---|---:|---:|---:|---:|
| F0 hoàn thành | 20.424,71 | 20.425 | Không xuất riêng | 865 |
| Timeout tự nhiên lần đầu | 120.000,00 | 120.000 | Không xuất riêng | 834 |
| Timeout tự nhiên lần hoàn thành | 4.576,84 | 9.166 | 4.588,43 | 864 |
| F2 lần hoàn thành | 4.742,69 | 9.184 | 4.441,21 | 864 |
| TEN_FAULT_EXTENDED lần hoàn thành | 4.706,03 | 8.988 | 4.281,22 | 863 |

Đây là invocation cụ thể ở 3.008 MiB. Lambda REPORT ghi runtime duration, billed duration và nền tảng init nếu có trường tương ứng. Model download và load có thể nằm trong handler. Report thiếu Init Duration chưa đủ để gắn nhãn warm. Các dòng INIT_REPORT timeout đầu file timeout cho thấy platform init từng chạm giới hạn, nhưng không ghép được từng dòng đó với prediction. Những số này không xác lập percentile, lợi thế CPU/GPU, thời gian ONNX hay mức memory tối ưu.

- **Training:** thu notebook hoặc log kết quả Kaggle. Giữ dataset và split, model, batch size, seed, epochs và training setup giống nhau. Ghi CPU/GPU, RAM/VRAM, phiên bản framework, wall time và số lần lặp. Tính speedup từ T_CPU/T_GPU. Chưa có số đo nào để điền.
- **Inference:** thêm timing theo phase cho S3 image read, weights download, load model, preprocessing, forward pass và DynamoDB write với clock monotonic. Ghi cache hit, prediction ID, Lambda request ID và E2E mốc client/server. Chạy cohort cold/warm có định nghĩa, cố định weights, image digest, ảnh và load. Bắt đầu với 3.008 và 2.048 MiB; runbook còn có 1.536, 1.024 và 512 MiB. Báo số mẫu, failures và timeouts. Chỉ báo ONNX timing sau khi thực sự chạy một candidate ONNX riêng.

## 6. Experiment 4 — Cost

| Ca với REPORT đối soát | Số REPORT | Billed seconds | Worker GB-s ở 3.008 MiB |
|---|---:|---:|---:|
| F0 | 1 | 20,425 | 59,998 |
| Timeout tự nhiên, gồm lần claim bị từ chối | 3 | 129,229 | 379,610 |
| F2 | 3 | 13,685 | 40,200 |
| F3 | 5 | 18,873 | 55,439 |
| TEN_FAULT_EXTENDED | 11 | 47,414 | 139,279 |
| Tổng phần usage quy được | 23 | 229,626 | 674,526 |

Derived usage dùng tổng Billed Duration × (3008/1024). Log F1 đã lọc nên thiếu REPORT. Bảng chưa bao gồm warmups, invocation chưa ghép được, API và các dịch vụ khác. Thời gian message nằm chờ SQS không cộng vào Lambda duration. Retry có thực thi được tính bằng billed duration của các invocation tương ứng. [AWS Lambda Pricing](https://aws.amazon.com/lambda/pricing/).

| Hạng mục | Dữ liệu cần thu trước khi kết luận về cost |
|---|---|
| API Gateway + API Lambda | Count theo create, poll, History và API Lambda billed usage. 3,5 s/call trong khoảng 180 s cho khoảng tối đa 52 GET theo cadence lý tưởng; cần số GET thật trong log |
| S3 và CloudFront | POST/CopyObject/GetObject, model reads, GB-tháng, transfer. H5 local 17.817.728 byte, lifecycle data 7 ngày theo template. Không có usage CloudFront của nhóm và lab cá nhân dùng localhost |
| DynamoDB + SQS | Read/write request units, cả conditional operations, polls, history index và storage. SQS send/receive/delete, empty polls, redelivery và DLQ. Số attempt không cho biết tổng SQS requests |
| CloudWatch + phụ trợ | Logs ingestion/storage, query/alarm/dashboard nếu dùng; ECR storage, build, Cognito active users nếu áp dụng |
| Billing và credits | Thu usage và charge theo cửa sổ run/Region hoặc cost allocation. Ảnh AWS người dùng thấy 100 USD remaining là snapshot tại thời điểm đó. Chưa có số dư hiện tại hay export để quy actual charges. COST_ESTIMATE_VI.md là dự toán |

Tính gross theo usage và rate đúng Region, kiến trúc, bậc giá và thời điểm. Tách chi phí cố định/tháng, setup và chi phí theo request. Báo USD/prediction bằng cost đã quy cho cửa sổ chia số COMPLETED, kèm submitted và completion rate; báo USD/1.000 với cùng workload mix và mức volume ghi rõ. Credits/Free Tier và net billed ghi riêng từ Billing. Nếu dữ liệu chỉ có trên toàn account, ghi rõ phạm vi và phần charge chưa thể quy cho experiment. [AWS Cost Explorer](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-what-is.html).

So sánh mô hình tại cùng workload, Sydney, kỳ giá và yêu cầu availability. **Serverless hiện tại** gồm các dòng chi phí trên, idle và usage. **EC2 always-on** cần định cấu hình instance, số giờ, EBS, số instance, LB/public IPv4/transfer nếu áp dụng và chi phí dịch vụ dùng chung. **VPC + NAT** thêm số NAT/AZ, giờ chạy, traffic thực đi NAT, phí theo GB và transfer liên quan. Cả hai phương án đối chiếu dùng Pricing Calculator với giả định ghi rõ. Chưa có cấu hình và số liệu đủ để công bố chênh lệch. [AWS Pricing Calculator](https://calculator.aws/), [EC2 Pricing](https://aws.amazon.com/ec2/pricing/), [VPC Pricing](https://aws.amazon.com/vpc/pricing/).

## 7. Evidence inventory

Đường dẫn tính từ gốc repo. Chỉ trích dữ liệu cần thiết từ raw evidence, che định danh account/user, thông tin xác thực và presigned fields khi làm slide.

| Đường dẫn | Evidence |
|---|---|
| README.md, template.yaml, infra/worker-runtime.yaml, infra/frontend-hosting.yaml, infra/worker-build.yaml | Kiến trúc, Cognito/JWT, S3 và CloudFront OAC, queue/redrive, memory/timeout, ECR |
| backend/api/app.py, backend/worker/handler.py, backend/worker/inference.py, backend/worker/requirements.txt, ml/model.py, website/app.js, website/auth.js | Create/presign/history, retry/idempotency, model TensorFlow, PKCE và polling |
| scripts/test_batch.py, scripts/reconcile_uploads.py | Kiểm tra batch và đối soát upload; chưa có bằng chứng reconcile đã phục hồi các ca báo cáo |
| experiments/fault_recovery/scripts/run_f2_f3.py, ten_fault_recovery.py, analyze_recovery_results.py | Kịch bản chạy, thu thập và tính kết quả. Các script chạy thí nghiệm có AWS writes; audit chỉ đọc |
| experiments/fault_recovery/report.md, results/recovery_runs.csv, figures/ (cùng thư mục) | Báo cáo và đồ thị cũ tập trung F1 và ca mở rộng. CSV cũ chưa có F2/F3 |
| lab-private/main-outputs.json, lab-private/worker-image.txt, experiments/fault_recovery/results/baseline_verification.json | Stack outputs, image digest và snapshot baseline |
| lab-private/F1-a0e65fc0/, lab-private/timeout-recovery-5801207e/ | F1 log/config/record, log F0 và timeout tự nhiên có record |
| lab-private/f2-f3-recovery/20261130T132700Z-F2-b5b8bec9/ | summary.json, results.csv, state.json, worker-logs.json, prediction.json, copy-result.json |
| lab-private/f2-f3-recovery/20261130T162039Z-F3-aa4b4830/ | Cùng nhóm file như F2, thêm dlq-observation-1796203193983.json có object key khớp |
| lab-private/ten-fault-recovery/20261129T075627Z-85e94132/ | Sequence 1–11, image/config riêng, log, record, queue và restore |
| tests/test_worker_recovery.py, tests/test_worker_fault_injection.py, lab-private/unit-tests.log, lab-private/f2-f3-script-tests.log | Unit tests cho lease/duplicate/fault; log cũ lần lượt 20 và 23 tests pass |
| experiments/performance/README.md, experiments/cost_models/README.md, experiments/fault_recovery/COST_ESTIMATE_VI.md | Runbook memory và cost/model comparison, dự toán fault lab |
| Chưa tìm thấy | Locust CSV, Kaggle CPU/GPU log/notebook, CSV benchmark theo memory, Billing export theo run, dashboard screenshot theo experiment |

## 8. Biểu đồ, ảnh chụp và kế hoạch

- **Fault recovery:** vẽ timeline F1/F2/F3, timeout tự nhiên và ca 10 lỗi. Phân màu ATTEMPT, FAULT, COMPLETED, FAILED; tách chờ retry và xử lý lại ở F1. Gắn nhãn giờ *quan sát* DLQ ở F3. Chụp CloudWatch hai RequestId F1 gắn cùng prediction, DynamoDB terminal record và một ảnh DLQ đã che thông tin.
- **Scalability:** khi đo xong, vẽ users/RPS, API percentiles, E2E percentiles, completion và backlog theo nấc. Chụp cùng cửa sổ UTC của API/worker concurrency, errors/throttles và SQS oldest message age.
- **Performance:** chụp REPORT mẫu hiện có; khi có benchmark vẽ cold/warm và từng phase theo memory, CPU/GPU wall time nếu có. Ghi số mẫu và rõ giá trị đo.
- **Cost:** stacked bar theo dịch vụ và monthly cost theo volume. Hiển thị observed usage, estimated charge và credit/net billed với nhãn tương ứng; EC2/NAT là các phương án mô hình hóa.

| Ưu tiên | Việc cần làm | Mức dùng tài nguyên dự kiến |
|---|---|---|
| P0 | Dùng kết quả fault có sẵn, sửa sơ đồ slide theo kiến trúc thực tế và đưa F1, F2, F3 vào báo cáo. Giữ ca 10 lỗi như cấu hình mở rộng | 0 invocation mới |
| P1 | Chốt rubric với nhóm và lấy notebook/billing export nếu team đã có. Khi AWS session sẵn sàng, đọc trạng thái stack, mapping, digest, quota, callback và Billing Console; chuẩn bị kịch bản offline | Không cần workload mới |
| P2 | Hoàn thiện Locust/timing và chạy pilot 10 users với giới hạn ảnh, quota, budget, stop/drain. Tính usage ảnh/poll/attempt để quyết định ramp | Đề xuất tối đa 10 ảnh, khoảng 10 worker invokes nếu mỗi ảnh thành công ngay; thêm retries và request API/S3/SQS/DynamoDB/logs thực tế |
| P3 | Đo inference ở hai memory settings, cùng ảnh và digest. Thu training evidence sẵn có trước khi chạy CPU/GPU nếu thuộc scope | Đề xuất 20 lượt inference với 10 ảnh mỗi cấu hình, cộng smoke/warmup/retry. Kaggle training không dùng AWS |
| P4 | Tăng tải có gate 25 → 50 → 100 → 250 → 500 nếu pilot đáp ứng. Thu usage, ước tính costs và so EC2/NAT bằng calculator | Cao nhất; quyết định từ tổng ảnh, polling/rate, GB-s và backlog quan sát được. Không provision EC2/NAT |
| P5 | Nếu rubric đòi hỏi, thêm một duplicate case trên AWS với cùng object identity và một ca chủ động gây hard timeout. Thu message ID, object key hoặc sequencer, request ID và số kết quả | Hai prediction dự kiến cộng redelivery/retry; dùng cửa sổ staging riêng |

Có thể demo F1 bằng timeline và log để minh họa thời gian người dùng chờ, kèm F3 để minh họa đường xử lý khi hết retry. Tuyên bố về sức tải, training speedup hay toàn bộ chi phí vẫn chờ các phép đo tương ứng.
