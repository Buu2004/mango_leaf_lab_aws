# Free Tier và ngân sách cho test fault recovery

Kiểm tra nguồn giá ngày 28/11/2026. Các số dưới là ước tính, không phải bill thực,
không bao gồm thuế và không bảo đảm hạn mức chi tiêu tối đa.

## Có miễn phí hoàn toàn không?

Không mặc định toàn bộ lab miễn phí. Có ba trường hợp:

1. Usage nằm trong hạn mức miễn phí còn lại: có thể không phát sinh phí cho usage đó.
2. Usage có phí nhưng được credit còn hạn và áp dụng đúng dịch vụ bù: trừ credit.
3. Không có credit/hạn mức phù hợp: trả tiền theo usage trên paid account.

AWS hiện quảng bá cho khách hàng mới đủ điều kiện $100 credit ban đầu và có thể kiếm thêm
tối đa $100 từ các hoạt động, tổng tối đa $200; không tự động có đủ $200.
Chương trình tài khoản cũ và mới khác nhau. Kiểm tra plan, số dư, hạn dùng và điều kiện từng credit
trong account thực thay vì suy ra từ việc đăng ký mới một email.
[AWS Free Tier FAQ](https://aws.amazon.com/free/free-tier-faqs/).

Free plan có giới hạn dịch vụ/tính năng; credit không đồng nghĩa có mọi quyền truy cập.
Nếu console yêu cầu chuyển paid plan cho một bước triển khai, kiểm tra điều kiện plan và credit trước khi chuyển.

## Dự toán lab này

Giả định: 1 người dùng; 1–3 lượt build, tổng 30–90 phút `general1.small`;
F0–F3 mỗi ca 1–10 prediction; tổng 4–40 ảnh nhỏ; chạy trong 1–7 ngày rồi dọn;
giữ 1–3 GB ECR images; không có traffic công khai lớn hoặc build lặp liên tục.

| Phần | Ước tính trước khi trừ Free Tier/credit |
|---|---:|
| CodeBuild 30–90 phút, dùng đơn giá tham chiếu $0.005/phút | $0.15–$0.45 |
| Worker F0–F3, 1 prediction/ca, giả sử 120 giây được tính phí mỗi attempt | Khoảng $0.065 compute |
| Worker F0–F3, 10 prediction/ca, cùng giả định | Khoảng $0.65 compute |
| ECR 1–3 GB, giữ 1–7 ngày, tham chiếu $0.10/GB-tháng | Khoảng $0.003–$0.07 |
| API, S3, SQS, DynamoDB, Cognito, CloudFront, logs với traffic nhỏ | Dự phòng thêm $0.10–$1; không phải báo giá theo từng dịch vụ |

**Ước lượng tổng cho phạm vi trên: khoảng $1–$3; nên dành $5–$10 credit/ngân sách dự phòng.**
Giá tham chiếu lấy từ ví dụ trên trang AWS; giá thực cần chọn đúng Sydney `ap-southeast-2`
và xem Usage/Bills của account. Số này không áp dụng cho test tải lớn, hàng nghìn ảnh,
nhiều build lỗi, log tăng mạnh, traffic ngoài dự kiến hoặc để tài nguyên lâu ngày.
CodeBuild có offer 100 phút/tháng với cấu hình phù hợp; nếu còn đủ hạn mức, phần build có thể $0.
[CodeBuild pricing](https://aws.amazon.com/codebuild/pricing/),
[ECR pricing](https://aws.amazon.com/ecr/pricing/).

## Riêng một request FAILED tốn bao nhiêu?

Với worker 3008 MiB = 2.9375 GiB, giả sử cả 5 attempts đều có billed duration 120 giây,
và đơn giá compute tham chiếu $0.0000166667/GB-s:

```text
2.9375 × 120 × 5 × 0.0000166667 ≈ $0.0294
```

Tức khoảng 3 US cents cho compute của ví dụ này, chưa cộng các dịch vụ phụ và chưa trừ Free Tier/credit.
Đây không phải hard cap: initialization/billed duration thực tế, duplicate delivery và giá region
phải lấy từ log/bill để tính lại. Fault injection hiện tại ném lỗi trước khi đọc ảnh/load weights,
nên thời gian handler của lần lỗi chủ động thường ngắn hơn ví dụ 120 giây; cold initialization vẫn có thể tốn thời gian.
[Lambda pricing](https://aws.amazon.com/lambda/pricing/).

12 phút chờ visibility timeout là chờ message được xử lý lại; không có một worker Lambda
chạy liên tục 12 phút để chờ. Lambda duration tính theo thực thi được tính phí;
SQS/storage và các thao tác quan sát vẫn có usage riêng.

## Bạn kiểm tra và giới hạn chi phí thế nào?

1. Mở AWS Billing and Cost Management; tìm **Free Tier**, **Credits** hoặc **Credits remaining**
   tùy giao diện account. Xem số dư, ngày hết hạn và applicable services.
2. Dùng identity chủ account cá nhân để kiểm tra billing/credit; nếu IAM user chưa xem được Billing, làm bước B6 trong hướng dẫn identity.
3. Tạo budget cảnh báo $5, có thể thêm mốc $1/$3. Budget cảnh báo không tự khóa tài nguyên;
   bill và thông báo có thể cập nhật trễ.
4. Build image một lần rồi đổi tham số fault test cho F0–F3; không rebuild chỉ để đổi fail attempts.
5. Sau mỗi run tắt mapping; khi xong toàn bộ thí nghiệm, làm cleanup trong mục 12 của
   [AWS_SETUP_VI.md](AWS_SETUP_VI.md). Chỉ tắt trigger chưa xóa phí lưu ECR/S3/logs.

Nếu có $100 credit còn hạn, đủ điều kiện áp dụng cho các dịch vụ này và không có workload khác dùng chung,
phạm vi test nhỏ ở trên chỉ cần một phần nhỏ số dư đó. Chưa kiểm tra account của bạn nên không khẳng định bill sẽ là $0.
