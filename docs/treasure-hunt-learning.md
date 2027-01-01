# Treasure Hunt · Thử nghiệm nhận diện và học mẫu

## Chạy trên Windows

Mở bàn trong LDPlayer, chọn đúng cửa sổ rồi bấm **Bắt đầu** trong tab Treasure Hunt. Có thể để màn ở **Tự động**. Người chơi tự dùng radar và tự đào. Bàn cũ tiếp tục dùng quy tắc theo màn. Trên bàn vàng 7×7, số màn chỉ dùng để nhận diện thay đổi lượt.

- Ô xanh xám nằm ngoài vùng đào. Ô đã mở có ảnh mảnh hoặc dấu ×.
- Dấu ngắm radar đã ổn định được ưu tiên và ghi 100% kể cả khi chưa có mô hình phù hợp. Vòng sáng đang quét không phải dấu ngắm.
- Các số còn lại là ước lượng theo mô hình. Chữ **Cao** dành cho các ô mô hình dự đoán sát 100%. Không dùng chúng làm nhãn để học.
- Thư viện mặc định nằm ở `%APPDATA%\GameTool\treasure-toolcoc.sqlite3`. Client tự đồng bộ khi bắt đầu theo dõi bàn vàng. Quy tắc kiểm tra phiên bản khi mở ứng dụng vẫn giữ nguyên.

## Dữ liệu và giới hạn

Bóng được chuẩn hóa thành mask 32×32. Các vị trí thử bao gồm cả hướng ngang và dọc. Các mảnh đã thấy được so với ảnh mẫu xoay 0°, 90°, 180° và 270°. Nếu chưa có mẫu, tỉ lệ hai cạnh của bóng cho một vài giả thuyết hình chữ nhật. Các trọng số ban đầu là giả định thử nghiệm. Client điều chỉnh độ tin cậy theo kết quả đào đã quan sát.

Bộ tính loại vị trí chồng lấn, nằm ngoài vùng đào hoặc bỏ sót ô đã trúng và dấu radar. Với tối đa 131.072 tổ hợp, tính trực tiếp trên các giả thuyết đã chọn. Vượt ngưỡng đó, bộ tính lấy mẫu có trọng số. Nếu không tìm được tổ hợp hợp lệ, chỉ hiển thị thông tin quan sát được. Kết quả lấy mẫu có thể kém chính xác khi ít tổ hợp thỏa mãn.

Client lưu ảnh RGB 28×28 của từng mảnh vừa lộ vào SQLite ngay trong màn. Khi đúng một bóng chuyển thành biểu tượng màu và các ô tương ứng biến thành đất, client học danh sách ô tương đối của vật phẩm. Các ô phải liền nhau theo cạnh, có từ 2 đến 49 ô và thiếu ảnh tối đa một ô. Hình chữ nhật cũ được đọc như danh sách ô đầy đủ. Ảnh mảnh 12×12 dùng để so khớp, icon 24×24 dùng để nhận diện. Ảnh thu từ màn hình có thể chứa nền.

Khi chỉ một ô chưa mở chuyển sang trúng hoặc hụt, client so sánh sai số bình phương của dự đoán trước khi đào với dự đoán có điều kiện theo từng mẫu. Bỏ qua ô đã có radar, lần chuyển màn và lượt thay đổi nhiều ô. Điểm được lưu theo mẫu và build. Mẫu cộng đồng mới bắt đầu với độ tin cậy thấp hơn mẫu tự học. Các bóng tương tự và hình trùng nhau sau khi xoay được nhóm khi tính trọng số.

Các phần có thể dùng độc lập trong `src/features/treasure_hunt`.

- `model.py` định nghĩa `Sample`, `Round`, `Evidence` và giao diện `Board`. `Round.sprite(index)` ghép các ảnh 28×28 thành RGBA, để trong suốt ô thiếu và khoảng trống.
- `library.py` quản lý SQLite, nhận diện thay đổi qua `Journal.observe` và lưu trạng thái để tiếp tục sau khi mở lại. `firestore.py` trao đổi dữ liệu với Firestore trực tiếp.
- `inference.estimate` nhận bàn, danh sách mẫu và điểm tin cậy. Có thể truyền từ điển `forecasts` để nhận dự đoán theo mẫu. `assistant.py` nối các phần này vào giao diện.

Ảnh kiểm chứng trong tests/fixtures/treasure_hunt gồm hai ảnh bàn nhỏ và khung 022, 026, 036 của lượt 4437. Đã che hai bên vùng người chơi. Kiểm tra xoay, học khi thu hồi và đồng bộ sử dụng thêm tình huống mô phỏng. Cần đo lại trên Windows với các lượt chơi thật để hiệu chỉnh.

## Đồng bộ mặc định

