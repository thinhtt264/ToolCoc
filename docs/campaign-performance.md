# Đo hiệu năng Chiến dịch

## Monitor trên Windows

Trong tab **Chiến dịch**, bấm **Start** để chạy. Dùng một trong [bốn cấu hình LDPlayer](../README.md#cấu-hình-màn-hình-ldplayer).
Khi so sánh hiệu năng giữa các cấu hình, ghi lại cả độ phân giải, DPI và kích thước cửa sổ WGC cho từng phiên.

- Tool tự ưu tiên WGC trên cửa sổ LDPlayer của Windows. Nếu cửa sổ thay đổi, ảnh cũ, trống hoặc quá hạn chờ, tool thử ADB. Thời gian chờ WGC điều chỉnh theo độ trễ ADB và số lần mất ảnh liên tiếp. Mỗi lượt vẫn thử lại WGC. Kết nối ADB vẫn dùng để kiểm tra thiết bị, phiên bản và tín hiệu chuyển cảnh.
- So sánh hai chế độ bằng trường `mode` của sự kiện `session`. Giá trị `auto` là theo dõi trực tiếp, `pinball` là quay về Pinball. Chọn cùng chuỗi ải, đội ban đầu và cấu hình máy. Dùng thời gian toàn phiên và mã ải đầu, cuối để so sánh. Khi ở Pinball, nhiều ải có thể trôi qua giữa hai lần đọc mã ải nên số lượt triển khai không phản ánh số ải đã qua.
- Khi ở Pinball, `TransitionHints` dùng logcat để xác nhận popup Tuyển Chọn Tatari Mới đang ở trên cùng, theo thiết bị, PID và `instanceId`. Ảnh hiện tại dùng để tìm nút X. Nếu thiếu pop, hai khung mới có cảnh Chiến dịch và không còn X sẽ xóa trạng thái popup. Khi worker Pinball báo lỗi hoặc thử lại, `errors.jsonl` và `events.jsonl` có thể chứa trường `logcat` với lần mở view gần nhất chưa thấy đóng và tối đa 12 sự kiện push/pop, gồm tên view và `instanceId`. Nếu `available` là `false`, kết quả này đến từ lần đọc trước hoặc không có dữ liệu.

**Monitor chỉ ghi khi phiên kết thúc.** Trong lúc chạy, tool giữ các dòng JSON gần nhất trong RAM, tối đa 4 MiB dữ liệu đã mã hóa. Sau khi nhấn **Stop**, chờ phiên kết thúc rồi kiểm tra thời gian cập nhật của file. GUI không hiển thị thông báo ghi log hiệu năng. Phiên kết thúc bình thường, dừng sớm, lỗi và thử lại đều có log. Một lần tự thử lại dùng cùng mã phiên, chỉ lưu khi lượt cuối kết thúc. Khi đóng cửa sổ, worker Chiến dịch được phép hoàn tất việc dừng và ghi log. Buộc tắt tiến trình hoặc mất điện trước khi ghi sẽ mất dữ liệu đang giữ trong RAM.

- `%APPDATA%\GameTool\campaign\output\performance.jsonl` chứa phiên vừa kết thúc.
- `performance.1.jsonl` chứa phiên liền trước. Sao chép file sau mỗi phiên nếu muốn so sánh nhiều cấu hình.
- `run_end` có trạng thái, thời lượng và tổng số sự kiện từng loại trong cả phiên. Nếu có `truncated`, dữ liệu chi tiết đầu phiên đã bị loại. Các phân vị chỉ áp dụng cho phần còn lại.
- Monitor chỉ lưu chỉ số, loại sự kiện, mã ải, family và tọa độ trong game. Không có ảnh, serial, URL, PID, nội dung logcat hay thông báo lỗi thô. Log hoạt động, ảnh chẩn đoán lỗi và cache thẻ hiện có được quản lý riêng.

Chạy từ thư mục mã nguồn bằng PowerShell với Python 3.11 trở lên. Công cụ tổng hợp chỉ dùng thư viện chuẩn.

```powershell
$folder = Join-Path $env:APPDATA "GameTool\campaign\output"
python scripts/campaign_metrics.py "$folder\performance.jsonl"
python scripts/campaign_metrics.py "$folder" --by-turn
python scripts/campaign_metrics.py "$folder" --stage 35-55
```

Dùng `--run` với mã phiên nếu cần lọc riêng. `--by-turn` nhóm theo phiên, ải và lượt chuẩn bị đánh. Các sự kiện trước khi đọc được mã ải ở lượt 0. Kiểm tra `skipped` nếu đọc file bị ngắt giữa dòng.

| Nhóm | Cách đọc |
|---|---|
| `capture` | Xem P50/P95 của tổng thời gian lấy ảnh, tuổi ảnh, nguồn ảnh, lý do chuyển nguồn và số ảnh bị loại. `adb_ms` tính từ lúc bắt đầu screencap. `wgc_ms` là phần thời gian còn lại của lệnh lấy ảnh WGC, có thể gồm khởi động dự phòng. |
| `button`, `transition_hint` | Điểm nút, lượt cần dò rộng và tín hiệu chuyển cảnh còn mới. Chỉ dùng tín hiệu đã kiểm tra PID và thời gian thiết bị để điều chỉnh chờ. Trước khi bấm vẫn phải nhận diện ảnh. |
| `formation`, `recall`, `filter`, `scan`, `scroll` | Thời gian tải đội, thu hồi, đổi hệ, số lượt quét và thời gian cuộn. |
| `recognition`, `indexed`, `geometry`, `fallback`, `color` | Theo dõi thời gian nhận diện, số điểm khớp hình học, độ phủ, đối thủ thứ hai và chênh điểm. `index` là chi phí tạo chỉ mục lần đầu theo hệ. |
| `cache`, `learning`, `reuse` | Hit/miss theo lần tra cứu, số mẫu lưu, loại hoặc cách ly và số thẻ giữ nguyên hình. Một thẻ có thể được tra nhiều lần. |
| `stability`, `drag`, `count_wait`, `confirmation` | Đo kiểm tra thẻ ổn định, tuổi ảnh lúc duyệt kéo, thời gian thực thi input và thời gian xác nhận. `duration_ms` là thời gian di chuyển yêu cầu. `hold_ms` là thời gian giữ thẻ của PostMessage. `drag.ms` gồm cả giữ thẻ. |
| `retry`, `wrong_family`, `wrong_slot`, `unverified_slot` | Xem theo lượt và đối chiếu `confirmation.redirected` để nhận biết ca được chuyển về ô hợp lệ. |
| `deployment`, `battle_start` | Tổng thời gian xếp đội và thời gian mở trận. Tách lượt xếp không thành công khi so sánh. |

Không cộng các pha lồng nhau. Ví dụ `confirmation` đã bao gồm `count_wait`. `deployment` đã gồm nhận diện, kéo và xác nhận. Để so máy yếu, giữ cùng phiên bản game, cấu hình, đội ban đầu và ải. Chạy nhiều lượt, nhóm kết quả theo nguồn ảnh thực tế trong `capture.backend` và tách lần đầu học thẻ khỏi các lần sau. Ghi số lần xếp lại, trận thua, sai family, sai ô và tổng số ải qua được cùng với P50/P95. Không suy rộng P95 từ vài lượt.

## Nhận diện và thao tác

Mẫu đã học chỉ gợi ý danh tính. Tool đối chiếu ảnh độc lập qua catalog, mẫu đã kiểm chứng hoặc bộ nhận diện cũ. Chỉ học từ lần kéo trực tiếp đã xác minh danh tính trên bàn và không chuyển hướng. Cache giới hạn 3 biến thể mỗi family, tier, trạng thái và hệ, tối đa 384 ảnh cho mỗi profile và bộ phiên bản. Đổi build game, catalog hoặc phiên bản bộ nhận diện sẽ dùng thư mục khác. Nếu không đọc được build, phiên chạy chỉ học trong RAM.

Chỉ mục SIFT và FLANN chạy trên CPU, tạo khi cần và dùng lại trong runtime. Tool thử ảnh chuẩn hóa trước, sau đó thử vùng chân dung từ khung gốc lớn khi cần. Nếu vẫn thiếu điểm khớp, tool lấy thêm phần dưới khuôn mặt phía trên hàng sao, phóng vùng này lên 1,5 lần và kiểm tra lại bằng cùng tiêu chuẩn hình học. Log ghi `indexed.expanded=true` khi có bước này. Nếu vẫn chưa xác nhận được thẻ, tool mới chuyển sang bộ dò dự phòng. Độ phân giải thiết bị giữ nguyên.

Có thể bổ sung tối đa 4 PNG chân dung đáng tin cậy cho từng dạng ở `assets/campaign/apk/<versionCode>/<tên file catalog bỏ .png>/`. Chỉ đọc thư mục đúng build. Không kèm dữ liệu xuất của build 4437.

Khi nạp Campaign, tool tính sẵn điểm thả cho 25 ô của mỗi kiểu lưới và các điểm thử lại. Khi bàn trống, tool dò bốn đường phân hàng trên nền để xác định lưới. Nếu không thấy rõ, tool chọn vùng giao giữa các kiểu lưới và giới hạn điểm thử lại trong ô nét đứt. Sau đó tool xác định kiểu lưới từ ảnh mới. Hai lần thử lại thành công với cùng độ lệch ở hai ô khác nhau, có xác nhận family trên bàn, cho phép ưu tiên điểm đó trong lượt xếp hiện tại. Một lần hụt sẽ loại ưu tiên này. `drag.offset` bằng 0 cho điểm mặc định, 1 cho điểm phía trên và 2 cho điểm phía dưới. `drag.start` và `drag.end` ghi tọa độ nhấn và thả theo khung 540 × 960.

Tool nhận diện vòng sáng trắng hoặc vàng quanh nút hệ. Nếu vòng sáng bị che trong lúc danh sách thẻ vẫn khớp với hệ vừa xác nhận, tool dùng lại kết quả đó. Khi phát hiện hệ khác, nhiều vòng sáng hoặc danh sách thay đổi mà hệ chưa rõ, tool kiểm tra khung hình mới, chọn lại hệ nếu cần và quét lại thẻ. Bộ đếm phải khớp với số quân đã đặt. Monitor ghi `filter_recovery` cho các trường hợp này và `edge_deferred` khi hoãn nhận diện thẻ bị cắt để cuộn tiếp.

Với WGC, nếu ảnh đã quá 150 ms sau khi nhận diện, tool lấy ảnh mới và kiểm tra lại thẻ, bộ đếm, hệ và lưới trước khi kéo. Khi thẻ đã xác minh vẫn ở cùng vị trí và chỉ có thay đổi nhỏ ở chân dung, tool dùng lại kết quả nhận diện (`reuse` với `reason=drag_refresh`). Mỗi lần phải quét lại, `rescan` ghi nguyên nhân, số lần liên tiếp, hệ, family và tọa độ. Sau 5 lần liên tiếp không thể xác minh, lượt xếp đội dừng để tránh kéo nhầm. GUI chỉ báo “Đang kéo” hoặc “Đang kéo lại” sau khi vượt qua các kiểm tra này.

Ngay từ thẻ đầu tiên, PostMessage giữ 160 ms rồi di chuyển 10 bước trong 150 ms. Lần hụt thứ hai nâng thời gian giữ lên 180 ms, từ lần hụt thứ ba là 200 ms. ADB giảm thời gian di chuyển từ 900 xuống 600 ms theo bước 100 ms.

Nếu bộ đếm chưa tăng, WGC bắt đầu kiểm tra kéo hụt sau 600–1.500 ms tùy phản hồi gần đây (`count_wait.miss_check_ms`). Ba ảnh mới liên tiếp cùng hệ, cùng thẻ còn kéo được và bộ đếm giữ nguyên cho phép kết thúc chờ sớm (`stable_miss`). Tool đọc lại bộ đếm và tìm lại thẻ trước khi thử tiếp. Lần thử lại đầu tiên sau khi xác nhận hụt giữ 200 ms và di chuyển 150 ms. Nếu vẫn hụt hoặc đã hết thời gian chờ thông thường, thời gian di chuyển khi thử lại là 900 ms.

Khi bộ đếm tăng đúng một, thẻ đã triển khai vẫn khớp phần ảnh ngoài dấu tích và chỉ ô đích thay đổi, tool dùng family đã xác minh trước khi kéo. Nếu có dấu hiệu mâu thuẫn, tool kiểm tra lại trên bàn. `confirmation.position` ghi bằng chứng vị trí. `confirmation.identity` ghi xác nhận trực tiếp trên bàn, đây là điều kiện để học thêm mẫu thẻ.

## Replay offline

```sh
rtk uv run python scripts/bench_campaign_cards.py --runs 3
rtk uv run python scripts/bench_campaign_deploy.py --runs 2 --metrics output/campaign-simulation
rtk uv run python scripts/campaign_metrics.py output/campaign-simulation --by-turn
```

Replay thẻ dùng 38 vị trí có sẵn, một lượt làm nóng, không cache tự học. Ô (144, 645) trong `roster_31_66_rockwu.png` có râu trắng và giáp đá như `gopher/t3-bastogard.png`. Dùng family Gopher cho ô này. Hai ca yêu cầu từ chối là thẻ bị cắt và Polarpaw dễ nhầm ở 32-55.

Replay 15 thẻ dùng ảnh thật của túi, mô phỏng nguồn ảnh, input, bộ đếm và danh tính trên bàn. Script kiểm tra điểm thả trong ô đích, đủ 15 thẻ và không kéo trùng. Mỗi lượt tạo runtime mới, có tính chi phí khởi tạo chỉ mục theo hệ trong quá trình kéo. Chạy lần lượt không cache, cache trống, cache đã học. `real_board_detector_15` đo bộ dò bàn riêng. Tham số `--baseline-ref` chỉ thay file `direct.py`. Để so sánh toàn bộ bộ nhận diện, chạy script với từng bản mã nguồn độc lập.

## Kết quả replay ngày 29/12/2026

Apple M4 Pro, macOS ARM64, một luồng OpenCV, tắt OpenCL. Đối chiếu mã nguồn `ddfef7a` và bản làm việc với cùng script và nhãn. Bản cũ chỉ nạp thêm bộ ghi monitor của script để chạy cùng giao diện benchmark. Các lượt chạy khi máy còn có tác vụ nền. Kết quả là mốc tham khảo cho bộ ảnh này.

| Phép đo | Trước | Sau |
|---|---:|---:|
| 38 vị trí, lượt đầu gồm khởi tạo chỉ mục khi cần | 8,69 s | 4,61 s |
| 38 vị trí sau làm nóng, trung vị 3 lượt | 6,79 s | 1,65 s |
| P50 / P95 theo vị trí | 192 / 213 ms | 3,8 / 205 ms |
| 15 thẻ không dùng cache, trung vị 2 lượt | 10,38 s | 5,99 s |
| 15 thẻ cache trống, trung vị 2 lượt | 15,91 s | 6,02 s |
| 15 thẻ cache đã học, trung vị 2 lượt | 9,36 s | 6,09 s |
| Dò danh tính trên bàn riêng, 15 ô | 10,28 s | 10,57 s |

Cả hai bản khớp 36 family và từ chối 2 ô theo kịch bản. Lần đo có gắn bộ đếm khi cache trống cho 46 → 16 lần gọi nhận diện và 11.500 → 560 phép so mẫu có mặt nạ bên trong nhận diện. Số lần gọi lấy khung hình trong mô phỏng là 91 → 93, không tương đương số lần chụp ADB thực tế. Độ trễ cao ở các ca cần dò lại và chi phí nhận diện trên bàn vẫn còn.

Khi thử riêng PostMessage với đích giả, 15 lần kéo đủ 180 thông điệp mất 17,04 s ở nhịp cũ và 12,97 s với phản hồi nhanh giả lập. Không cộng phép đo này vào replay 15 thẻ. Chưa đo thời gian qua ải, FPS hay tỉ lệ kéo sai trên LDPlayer thật.
