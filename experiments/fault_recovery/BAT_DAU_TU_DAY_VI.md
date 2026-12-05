# Những việc bạn cần làm để chạy lab trên AWS cá nhân

**Lộ trình đang dùng để đi tiếp:** [Setup không CloudFront: frontend local + Docker build worker](SETUP_KHONG_CLOUDFRONT_VI.md).
Lộ trình này dùng lại backend/ECR đã có, không cần chờ CodeBuild hoặc CloudFront để thử triển khai.

Cập nhật 28/11/2026. File model đã có:

```text
/Users/phattran/Documents/NCU/cloud_computing_final/mango_leaf_lab_aws/model_mango_disease.h5
```

Đã đọc được HDF5, nhận diện weights-only, metadata Keras 2.9.0 và head 8 lớp phù hợp source.
Chưa chạy load/inference bằng TensorFlow thật hoặc deploy lên AWS.

Toàn bộ lệnh copy/paste và thao tác console nằm trong [AWS_SETUP_VI.md](AWS_SETUP_VI.md).
**Chưa có identity AWS?** Bắt đầu bằng [hướng dẫn identity theo từng màn hình](AWS_IDENTITY_TUNG_BUOC_VI.md).
Account của bạn đã được xác định qua ảnh là **Projects mới: làm nhánh A, bỏ nhánh B**.
Về ngân sách và credit, xem [ước tính chi phí test](COST_ESTIMATE_VI.md).
**Đang chờ quota CodeBuild:** dùng [checklist làm tiếp trong lúc chờ](TRONG_LUC_CHO_CODEBUILD_VI.md).
**CloudFront yêu cầu xác minh account:** [gửi Support case và chạy frontend localhost](CLOUDFRONT_VERIFICATION_VI.md).
Làm theo thứ tự này, hoàn tất mỗi bước rồi mới sang bước sau:

| Bước | Bạn cần làm | Xong khi |
|---|---|---|
| 1 | Làm [hướng dẫn identity từng bước](AWS_IDENTITY_TUNG_BUOC_VI.md): chọn giao diện account cá nhân, thiết lập identity, MFA, CLI và budget. | `aws sts get-caller-identity --profile mango-fault-lab` trả đúng account bạn muốn dùng. |
| 2 | Tạo branch và export biến môi trường, dùng namespace riêng `mango-fr-phat`; chạy unit tests theo mục 3. | Unit tests báo `OK`. |
| 3 | Tạo source bucket và deploy main stack theo mục 4. | Stack hoàn tất, API `/health` trả `healthy`. |
| 4 | Dùng đúng đường dẫn model và lệnh checksum/upload ở mục 5. | Checksum `OK`, `head-object` thấy file tại key worker cần. |
| 5 | Đóng gói source rồi build worker bằng CodeBuild theo mục 6. | Build `SUCCEEDED`, đã lưu image digest. |
| 6 | Deploy worker theo mục 7. | Worker active, SQS mapping `Disabled`, fault flag `0`. |
| 7 | Deploy CloudFront, cập nhật callback/CORS và upload frontend theo mục 8. | Website HTTPS mới đăng nhập và upload ảnh được. |
| 8 | Chạy F0 với ảnh thật theo mục 9, không chèn lỗi. | Prediction `COMPLETED`, có kết quả 8 lớp và log worker thành công. |
| 9 | Chạy F1 bằng prediction mới, chỉ allowlist ID đó và fail attempts `1`. | Có log lỗi chủ động lần 1, sau retry đạt `COMPLETED`; đã lưu thời gian UTC. |
| 10 | Nếu cần, tiếp tục F2/F3; thu logs, DynamoDB và bằng chứng DLQ theo mục 9–10. | Có dữ liệu đo hoặc ghi rõ run chưa hoàn tất; F3 xác nhận đúng message vào DLQ. |
| 11 | Tắt trigger và fault flag theo mục 11; viết report từ evidence. | Mapping `Disabled`, flag `0`, allowlist rỗng. |
| 12 | Khi không dùng nữa, dọn tài nguyên theo mục 12. | Các stack, bucket, ECR images và tài nguyên lab đã được kiểm tra/xóa. |

## Những điểm cần chú ý với model này

- **Không cần đổi tên file local.** Lệnh upload ánh xạ file thành
  `s3://$MODEL_BUCKET/models/efficientnetb0-mango-diseases-weights.h5`, đúng key worker và IAM đang dùng.
- **Không upload H5 vào website bucket, Git hoặc source archive.** File chỉ cần nằm trong private model bucket;
  script archive đã loại model ra và Git đã ignore `*.h5`.
- **Build thành công chưa xác nhận model load được.** CodeBuild kiểm tra kiến trúc/import;
  F0 mới đọc weights thật từ S3 và chạy inference bằng runtime của worker.
- **Nếu F0 lỗi**, tắt mapping, xem log worker và xử lý nguyên nhân trước khi test retry có chủ đích.
  Lưu lỗi load/shape/version nếu có; không ghi F0 pass chỉ vì container build thành công.
- **Xác nhận thứ tự nhãn với người train model:** Anthracnose, Bacterial Canker, Cutting Weevil,
  Die Back, Gall Midge, Healthy, Powdery Mildew, Sooty Mould.
  Xác nhận preprocessing khớp inference code. File weights không cho biết chắc thứ tự tên nhãn hay bước tiền xử lý.

F0/F1 là hai ca bắt đầu cần ưu tiên. Với visibility timeout hiện tại, một lần retry có thể cần hơn 12 phút;
frontend hết thời gian chờ không đồng nghĩa backend đã thất bại. Theo dõi DynamoDB và CloudWatch theo hướng dẫn.

Không có thao tác AWS nào được thực hiện tự động trong lần cập nhật tài liệu này.