ToolCoc mặc định dùng project `toolcoc`. Khi hết bóng hoặc nhận diện được bàn mới, client gửi một gói mẫu thu nhỏ vào Firestore theo mã màn. Gói gồm bóng, hình chiếm ô, icon và ảnh mảnh 12×12. Client tải mẫu mới trong nền mỗi 10 giây và tính lại gợi ý khi SQLite cập nhật. Khi lỗi mạng, client giữ hàng đợi và thử lại sau 30 giây.

Lịch sử đầy đủ, ảnh 28×28 và điểm tin cậy lưu trong SQLite. Để chuyển lịch sử sang máy khác, đóng ToolCoc rồi sao chép tệp `%APPDATA%\GameTool\treasure-<project>.sqlite3`. `TOOLCOC_TREASURE_SHARE=0` chuyển sang thư viện cục bộ `treasure-local.sqlite3`. Dữ liệu từ thư viện cục bộ không được tự nhập vào thư viện chia sẻ.

### Cấu hình và kiểm thử

Tạo Firestore mặc định và document `treasure_v1/{build}` để cho phép ghi mẫu cho build đó. Project mặc định có build `yellow-v1`. Có thể đặt project và build qua `TOOLCOC_TREASURE_PROJECT` và `TOOLCOC_TREASURE_BUILD`. Luồng này chỉ dùng Firestore REST.

Đối chiếu `firebase/treasure.rules` với các collection đang dùng. Bỏ rule tổng quát cấp quyền ghi toàn database. Khi project chỉ có Treasure Hunt, có thể triển khai riêng Firestore Rules.

```sh
rtk firebase deploy --only firestore:rules --config firebase/treasure.json --project toolcoc
```

Firestore cho đọc mẫu verified tại `treasure_v1/{build}/models` và đọc hoặc tạo gói thu nhỏ tại `treasure_v1/{build}/contributions`. Các ghi chép cộng đồng do client gửi và được thử với độ tin cậy thấp. Nội dung sai định dạng sẽ bị client bỏ qua. Quyền ghi công khai có thể tiêu hao hạn mức Firestore, vì vậy quyền tạo chỉ áp dụng cho document gói mẫu có mã màn và giới hạn kích thước. Client không có quyền sửa hoặc xóa gói đã gửi.

Dùng Firebase CLI và JDK 21 để chạy bài thử trực tiếp. Bài thử tự đăng ký build trong Emulator.

```sh
rtk firebase emulators:start --config firebase/treasure.json --project demo-treasure --only firestore
rtk proxy env TEST_TREASURE_EMULATOR=1 uv run --extra dev pytest -q tests/test_treasure_emulator.py -k direct
```

Các bài kiểm tra giao thức Cloud Function cũ chạy với các emulator `auth,firestore,functions` và môi trường Python 3.12 trong `firebase/treasure/venv`.

## Đọc log Treasure Hunt trên Windows

