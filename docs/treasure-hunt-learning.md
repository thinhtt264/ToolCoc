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
- `library.py` quản lý SQLite, nhận diện thay đổi qua `Journal.observe` và lưu trạng thái để tiếp tục sau khi mở lại. `sync.py` trao đổi dữ liệu với Firebase.
- `inference.estimate` nhận bàn, danh sách mẫu và điểm tin cậy. Có thể truyền từ điển `forecasts` để nhận dự đoán theo mẫu. `assistant.py` nối các phần này vào giao diện.

Ảnh kiểm chứng trong tests/fixtures/treasure_hunt gồm hai ảnh bàn nhỏ và khung 022, 026, 036 của lượt 4437. Đã che hai bên vùng người chơi. Kiểm tra xoay, học khi thu hồi và đồng bộ sử dụng thêm tình huống mô phỏng. Cần đo lại trên Windows với các lượt chơi thật để hiệu chỉnh.

## Đồng bộ mặc định

Mỗi phiên bàn vàng dùng Firebase Auth ẩn danh và một luồng nền gọi HTTP Cloud Function. Khi hết bóng hoặc nhận diện được bàn mới, tool đưa một gói của màn vừa chơi vào hàng đợi SQLite. Mất dấu bàn tạm thời giữ lại trạng thái. Khi kết nối lại, client gửi lại cùng mã màn để backend loại bản trùng. Gói gồm ảnh mảnh, các mẫu đã xác nhận, vị trí gốc của từng mẫu và kết quả đào rõ ràng. Các mảnh chưa xác định vật phẩm cũng được gửi. Không gửi toàn màn hình, tên người chơi hoặc tài khoản game.

Client chờ thông báo Firestore qua Cloud Function, mỗi yêu cầu chờ tối đa 6 giây rồi nối lại. Chỉ tải phần mẫu mới theo số phiên bản. Gợi ý dùng bản sao SQLite và được tính lại khi dữ liệu đổi. Các mẫu verified cũ và danh sách thu hồi được kiểm tra định kỳ 5 phút. Lỗi mạng giữ hàng đợi và thử lại sau 30 giây.

Firebase lưu refresh token ở thư mục dữ liệu người dùng trong tệp `treasure-<project>.refresh`. Giữ tệp này riêng tư. Không đóng gói token hoặc khóa quản trị trong bản phát hành.

Mỗi project có tệp `treasure-<project>.sqlite3` riêng và mẫu phân tách theo build cấu hình. Dữ liệu từ thư viện local cũ không tự gửi. Nếu không chỉ định build, client dùng tên chung `yellow-v1`. Đặt build theo phiên bản thực tế để tách các đợt cập nhật.

### Khôi phục trên máy mới

Máy cũ cần đồng bộ thành công trước khi chuyển. Client ghi số lần đánh giá và tổng mức cải thiện theo mẫu vào từng màn. Khi nâng cấp SQLite cũ, client chụp lại điểm tích lũy một lần và gửi riêng vào `treasure_v1/{build}/profiles/{uid_hash}/baselines`. Màn cũ vẫn đọc được nếu thiếu trường `scores`. Điểm cũ chỉ khôi phục được khi máy còn giữ SQLite gốc đã đồng bộ bản chụp.

1. Đóng ứng dụng trên hai máy. Dùng phương thức chuyển tệp riêng tư để đưa `treasure-<project>.refresh` từ máy cũ vào thư mục GameTool trên máy mới. Giữ nguyên tệp của tài khoản khác nếu máy mới đang có sẵn một danh tính. Tệp này cấp quyền truy cập danh tính Firebase ẩn danh, cần bảo mật như mật khẩu.
2. Dùng cùng project và build. Đặt thêm `TOOLCOC_TREASURE_RESTORE=1` cho phiên cần khôi phục, mở Treasure Hunt và bắt đầu theo dõi bàn vàng. Sau khi đồng bộ thành công có thể bỏ biến này.
3. Client tải lịch sử của UID đã xác thực theo từng trang 10 màn, nhập vào SQLite và cộng điểm một lần theo mã màn. Các bản ghi khôi phục được đánh dấu đã gửi. Màn đang chơi và hàng đợi cục bộ được giữ lại. Chạy lại sau khi gián đoạn sẽ bỏ qua các trang đã nhập.

