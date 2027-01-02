---
name: release
description: Chuẩn bị phiên bản GameTool và changelog tiếng Việt cho GitHub Release và Discord trong ToolCoc. Dùng khi người dùng gọi $release patch, minor, major hoặc yêu cầu chuẩn bị phát hành. Không tự chạy khi chỉ sửa tính năng.
---

# Chuẩn bị bản GameTool

1. Đọc `package.json` và kiểm tra working tree. Đối chiếu phiên bản đang phát hành bằng `rtk gh run list --workflow deploy-update.yml --status success --limit 5 --json headSha,createdAt` và tag `vX.Y.Z`. Dùng `rtk gh api 'repos/{owner}/{repo}/git/ref/tags/vX.Y.Z' --jq .object.sha` với version thực để tìm commit tương ứng. Không lấy tag lớn nhất vì repo có dải version cũ. Build mới nhất cũng có thể chưa deploy. Nếu chưa xác định được mốc, nêu rõ phần chưa chắc chắn trước khi tăng version.
2. Xem lịch sử và diff từ mốc đã deploy tới working tree, kể cả file mới liên quan. Kiểm tra tên tính năng trong giao diện. Chỉ đưa thay đổi đã có bằng chứng vào changelog. Gộp nhiều commit cùng mục đích, bỏ thay đổi thuần CI, test, log và refactor. Nếu không có thay đổi cho người dùng, báo lại trước khi tạo phiên bản trống.
3. Với `patch` tăng số cuối, `minor` tăng số giữa và đặt số cuối về 0, `major` tăng số đầu và đặt hai số sau về 0. Tôn trọng version chỉ định. Nếu version đã được tăng cho bản đang chuẩn bị, cập nhật bản nháp hiện có, tránh tăng hai lần.
4. Sửa trường `version` trong `package.json` và viết `changelogs/X.Y.Z.md`. Dùng tiêu đề `## ✨ Tính năng mới`, `## ⚡ Cải tiến`, `## 🛠️ Sửa lỗi` khi có nội dung. Viết gạch đầu dòng ngắn về ảnh hưởng tới người dùng. Không lặp lời chào của bài đầu, tên phiên bản hoặc hướng dẫn cập nhật đã có trong embed. Ưu tiên gói gọn trong 4096 ký tự.
5. Xem trước bằng `rtk bun run release:preview`, thực hiện kiểm tra theo `AGENTS.md` và đưa nội dung cho người dùng duyệt. Yêu cầu chuẩn bị release không tự cấp quyền stage, commit, push, tạo tag hoặc đăng Discord.