Trong tab **Treasure Hunt**, bấm **Dừng** rồi **Mở thư mục log**. Chọn thư mục của lần chạy cần xem trong `%APPDATA%\GameTool\treasure_hunt\output\`. Tên thư mục bắt đầu bằng ngày giờ UTC và có mã riêng để phân biệt nhiều phiên. Mỗi lần bấm Bắt đầu sẽ tạo phiên mới. Khi báo lỗi, chỉ cần nén thư mục của phiên đó. Không gửi tệp refresh token hay SQLite trong thư mục GameTool.

Mỗi phiên có các tệp sau.

- `summary.json` ghi kết quả phiên, số sự kiện, số bản ghi bị bỏ và phân vị thời gian theo từng bước. File được cập nhật trong khi có hoạt động, khi gặp lỗi và khi kết thúc. Đợi trường `outcome` chuyển khỏi `running` trước khi sao chép. Nếu bị tắt đột ngột có thể thiếu sự kiện cuối.
- `events.jsonl` ghi từng sự kiện theo dòng. Khi log vượt khoảng 4 MiB, tệp trước được chuyển thành `events.1.jsonl`. Đọc tệp .1 trước tệp hiện tại. Chỉ gửi log này khi bạn không muốn kèm ảnh.
- Các PNG cắt vùng bàn, khay và dòng số màn của bàn vàng. Tối đa 48 ảnh gần nhất mỗi phiên. Ảnh có thể không còn sau khi xoay vòng hoặc khi luồng ghi quá tải. Tắt ảnh bằng cách đặt `TOOLCOC_TREASURE_IMAGES=0` trước khi mở tool. Các tệp chẩn đoán chỉ lưu tại máy và độc lập với lựa chọn chia sẻ mẫu. Kiểm tra ảnh trước khi gửi. Có thể xóa các thư mục phiên cũ khi không cần nữa.

Nếu ứng dụng thoát đột ngột trên Windows, kiểm tra thêm `%APPDATA%\GameTool\logs\crash.log` trước khi mở lại. Tệp này ghi ngăn xếp khi Python bắt được lỗi nghiêm trọng và được tạo lại khi mở ứng dụng. Nếu tiến trình bị hệ điều hành kết thúc, tệp có thể trống.

### Truy lỗi theo sự kiện

1. Tìm sự kiện `render` hoặc `preview` có gợi ý sai trong `recommended`. Dùng `run`, `frame` và `job` để tra ngược. `frame` tăng theo từng ảnh trong phiên, kể cả sau khi mở lại nguồn WGC. Chỉ số ô từ 0, theo thứ tự từ trái sang phải, từ trên xuống. Bàn 7×7 có ô 27 tại hàng 4 cột 7.
2. Đọc dòng `board` có cùng frame. `raw_stage` là số đọc trực tiếp, `stage` là số dùng sau khi đối chiếu chuyển màn. `stage_estimated` cho biết client đang ước tính số màn từ lượt trước. `changed` ghi các ô đổi trạng thái, `raw_aims` ghi dấu ngắm nhìn thấy ở ảnh ứng viên đầu tiên, `aims` ghi danh sách sau khi giữ lại dấu ngắm trước đó. `slots` là vị trí tương đối trong khay và cờ còn là bóng. `joined` ghi các cạnh nối ở bàn cũ. `visibility` và `board_lost` cho biết lúc mất nhận diện. Nếu không thấy bàn, kiểm tra `rejected.*` trong summary.
3. Chỉ mở ảnh được tham chiếu trong `images` của sự kiện liên quan. `before` là bàn xác nhận lần trước, `first` là khung ứng viên, `stable` là ảnh gần nhất lúc xác nhận. Hai mốc có thể dùng cùng tệp khi không có khung mới. Không lưu video hay tất cả ảnh chuyển động. Tác vụ quan sát không ghi thao tác chuột của người chơi.
4. Xem `solve` cùng job để biết danh sách giả thuyết, mã mẫu rút gọn, số cách đặt, phương pháp, số tổ hợp hợp lệ, lý do không có kết quả và xác suất từng ô. `coalesced` là trạng thái bị thay thế ở hàng đợi giao diện. `discarded` là tác vụ đã bỏ kết quả. `cancelled` nghĩa là luồng tính đã nhận lệnh hủy. `skipped` cho biết vì sao không tính.
5. `learning` cho biết có lưu mẫu hay không. Đối chiếu `key` với `upload`, `revision` của `dataset` với `solve`. `error` ghi giai đoạn lỗi, loại ngoại lệ và vị trí code. Nội dung ngoại lệ, URL và token không được đưa vào log này.

### Đo thời gian

Các số đo dùng đồng hồ đơn điệu, đơn vị ms. `at_ms` là thời gian Unix để đối chiếu bên ngoài. `summary.json` tổng hợp theo tên sự kiện và tên chỉ số. Mỗi chỉ số có số mẫu n, P50, P95 và giá trị lớn nhất trên tối đa 2.048 mẫu mới nhất. Mọi khung được đưa vào thống kê nếu hàng đợi còn chỗ. Log chi tiết chỉ lấy định kỳ với khung không đổi. Kiểm tra `dropped`, `images_skipped` và `image_errors` trước khi kết luận.

| Chỉ số trong summary | Ý nghĩa |
|---|---|
| frame.wait, no_frame.wait | Thời gian đợi nguồn trả ảnh hoặc báo chưa có ảnh |
| frame.age, frame.resize, frame.vision | Tuổi ảnh khi nhận, thu nhỏ, đọc và hợp nhất trạng thái |
| board.stable | Từ lúc WGC ghi nhận khung ứng viên đầu tiên đến khi bộ nhận diện xác nhận bàn |
| preview.radar | Từ cùng mốc ảnh đến khi gửi xong lệnh vẽ gợi ý có radar |
| solve.queue, solve.solve | Chờ luồng tính và tổng thời gian công việc trong luồng |
| solve.load, solve.inference | Đọc mẫu và tính toán bàn vàng, đã nằm trong solve.solve |
| render.result_wait, render.draw | Chờ giao diện nhận kết quả và thời gian gọi lệnh vẽ |
| render.end_to_end | Từ ảnh ứng viên đến khi gửi xong lệnh vẽ kết quả. Không tính lần chỉ cập nhật dataset trên bàn đứng yên |
| learning.learning, sync.sync | Xét lưu mẫu và thời gian một lượt đồng bộ |

Không cộng tất cả chỉ số vì có các khoảng lồng nhau. Mốc vẽ tính đến khi lệnh Tk trả về, chưa đo lúc màn hình vật lý thực sự đổi pixel. Không thể suy ra độ trễ từ cú bấm radar của người chơi đến lúc game hiển thị aim chỉ bằng log này.