Có thể gọi `Exchange.restore(library, stop)` trực tiếp từ Python để khôi phục theo yêu cầu. Giá trị trả về là số màn mới được nhập. Nếu mất cả danh tính Firebase lẫn bản sao token thì máy mới sẽ không truy cập được lịch sử riêng của UID cũ.

### Thử bằng Emulator Suite

Dùng Python 3.12, Firebase CLI và JDK 21. Từ thư mục gốc tạo môi trường cho backend và chạy emulator với project thử. Không triển khai cấu hình này lên project đang dùng Hosting.

```sh
rtk uv venv --python 3.12 firebase/treasure/venv
rtk uv pip install --python firebase/treasure/venv/bin/python -r firebase/treasure/requirements.txt
rtk firebase emulators:start --config firebase/treasure.json --project demo-treasure --only auth,firestore,functions
```

Trên Windows đường dẫn Python trong venv là `firebase\treasure\venv\Scripts\python.exe`. Ở terminal thứ hai trên macOS hoặc Linux chạy kiểm tra hai client.

```sh
rtk proxy env TEST_TREASURE_EMULATOR=1 uv run --extra dev pytest -q tests/test_treasure_emulator.py
```

Để chạy giao diện Windows với emulator đang mở trên cùng máy, đặt biến cho tiến trình trước khi mở app. Ví dụ trong PowerShell với bộ ảnh build 4437.

```powershell
$env:TOOLCOC_TREASURE_PROJECT = "demo-treasure"
$env:TOOLCOC_TREASURE_API_KEY = "fake"
$env:TOOLCOC_TREASURE_BUILD = "4437"
rtk bun run gui:windows
```

### Trước khi dùng dịch vụ thật

1. Xác minh project đích và chi phí. [Cloud Functions yêu cầu gói Blaze khi triển khai](https://firebase.google.com/docs/functions/get-started). Bật [Anonymous Auth](https://firebase.google.com/docs/auth/web/anonymous-auth) và tạo Firestore mặc định. Giới hạn quyền của tài khoản chạy Function.
2. Dùng chính sách chặn client ghi hoặc đọc trực tiếp `treasure_v1`. Đối chiếu `firebase/treasure.rules` với security rules hiện có, đặc biệt các quyền cấp rộng. Không ghi đè rules toàn dự án bằng tệp thử. Giữ cấu hình Hosting cập nhật ứng dụng độc lập.
3. Rà soát giới hạn lưu lượng, chi phí đọc và chống lạm dụng trước khi phát hành rộng. Triển khai riêng codebase `treasure` ở `asia-southeast1`. Nếu dùng bản lưu R2 riêng, cấp `TREASURE_R2_BUCKET`, `TREASURE_R2_ENDPOINT`, `TREASURE_R2_ID`, `TREASURE_R2_SECRET` cho backend qua môi trường bảo mật. Bản thử chỉ lưu gói JSON mẫu vào R2 khi có cấu hình. Không dùng bucket public cập nhật ứng dụng cho dữ liệu mẫu.
4. Client lấy Web API key công khai của project `toolcoc` từ Firebase Hosting trong luồng nền. Có thể đặt project và Web API key riêng bằng biến môi trường. Đặt `TOOLCOC_TREASURE_SHARE=0` trước khi mở tool để chỉ dùng thư viện `treasure-local.sqlite3`. Không cấp service account cho máy người chơi.

### Dữ liệu trên Firebase

Mỗi màn nằm tại `treasure_v1/{build}/rounds/{uid_hash}-{round_id}`. Backend kiểm tra kích thước, định dạng, giới hạn 100 lượt gửi mới mỗi UID mỗi ngày UTC và ghi cả màn trong một giao dịch. Các mẫu mới nằm ở `models/{sha256}` với trạng thái `pending`. Client mới tự thử mẫu pending và cập nhật độ tin cậy bằng kết quả trên máy. Mẫu trùng nội dung dùng chung một bản. Thiết lập `blocked` sẽ gỡ mẫu khỏi bản sao cộng đồng trong lần đồng bộ danh sách thu hồi tiếp theo.

Giao thức cũ vẫn gửi từng mẫu và tải mẫu verified. Giới hạn 500 mẫu áp dụng cho danh sách verified cũ. Luồng mới tải từng trang tối đa 100 mẫu và giữ nguyên nhóm cùng phiên bản. Tính năng lưu R2 chỉ áp dụng cho giao thức cũ.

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

