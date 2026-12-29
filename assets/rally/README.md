# Mẫu nhận diện Tổng Tấn Công

Các mẫu từ gói TongTanCong lấy trong `ttc/assets/templates`. Các mẫu mới bên dưới lấy từ ảnh trong `tests/fixtures/rally` sau khi chuẩn hóa vùng game về 540 × 960. Với ảnh chụp cả cửa sổ LDPlayer 598 × 1029, vùng game bắt đầu tại (1, 40) và có kích thước 556 × 989.

| Asset ToolCoc | Ảnh nguồn | Nội dung |
|---|---|---|
| `assets/common/btn_join.png` | `join_chat.png` | Nút **Tham gia**, một mẫu cho chat, danh sách và chi tiết. |
| `assets/common/btn_confirm.png` | `screen_result.png` | Nút **Xác nhận** xanh. Chỉ bấm khi nhận diện được tiêu đề kết quả Rally. |
| `assets/common/btn_open_chat.png` | `screen_map.png` | Nút **Mở chat** trên bản đồ. |
| `assets/common/btn_send_chat.png` | `screen_chat.png` | Nút **Gửi** dùng làm dấu hiệu đang ở chat. |
| `assets/common/btn_back.png` | `screen_detail.png` | Nút **Quay lại**. |
| `assets/rally/list_header.png` | `screen_list.png` | Tiêu đề **Tổng Tấn Công** đặc trưng cho danh sách. |
| `assets/rally/list_clock.png` | `tests/fixtures/rally/list.jpg` | Biểu tượng đồng hồ trên đầu từng hàng, mốc để tìm tên, thời gian, số chỗ và nút. |
| `assets/rally/list_countdowns.png` | `tests/fixtures/rally/list.jpg` | Hai đồng hồ 00:04:08 và 00:02:28 bổ sung mẫu số nhỏ cho bộ chữ số dùng chung ở `campaign/stage_digits`. |
| `assets/rally/list_countdowns_wgc.png` | `tests/fixtures/rally/list_bottom.png`, `list_available.png` | Hai đồng hồ 00:03:36 và 00:03:26 từ WGC, giúp phân biệt số 3, 6 và 8. |
| `assets/rally/list_waiting.png` | `tests/fixtures/rally/list.jpg` | Nhãn **Đang chờ** trên nút xám của danh sách. |
| `assets/rally/collection_reward.png` | `tests/fixtures/rally/collection.png` | Nhãn phần thưởng phía trên bộ sưu tập, dùng cùng nút X ở đáy màn hình. |
| `assets/rally/map_alliance_label.png` | `photo_2026-12-14_13-42-30.jpg` | Chữ **Liên Minh** trên nút dưới cùng bên phải, dùng để xác nhận bản đồ Săn Vàng. |
| `assets/rally/slot_people.png` | `photo_2026-12-14_13-18-40.jpg` | Biểu tượng số người, dùng làm mốc đọc hai số ngay bên phải. |
| `assets/rally/full_slots_label.png` | `photo_2026-12-14_13-18-40.jpg` | Mẫu chữ số và dấu gạch chéo từ **4/4**. Bộ đọc tách từng ký tự và tính theo sức chứa đọc được. |
| `assets/rally/already_joined_label.png` | `photo_2026-12-14_13-18-40.jpg` | Chữ **Đã tham gia**, dùng để xác minh kết quả trên đúng rally. |
| `assets/rally/pending_approval_label.png` | `tests/fixtures/rally/detail_pending_approval.png` | Chữ **Chờ chấp thuận** trên màn chi tiết sau khi game nhận lượt tham gia. |
| `assets/rally/map_best_achievement_label.png` | `tests/fixtures/rally/map_tile_details.jpg` | Chữ **Thành tích tốt nhất** để nhận diện bảng chi tiết ô đất trước khi tìm nút **X**. |
| `assets/rally/arena_title.png` | `tests/fixtures/rally/arena.jpg` | Tiêu đề **Đấu Trường** ở phía trên, cần có cả nút **Quay lại**. |
| `assets/rally/detail_members.png` | `tests/fixtures/rally/detail_pending_approval.png` | Nhãn **Thành viên đã tham gia** để xác nhận màn chi tiết. |
| `assets/rally/profile_visit.png` | `tests/fixtures/rally/chat_player_profile.jpg` | Chữ **Tham Quan**. Tạm ngừng xử lý chat khi thấy nút này. |
| `assets/rally/profile_more.png` | `tests/fixtures/rally/chat_player_profile.jpg` | Dấu ba chấm bên phải **Tham Quan** để xác minh hồ sơ trước khi gửi Back. |
| `assets/rally/rally_complete.png` | `tests/fixtures/rally/attack_complete.png` | Tiêu đề kết quả Tổng Tấn Công đã hoàn tất. |
| `assets/rally/rally_unavailable.png` | `tests/fixtures/rally/attack_unavailable.png` | Tiêu đề Tổng Tấn Công chưa hoàn thành. |

Nút **Close X** dùng `assets/common/btn_close.png` và mask có sẵn trong ToolCoc. Close X chỉ dùng để đóng màn hình đã biết.
