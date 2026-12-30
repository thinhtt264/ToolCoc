# Phát hành GameTool qua GitHub Release, R2 và Firebase

Có hai workflow độc lập:

1. Push code lên `main` chạy `Build Windows Setup`. Workflow build Windows, test, tự tạo GitHub Release mới nhất `vX.Y.Z-<8 ký tự SHA>` chứa `GameToolSetup.exe` cùng `GameToolUpdate.exe`, rồi tự tạo tag `vX.Y.Z` trên đúng commit và gọi workflow deploy.
2. `Deploy Signed Update` nhận tag version, xác nhận GitHub Release mới nhất khớp version và commit, tải `GameToolUpdate.exe`, đóng gói assets từ tag, upload lên R2, ký `version.json` rồi deploy Firebase Hosting. Client đọc manifest ở `https://toolcoc.firebaseapp.com/version.json` và tải file từ public URL R2. GitHub không tự kích hoạt `push.tags` cho tag tạo bằng `GITHUB_TOKEN`, nên build gọi `workflow_dispatch` sau khi tạo tag.

## Chuẩn bị một lần

1. Trong repo, chạy `uv run python tools/gen_keys.py`. Nhập mật khẩu mạnh. Private key nằm ở `release-secrets/release-key.pem`, được `.gitignore` bỏ qua; public key được ghi vào `src/updater/trusted_keys.py` và phải được đưa vào build. Đừng commit private key, kể cả khi nó nằm trong thư mục repo.
2. Trong GitHub Repository secrets, đặt `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_SIGNING_KEY_PEM_B64`, `RELEASE_KEY_PASSWORD`, `FIREBASE_SERVICE_ACCOUNT_JSON_B64`. Hai secret `*_B64` là nội dung file private key PEM và service account JSON đã mã hóa base64 để chuyển vào runner. Job ký tự động phải có bản sao private key trong GitHub Secrets; file local trong `release-secrets/` không được checkout lên runner.
3. Trong Cloudflare, cấp R2 token Object Read & Write riêng cho bucket `toolcoc`; bật public access tại `https://pub-732846c85342468eb151e46b6250460e.r2.dev`. Endpoint `r2.cloudflarestorage.com` chỉ dùng để upload. URL `r2.dev` có giới hạn lưu lượng; dùng custom domain trước khi phát hành rộng.
4. Trong Google Cloud project `toolcoc`, tạo service account có quyền deploy Firebase Hosting và JSON key. Lưu file JSON local ở `release-secrets/firebase-service-account.json` nếu muốn; thư mục này được Git bỏ qua.
5. Có thể đặt GitHub Repository variable `MIN_SUPPORTED_VERSION` (mặc định `1.0.0`). Giá trị này là bản thấp nhất được phép tiếp tục chạy khi manifest mới được publish.

## Mỗi lần phát hành

1. Tăng version trong `package.json`.
2. Chạy `bun run test`, `bun run lint`, `bun run typecheck`, `bun run format:check`.
3. Đưa code và **public key** lên `main`. Chờ workflow `Build Windows Setup` hoàn tất; nó tự tạo GitHub Release, tag version và khởi chạy `Deploy Signed Update`. Không cần tạo tag thủ công.
4. Nếu tag version đã trỏ tới commit khác, build vẫn tạo GitHub Release nhưng bỏ qua deploy; tăng version trước lần phát hành mới. Nếu tag đã trỏ đúng commit, chạy lại build sẽ gọi deploy lại.
5. Workflow deploy từ chối nếu release mới nhất không khớp tag/commit, nếu sequence thấp hơn manifest hiện có, hoặc nếu object R2 trùng tên nhưng khác hash. Nó chỉ publish manifest sau khi kiểm tra cả hai file qua public URL.
6. Kiểm tra `https://toolcoc.firebaseapp.com/version.json`, rồi chạy `uv run python tools/verify_manifest.py`. Thử cập nhật trên Windows sạch từ bản trước.

Lần đầu phải cài bản có public key thủ công bằng `GameToolSetup.exe`: bản cũ chưa có updater sẽ không thể tự cập nhật lên bản này. Sau đó thử cập nhật từ bản có public key sang bản kế tiếp.

## Khôi phục khi GameTool báo thiếu metadata sau cập nhật

Nếu Windows báo `No package metadata was found for gametool`, đóng GameTool
và chạy lại `GameToolSetup.exe` từ bản phát hành chính thức mới nhất vào đúng
thư mục cài đặt cũ. Không cần gỡ app hoặc xóa `%APPDATA%\GameTool`.
`GameToolUpdate.exe` chỉ dùng cho quy trình cập nhật tự động.

Khi tạo wheel, `setup.py` lấy phiên bản từ `package.json` và ghi vào
`gametool._version`. PyInstaller nhúng module này vào `GameTool.exe`.
Giữ `--no-editable` khi đóng gói để phiên bản luôn đi cùng file thực thi.
Trình cài đặt giữ lại metadata của bản cũ để bản đó vẫn đọc được phiên bản
nếu cập nhật bị gián đoạn trước khi thay file thực thi.

## Nâng cấp từ bản còn Cozy Farm

Bản cập nhật ứng dụng dùng cùng AppId và thư mục cài GameTool. Installer
dọn mẫu ảnh và cấu hình Cozy Farm trong thư mục cài đặt. Dữ liệu dưới
`%APPDATA%\GameTool` được giữ để bản mới tiếp tục đọc cài đặt, log, cache
và trạng thái updater hiện có. Bản mới bỏ qua dữ liệu Cozy Farm ở đây.

Gói cập nhật dữ liệu vẫn chứa flow Phiêu Lưu Cổ Vật và các mẫu ảnh đi kèm.
Trước khi phát hành, thử nâng cấp bằng updater từ bản Windows đang chạy trên
production, mở lại GameTool và kiểm tra cài đặt cùng trạng thái updater cũ.
