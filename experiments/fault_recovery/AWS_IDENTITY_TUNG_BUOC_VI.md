# Tạo identity và đăng nhập AWS cá nhân — từng thao tác

Đối chiếu tài liệu AWS ngày 28/11/2026. Tên nút dùng tiếng Anh để bạn tìm trên console.
Các bước dưới là hướng dẫn để bạn tự làm; chưa có identity, policy hay tài nguyên AWS nào được tạo tự động.

Hướng dẫn dành cho account AWS cá nhân do bạn sở hữu.

**Đã xác định account của bạn qua ảnh menu: dùng nhánh A.** Menu có **Switch project, Projects,
Team, Billing, Profile** và tên project **Curiosity Unlocked**. Vì vậy bỏ toàn bộ nhánh B;
không tìm `Security credentials`, không cần tạo IAM user `mango-lab-admin`.
Ngay tại menu account trong ảnh đầu tiên, chọn **Profile**; hoặc mở [Builder ID profile](https://profile.aws.amazon.com)
để làm bước A3. Sau đó làm A1 để ghi account ID/region, rồi mục 4 để đăng nhập CLI.

Mục tiêu cuối cùng: console và terminal cùng dùng đúng account; profile CLI tên `mango-fault-lab`;
identity có quyền deploy CloudFormation và tạo IAM roles cho ứng dụng.

## 0. Phân biệt những loại tài khoản sẽ gặp

| Tên | Dùng cho việc gì trong lab? |
|---|---|
| AWS account / Project | Nơi chứa tài nguyên và phát sinh chi phí; có account ID 12 chữ số. |
| Root user | Chủ account kiểu truyền thống; dùng bootstrap/MFA/billing khi cần. |
| IAM user / federated role | Identity dùng AWS Console và deploy lab. |
| Cognito user | Người đăng nhập website Mango sau khi deploy; không phải người quản trị AWS. |
| Lambda / CodeBuild roles | Identity ứng dụng; các template tự tạo khi deploy. |

Bạn **không cần tạo Cognito user hay Lambda role bằng tay ở bước tạo identity**.

## 1. Xác định nhánh đúng trước khi bấm Create user

1. Mở [AWS Console](https://console.aws.amazon.com/), đăng nhập bằng tài khoản bạn đang có.
2. Nhìn menu tài khoản góc trên bên phải và trang đăng nhập bạn đang dùng.
3. Dùng bảng sau, chỉ làm một nhánh:

| Bạn đang thấy gì? | Làm theo |
|---|---|
| AWS Settings, Projects/Manage projects, đăng nhập bằng Builder ID/Google/GitHub | **Nhánh A**, mục 2. |
| Root user hoặc IAM user, account ID 12 số, IAM có Users và tạo được console password | **Nhánh B**, mục 3. |

**AWS mới không phải lúc nào cũng cho tạo IAM user có console access.** Nếu bạn không thấy checkbox
console access khi tạo user, quay lại xác định nhánh A; không chọn ngẫu nhiên dịch vụ khác.
[AWS mô tả khác biệt giao diện](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_users_create.html).

Bạn tự triển khai toàn bộ lab trong account cá nhân. Chỉ cần chọn nhánh A hoặc B dưới đây.

## 2. Nhánh A — tài khoản theo AWS Settings / Projects mới

### A1. Chọn đúng project và ghi account ID/region

1. Mở [AWS Settings](https://settings.aws.com), đăng nhập bằng identity đã tạo project.
2. Nếu đang ở Console như ảnh đã gửi, bấm menu tài khoản góc trên bên phải → **Projects**.
   Một số màn hình dùng tên **Manage projects**; hoặc mở AWS Settings bằng link trên.
3. Ở trang **Projects** như ảnh thứ hai, tìm bảng **Projects (1)** ở giữa trang.
4. Bấm liên kết tên **Curiosity Unlocked** ở cột **Name** để mở trang chi tiết project.
5. Trong **trang chi tiết project**, mở **Additional info** và ghi **AWS account ID** của project.
6. Region trong ảnh của bạn đã là **Asia Pacific (Sydney) — `ap-southeast-2`**; dùng region này cho lab.

**Phân biệt hai trang:** khối Overview ở trang danh sách trong ảnh đang hiển thị **Management account ID**,
Organization ID và IAM Identity Center instance ARN. Không dùng Management account ID làm account deploy
chỉ vì đó là số đầu tiên nhìn thấy. Lấy account ID trong trang chi tiết **Curiosity Unlocked**,
rồi đối chiếu với `Account` của `aws sts get-caller-identity` sau khi CLI chọn project đó.
[AWS hướng dẫn lấy project account ID](https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-identifiers.html).

Trang **Projects** là nơi lấy thông tin project; phần **Security / Register device** ở A3 nằm tại
[Builder ID profile](https://profile.aws.amazon.com), là trang khác. Bạn không cần bấm **Continue to activation**
để hoàn thành bước lấy ID hay bật MFA trong hướng dẫn này.

Giao diện mới có region cố định cho project. Nếu region của bạn khác Sydney, dùng đúng region hiển thị,
không ép đổi bằng dropdown Console. Hướng dẫn deploy hỗ trợ biến region; ghi region thực vào báo cáo.
[Cách tìm region/account ID](https://docs.aws.amazon.com/accounts/latest/reference/project-regions.html).

### A2. Dùng identity chủ project của bạn

Bạn là người tạo project nên identity quản lý project **đã có sẵn**.
Dùng identity đó để đăng nhập CLI; không cần mời thêm người hoặc tạo IAM user khác.

### A3. Bật MFA cho Builder ID

1. Từ menu tài khoản trong ảnh, bấm **Profile**, hoặc mở trực tiếp
   [AWS Builder ID profile](https://profile.aws.amazon.com); đăng nhập identity dùng cho project.
2. Chọn **Security** → **Register device**.
3. Nếu được yêu cầu recovery email, thêm và xác minh email đó trước.
4. Chọn **Authenticator app**, quét QR bằng app TOTP của bạn.
5. Điền mã hiện tại vào **Authenticator code** → **Assign MFA**; kiểm tra thiết bị đã hiện trong Security.
6. Đăng xuất/đăng nhập lại để kiểm tra. AWS có thể nhận diện thiết bị tin cậy nên không hỏi MFA ở mọi lần đăng nhập.

[MFA cho Builder ID](https://docs.aws.amazon.com/signin/latest/userguide/mfa-builder-id.html).

### A4. Tiếp tục

Đi thẳng tới **mục 4**, dùng browser login và chọn đúng project. Không làm nhánh B.
Dịch vụ chính của lab hiện có trong danh sách hỗ trợ
giao diện mới, nhưng quota/policy và giới hạn tính năng vẫn cần kiểm tra khi deploy.
[Danh sách hỗ trợ](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html).

## 3. Nhánh B — AWS account kiểu truyền thống, bạn sở hữu account lab riêng

Phần này dành cho account cá nhân do bạn sở hữu.

### B1. Đăng nhập root để bootstrap nếu chưa có admin

1. Mở [AWS Console](https://console.aws.amazon.com/).
2. Chọn đăng nhập **Root user**; nhập email đăng ký AWS account và mật khẩu.
3. Hoàn thành MFA nếu AWS yêu cầu.
4. Góc trên bên phải → menu account → ghi **Account ID** 12 số vào nơi bạn quản lý thông tin lab.
5. Nếu đã có một admin identity không phải root, có thể dùng admin đó để thực hiện B3.

### B2. Thiết lập MFA cho root nếu chưa có

1. Khi đang đăng nhập root, bấm tên account góc trên bên phải → **Security credentials**.
2. Tìm **Multi-factor authentication (MFA)** → **Assign MFA device**.
3. Điền tên thiết bị `mango-root-mfa`.
4. Chọn **Passkey or Security Key** nếu bạn dùng passkey; bấm **Next** và hoàn thành yêu cầu trình duyệt.
5. Hoặc chọn **Authenticator app** → **Next** → mở QR và quét bằng app TOTP của bạn.
6. Với authenticator, điền mã hiện tại vào **MFA code 1**, chờ mã mới rồi điền **MFA code 2** → **Add MFA**.
7. Kiểm tra danh sách MFA đã có thiết bị. Giữ thông tin khôi phục ở nơi riêng của bạn.

[Root MFA bằng app](https://docs.aws.amazon.com/IAM/latest/UserGuide/enable-virt-mfa-for-root.html),
[Root MFA bằng passkey](https://docs.aws.amazon.com/IAM/latest/UserGuide/enable-fido-mfa-for-root.html).

### B3. Tạo group quyền quản trị cho lab riêng

Để bootstrap thí nghiệm gồm nhiều dịch vụ và IAM roles, nhánh cá nhân này dùng group
`mango-lab-admins` với AWS managed policy `AdministratorAccess`.
**Đây là quyền quản trị toàn account, không giới hạn theo prefix `mango-fr-phat`.**
Chỉ dùng trên account lab riêng bạn quản lý; sau khi cleanup có thể gỡ group/policy/user.

1. Thanh Search phía trên Console: gõ **IAM** → mở **IAM**.
   Hoặc mở [IAM Console](https://console.aws.amazon.com/iam/).
2. Menu trái → **Access management → User groups**.
3. Bấm **Create group**.
4. **User group name**: nhập `mango-lab-admins`.
5. Trong danh sách policies, tìm chính xác `AdministratorAccess` và chọn checkbox của policy do AWS quản lý.
6. Bấm **Create group**.
7. Mở group vừa tạo → **Permissions**, kiểm tra `AdministratorAccess` đã được attach.

### B4. Tạo IAM user có console password

1. IAM → **Access management → Users** → **Create user**.
2. **User name**: nhập `mango-lab-admin`.
3. Chọn **Provide user access to the AWS Management Console – optional**.
4. Nếu có câu hỏi hướng bạn sang Identity Center, chọn **I want to create an IAM user** để tiếp tục nhánh này.
5. **Console password**: chọn **Autogenerated password**.
6. Giữ chọn **User must create a new password at next sign-in**.
7. Bấm **Next**.
8. **Permissions options**: chọn **Add user to group** → chọn `mango-lab-admins`.
9. Bấm **Next**, kiểm tra username/group, rồi **Create user**.
10. Ở trang lấy mật khẩu, lưu sign-in URL, username và mật khẩu tạm trong password manager riêng.
    Nếu tải CSV thì giữ ngoài repo và không gửi nội dung vào chat.
11. Nếu không xuất hiện tùy chọn console access, dừng nhánh này và kiểm tra lại nhánh A.

Không cần access key ở đây. Chỉ IAM console password để đăng nhập browser.
Nhánh IAM này dùng để bootstrap account lab cá nhân theo giao diện truyền thống.
[Tạo IAM user](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_users_create.html),
[Các màn hình tạo group/user](https://docs.aws.amazon.com/IAM/latest/UserGuide/getting-started-emergency-iam-user.html).

### B5. Đăng nhập bằng user mới và bật MFA

1. Mở sign-in URL đã lưu bằng cửa sổ trình duyệt khác hoặc đăng xuất phiên root.
2. Nếu dùng trang sign-in chung, chọn **IAM user**, nhập account ID 12 số → **Next**.
3. **IAM user name**: `mango-lab-admin`; nhập mật khẩu tạm.
4. Đổi mật khẩu theo yêu cầu. Xác nhận console đang dùng user mới, không phải root.
5. Mở IAM → **Users** → `mango-lab-admin` → tab **Security credentials**.
6. **Multi-factor authentication (MFA)** → **Assign MFA device**.
7. Đặt tên `mango-admin-mfa`; chọn passkey hoặc authenticator và hoàn thành wizard như B2.
8. Đăng xuất/đăng nhập lại để xác nhận user mới dùng được và MFA hoạt động.

Console MFA không tự tạo policy bắt mọi API request phải có MFA. Hướng dẫn này dùng browser authentication
khi lấy CLI session ở mục 4; không thêm access key dài hạn.
[MFA cho IAM user](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable_virtual.html).

### B6. Cho phép admin xem Billing nếu cần

Nếu user mới vào Billing bị từ chối dù đã có admin policy, owner thực hiện một lần bằng root:

1. Menu account góc trên bên phải → **Account**.
2. Tìm **IAM User and Role Access to Billing Information** → **Edit**.
3. Chọn **Activate IAM Access** → **Update**.
4. Đăng nhập lại bằng `mango-lab-admin`, thử mở Billing.

Tùy chọn này kết hợp với IAM policies, không tự cấp billing cho mọi user.
[Thiết lập Billing access](https://docs.aws.amazon.com/IAM/latest/UserGuide/getting-started-account-iam.html).

Đi tiếp **mục 4**. Từ đây dùng user `mango-lab-admin`, không chọn root khi CLI mở browser.

## 4. Cài công cụ và kết nối AWS CLI/SAM trên Mac

### 4.1. Cài/cập nhật công cụ

Mở Terminal trên Mac. Nếu đã có Homebrew:

```bash
brew install awscli aws-sam-cli python
aws --version
sam --version
python3 --version
git --version
```

Nếu CLI đã có nhưng thấp hơn `2.32.0`, dùng `brew upgrade awscli`.
Nếu chưa dùng Homebrew, cài theo [AWS CLI macOS](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
và [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
Hướng dẫn deploy này không yêu cầu Docker hoặc TensorFlow local.

Nếu terminal đang có credentials tạm của công việc khác, mở terminal riêng cho lab và chạy block sau
để các biến đó không ghi đè profile. Lệnh chỉ unset trong terminal hiện tại, không xóa file credentials:

```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_SECURITY_TOKEN
unset AWS_WEB_IDENTITY_TOKEN_FILE AWS_ROLE_ARN AWS_ROLE_SESSION_NAME
export AWS_PAGER=""
export MANGO_LAB_REGION=ap-southeast-2
```

Nếu nhánh A có project region khác, sửa `MANGO_LAB_REGION` thành đúng giá trị A1 trước khi chạy tiếp.
Giữ các credential file hiện có; không cần xóa file để đăng nhập lab.

### 4.2. Nhánh A/B: đăng nhập CLI qua browser

Chạy `aws configure list-profiles` để xem tên profile đã có. Nếu một trong hai tên
`mango-fault-browser` / `mango-fault-lab` đang dùng cho account/cách xác thực khác, chọn hai tên mới
và thay nhất quán trong các lệnh bên dưới cùng tài liệu deploy. Không ghi đè profile của công việc khác.

1. Đảm bảo browser đang đăng nhập project đúng (A) hoặc IAM user `mango-lab-admin` (B).
2. Trong Terminal, chạy:

```bash
aws configure set region "$MANGO_LAB_REGION" --profile mango-fault-browser
aws configure set output json --profile mango-fault-browser
aws login --profile mango-fault-browser
```

3. Browser mở trang AWS sign-in; chọn project hoặc IAM session đúng account. Không chọn root session.
4. Xác nhận cấp quyền CLI theo màn hình; trở lại Terminal và đợi login hoàn tất.
5. Chạy:

```bash
aws sts get-caller-identity --profile mango-fault-browser
```

`Account` phải khớp account ID đã ghi; nhánh B `Arn` phải là IAM user `mango-lab-admin`, không kết thúc `:root`.
Nhánh A có thể hiện assumed-role ARN do AWS quản lý; đối chiếu account/project.

Nếu identity bị từ chối browser login, kiểm tra quyền `SignInLocalDevelopmentAccess` trong IAM.
User có `AdministratorAccess` trên account truyền thống đã có quyền rộng; identity hạn chế cần policy phù hợp.
`aws login` cần CLI v2.32.0 trở lên.
[Browser login chính thức](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html).

### 4.3. Nhánh A/B: tạo profile tương thích SAM

Profile `mango-fault-browser` giữ browser session. Profile `mango-fault-lab` bên dưới
để AWS CLI cấp temporary credentials cho SAM/SDK qua `credential_process`:

Với project Sydney đã xác nhận của bạn, copy block sau. Mỗi lệnh nằm trên một dòng;
đặc biệt không chèn Enter giữa `--format` và `process` trong chuỗi được đặt trong dấu nháy.
Block này cũng sửa trường hợp region profile bị ghi rỗng vì terminal chưa có `MANGO_LAB_REGION`.

```bash
export MANGO_LAB_REGION=ap-southeast-2
export AWS_REGION=ap-southeast-2
export AWS_DEFAULT_REGION=ap-southeast-2
aws configure set credential_process 'aws configure export-credentials --profile mango-fault-browser --format process' --profile mango-fault-lab
aws configure set region ap-southeast-2 --profile mango-fault-lab
aws configure set output json --profile mango-fault-lab
aws sts get-caller-identity --profile mango-fault-lab
```

Không chạy riêng `export-credentials` để đưa output vào report/chat: output có credentials tạm.
Hai profile khác tên để tránh vòng lặp provider.
[Cơ chế export/process](https://docs.aws.amazon.com/cli/latest/reference/configure/export-credentials.html).

Đi **mục 5**.

## 5. Kiểm tra quyền kết nối trước khi deploy

```bash
export AWS_PROFILE=mango-fault-lab
export AWS_REGION="$MANGO_LAB_REGION"
export AWS_DEFAULT_REGION="$AWS_REGION"
aws sts get-caller-identity
aws cloudformation list-stacks --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE --query 'StackSummaries[].StackName'
```

Lệnh list có thể trả `[]` nếu account chưa có stack. `get-caller-identity` chỉ chứng minh danh tính,
không chứng minh đủ quyền deploy; list-stacks chỉ thêm kiểm tra quyền đọc CloudFormation.
Giữ nguyên lệnh `list-stacks` trên một dòng. Nếu terminal báo `command not found: UPDATE_COMPLETE`,
lệnh đã bị ngắt sau `CREATE_COMPLETE`; chạy lại dòng đầy đủ ở trên.
Template thực sẽ kiểm chứng các quyền create/pass role và các dịch vụ trong lúc deploy.
Nếu bị `AccessDenied`, kiểm tra bạn đã chọn đúng identity và policy trong nhánh A/B;
đối chiếu action/ARN trong thông báo lỗi để tìm quyền đang bị chặn.

## 6. Tạo cảnh báo ngân sách trước khi chạy lab

Thực hiện bằng owner hoặc identity có quyền billing. Xem credit trong **Billing → Credits/Free Tier**;
với giao diện mới, xem số dư credit/plan trong **AWS Settings → Billing**.

1. Trong Console Search, gõ **Billing and Cost Management**, mở dịch vụ.
2. Menu trái → **Budgets** → **Create budget**.
3. Chọn **Use a template (simplified)**.
4. Chọn **Monthly cost budget**.
5. **Budget name**: `mango-lab-monthly-5usd`.
6. **Budgeted amount**: `5` USD; **Email recipients**: email bạn nhận được.
7. Kiểm tra cấu hình và bấm **Create budget**.
8. Mở budget, kiểm tra mức $5 và email; nếu email cần xác minh, hoàn thành thư xác minh của AWS.

Budget cảnh báo không tự tắt tài nguyên. Kiểm tra phần tính credit của budget:
nếu bạn muốn theo dõi usage trước khi được credit bù, dùng budget advanced và kiểm tra tùy chọn include/exclude credits.
[Budget template](https://docs.aws.amazon.com/cost-management/latest/userguide/budget-templates.html).

## 7. Xong bước identity khi nào?

- [ ] Đã xác định đúng A/B và có console identity không phải root dùng cho thao tác deploy.
- [ ] Đã ghi account ID và region đúng; MFA cho identity quản trị đã được thiết lập theo nhánh đã chọn.
- [ ] `aws sts get-caller-identity --profile mango-fault-lab` trả đúng account/identity.
- [ ] Đã có quyền triển khai; hiểu admin ở nhánh B là quyền toàn account cá nhân.
- [ ] Đã kiểm tra credit/plan và cấu hình cảnh báo chi phí.

Quay về [AWS_SETUP_VI.md, mục 3](AWS_SETUP_VI.md#3-khởi-tạo-biến-và-kiểm-tra-local).
Không cần tạo S3/SQS/Lambda thủ công trên console; các lệnh deploy và templates ở tài liệu đó tạo chúng.

## 8. Dùng lại vào hôm khác và kết thúc lab

| Trường hợp | Thao tác |
|---|---|
| Nhánh A/B hết session | `aws login --profile mango-fault-browser`, rồi kiểm tra profile `mango-fault-lab` bằng STS. |
| `aws: invalid choice login` | CLI quá cũ hoặc shell đang gọi AWS CLI v1; kiểm tra `aws --version`, `command -v aws`, cập nhật CLI. |
| Không có Users/console access như hướng dẫn | Kiểm tra nhánh A; không tự bật advanced features để tìm lại nút. |
| SAM báo không có credentials | Kiểm tra profile process ở 4.3; loại credentials env cũ trong terminal. |
| Browser vô tình chọn root/sai account | A/B: `aws logout --profile mango-fault-browser`, login lại và xác nhận STS. |

Sau khi cleanup tài nguyên bằng tài liệu deploy, nhánh B có thể gỡ user quản trị lab:
IAM → Users → `mango-lab-admin` → Delete (xử lý console password/MFA theo wizard),
sau đó IAM → User groups → `mango-lab-admins` → Delete.
Chỉ làm khi còn một identity owner/admin khác đăng nhập được; không xóa identity quản trị cuối cùng.
Tắt session local bằng `aws logout --profile mango-fault-browser`.
