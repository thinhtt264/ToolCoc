# Game Tool v2

Python 3.11+ nhận diện trực tiếp các crop trong `assets/` trên màn hình Android đã chuẩn hóa
540×960. Không cần ảnh full frame để làm template. ADB là backend mặc định trên Android
Studio emulator (macOS) và LDPlayer (Windows). Trên Windows, tab Câu Cá chụp riêng cửa sổ
LDPlayer bằng Windows Graphics Capture và gửi thao tác bằng PostMessage; có thể dùng
SendInput khi LDPlayer không nhận PostMessage.

## Chuẩn bị

- Cài [Bun](https://bun.sh/) và [uv](https://docs.astral.sh/uv/) cho máy phát triển.
- Bật ADB trên emulator. `adb devices` phải hiển thị đúng một thiết bị, hoặc truyền
  `--serial <device-id>` sau lệnh Bun.
- Có thể giữ Pixel 8a ở 1080×2400. Nếu game hiển thị trong vùng 9:16 có viền đen, tool
  tự tách vùng game rồi chuẩn hóa về 540×960 và ánh xạ click về màn hình thật. Nếu game
  hiển thị toàn màn hình 9:20, tool giữ tỉ lệ và dùng frame 540×1200.

## Lệnh qua Bun

```bash
bun run test
bun run lint
bun run typecheck
bun run typecheck:windows
bun run build
bun run capture -- --output output/current.png --serial <device-id>
bun run diagnose -- --image output/current.png
bun run bench -- --image output/current.png
bun run run:avd -- --serial <device-id>
bun run run:ldplayer:window
bun run run:ldplayer:sendinput
```

Trên LDPlayer, dùng `bun run run:ldplayer -- --serial <device-id>` lúc phát triển.
Mọi lệnh đều đọc `config/artifact_adventure.yaml` và `assets/` từ thư mục dự án. Có thể
truyền `--config` và `--assets` để chọn flow và thư mục crop khác.

`diagnose` in score/vị trí ứng viên kể cả khi dưới ngưỡng, lý do từ chối, tâm nút, điểm
bấm dự kiến và nhãn màu; lệnh này không click. Trước khi
chạy thật, nên chụp một ảnh ở mỗi màn hình rồi kiểm tra score và tâm. Nếu crop bị sai tỉ
lệ, sửa danh sách `scales` trong YAML. Nếu ROI lệch, sửa `roi` hoặc bỏ ROI để tìm toàn
frame. Vùng màu của `choice` được tính tương đối từ crop `btn_fight` đã tìm thấy.
`bun run build` tạo wheel/sdist Python trong `dist/`; lệnh này chạy được trên macOS.
`bun run gui` mở giao diện desktop để thử bố cục trên máy phát triển; chức năng tự tìm
LDPlayer chỉ chạy trên Windows.

### Cấu hình màn hình LDPlayer

Chọn một trong bốn cặp sau trong phần cài đặt của LDPlayer, rồi khởi động lại giả lập.

| Độ phân giải dọc | DPI |
| --- | --- |
| 1080×1920 | 480 |
| 900×1600 | 400 |
| 720×1280 | 320 |
| 540×960 | 240 |

Khi bấm **Start** ở Phiêu Lưu Cổ Vật, Câu Cá, Chiến dịch hoặc Săn vàng, GameTool
tự đọc độ phân giải và DPI Android qua ADB. Tool chỉ chấp nhận màn hình **dọc** với
đúng một trong bốn cặp trên. Nếu màn hình ngang, độ phân giải khác hoặc DPI sai,
tool dừng trước khi bấm và hiện hộp thoại ghi cấu hình hiện tại cùng bốn cặp được hỗ trợ.
GameTool không tự đổi cài đặt LDPlayer. Kích thước cửa sổ Windows không ảnh hưởng
đến việc kiểm tra cấu hình Android.

Máy yếu có thể thử **720×1280, 320 DPI**. Với ảnh rộng dưới 675 px, Chiến dịch
không giữ thêm ảnh chi tiết của dải thẻ Tatari. Hãy kiểm tra nhận diện và thao tác
kéo thả trên game thật sau khi đổi cấu hình.

Lệnh `run` dùng cùng bốn cặp. Khi chạy qua WGC hoặc DXCam, tool cần ADB để
kiểm tra màn hình Android. Có thể chỉ định `--adb` và `--serial` cho đúng giả lập.

### Ghi chú nhận diện Phiêu Lưu Cổ Vật

Ảnh `assets/photo_2026-11-14_16-05-09.jpg` đã được dùng để kiểm tra nhánh đỏ 25% + 10%.
Nhánh xanh hiện dùng màu tham chiếu trong plan; chưa có ảnh thật gần mốc 40% để xác nhận
thời điểm game đổi màu.

## Chiến dịch — kéo đội hình trực tiếp

Mở màn triển khai đội hình Chiến dịch trên LDPlayer như ảnh mẫu, chọn tab **Chiến dịch**
và bấm **Start**. Tool kiểm tra [cấu hình màn hình LDPlayer](#cấu-hình-màn-hình-ldplayer), rồi đối
chiếu thanh **Đã triển khai** cùng hai nút **Triển Khai Nhanh** và **Tự Động Chiến Đấu**.
Kết quả hiển thị trong tab và log riêng tại `%APPDATA%\GameTool\campaign\output`.
Tool đọc mã màn bằng ảnh mẫu và nhận diện chữ số, rồi tra đội hình trong
`assets/campaign/formations.bin`. Tất cả đề xuất được đọc ngoại tuyến, kể cả khi mất mạng.
Bảng 5 × 5 chỉ để xem. Di chuột lên ô để xem tên Tatari hoặc mở liên kết nguồn của đội.
Dùng **←** và **→** để chọn cả đội trong danh sách đề xuất. Khi đang chạy, lựa chọn
được áp dụng ở lần triển khai kế tiếp nếu đội còn trong dải đề xuất và còn lượt ở ải đó.
Tool nhận diện đội theo family và vị trí, kể cả khi thứ tự đề xuất hoặc tier thay đổi.

Lần đầu vào màn xếp đội, tool bấm **Thu hồi tất cả**, lọc túi theo hệ rồi kéo đúng family Tatari
đến ô của đội hình đề xuất. Mọi tier trong cùng family đều dùng được. Sau mỗi lượt kéo,
tool kiểm tra cả số lượng đã triển khai lẫn ô vừa có Tatari; nếu ô khác mẫu hoặc không thể
xác nhận ô mới, tool dừng lượt triển khai và ghi chẩn đoán. Cache thẻ được nạp khi worker
bắt đầu và cập nhật sau khi kéo được xác nhận; tiến hóa hoặc đổi sao làm ảnh thẻ đổi sẽ
khiến cache miss và nhận diện lại. Xem [quy tắc nhận diện và kiểm tra ô kéo](docs/campaign-deployment.md).

Chọn chế độ trước khi bấm **Start**. Tool lưu ngay cả thao tác chọn và bỏ chọn vào
`%APPDATA%\GameTool\campaign\settings.json`. Nếu ghi lỗi, tool báo lỗi và khôi phục
lựa chọn đã lưu. Bấm **Stop** hoặc chờ phiên kết thúc để đổi chế độ.

- **Mặc định** — theo dõi trực tiếp từng ải. Sau ba lần thua ở cùng ải, tool đổi đội.
- **Tự động chiến đấu · Quay lại trang Pinball để tối ưu thời gian** — khi xác nhận
  trận đang chạy và có nút **Quay lại**, tool về Pinball theo dõi ô TV. Tool chờ mây vàng
  ổn định hoặc mở ngay khi hiện BOSS. Khi thua, tool mở báo cáo, bấm **Thử Lại**
  rồi đọc lại ải. Nếu đội vẫn được đề xuất liên tục, tool đổi sang đội kế tiếp còn lượt
  và theo dõi trực tiếp đến khi qua ít nhất một ải. Nếu đã ra ngoài dải, tool xếp đội
  theo ải mới và về Pinball sau khi tự động chiến đấu bắt đầu.

Mỗi đội có tối đa ba trận thua mỗi ải, kể cả đội bạn chọn. Ví dụ khi bật Pinball
và cả ba đội đều thua, thứ tự là A × 1 → B × 3 → C × 3 → A × 2 rồi dừng.
Nếu chỉ có A, đội này đánh thêm hai trận sau lần thua đầu. Tool chỉ tính thua cho đội
đã đánh, giữ số lượt khi worker thử lại trên cùng thiết bị và đặt lại khi đổi ải
hoặc bắt đầu phiên mới. Số trận thua chỉ được giữ trong bộ nhớ.

[Hướng dẫn monitor và benchmark](docs/campaign-performance.md) giải thích
cách đọc file `performance.jsonl` được ghi khi phiên kết thúc, kể cả khi bấm **Stop**.

Nếu đã quét và kiểm tra lại túi vẫn thiếu quân phù hợp, tool dừng ngay và liệt kê
các Tatari chưa tìm thấy trong hộp thoại lỗi. Lỗi kỹ thuật khi đọc túi hoặc kéo quân
vẫn được thử lại một lần trong cùng phiên và không tính là trận thua.
Chẩn đoán lỗi kéo chứa số lượng, thẻ đã chọn, tọa độ kéo và thay đổi ảnh ở từng ô.

Để thử trực tiếp trên AVD đang hiển thị màn Chiến dịch:

```bash
bun run test:campaign -- emulator-5554
```

Lệnh này gọi cùng worker với tab Chiến dịch, tiếp tục theo dõi sau mỗi trận và ghi sự kiện
JSON vào terminal. Bấm Ctrl+C để dừng. Ảnh và chẩn đoán nằm trong `output/campaign_e2e/`.

### Cập nhật kho đội hình dành cho developer

Đóng tool trước khi thay asset trên Windows. Chạy `rtk bun run campaign:sync` để tải
[TaTaTool](https://tatatoolvn.com/vuot-ai), [Critter Formations](https://critterformations.com/)
và [dữ liệu Campaign của StageGuideHub](https://stageguidehub.com/data/campaign.json).
Lệnh dùng lại dữ liệu StageGuideHub khi ETag chưa đổi và giữ các đội thành viên đã lưu
trong snapshot. Nếu chưa có cache StageGuideHub và số đội giảm so với tệp đóng gói,
lệnh tự tra API cho các màn bị thiếu. Có thể chủ động cập nhật bài đăng thành viên qua API.

- `rtk bun run campaign:sync -- --stageguide-stage 34-21` cập nhật thêm màn 34-21.
  Lặp lại `--stageguide-stage` để chọn nhiều màn.
- `rtk bun run campaign:sync -- --full` duyệt toàn bộ 80 chương, mỗi chương 80 màn.
  Lệnh này cần hàng nghìn request. Nếu bị ngắt, chạy lại cùng lệnh để tiếp tục từ
  `output/campaign-research/stageguidehub-progress.json`. Tệp tự xóa khi cập nhật thành công.

StageGuideHub dùng `board` hoặc `reviewedBoard`, bỏ qua bài chỉ có ảnh. Chỉ dùng
`campaignRangeStages` khi màn chưa có mục riêng. Đội thành viên chỉ áp dụng cho màn đã đăng.
Mỗi màn giữ một đội cho mỗi bố cục family và vị trí, kể cả khi khác tier, glitter hay level.
Các đội từ TaTaTool, Critter Formations và `scripts/campaign_seed.json` giữ thứ tự cũ.
Đội mới của StageGuideHub nối sau, cũng xếp theo cấp giảm dần rồi theo bố cục.

Xem các đội bị loại tại `output/campaign-research/rejected.json`. Để dựng lại từ dữ liệu
đã tải, dùng `rtk bun run campaign:sync -- --snapshot output/campaign-research/snapshot.json.gz`.
Nếu số đội của một ải giảm, lệnh giữ nguyên asset cũ. Khi đã xác minh nguồn chủ động
bỏ đội hình, có thể thêm `--allow-fewer-variants`. Lệnh vẫn từ chối nếu mất cả ải.
Chỉ tệp nhị phân trong assets đi cùng bản phát hành. Build và chạy game đều không tải đội hình.

### Tra đội hình

Để nhập mã màn và xem object đội hình được đề xuất, chạy:

```bash
bun run campaign:positions -- 35-35
bun run campaign:positions -- 35-35 --json
bun run campaign:positions
```

Nếu bỏ mã màn, script sẽ hỏi trên terminal. Mặc định script in bản xem trước dạng mảng
Python gồm các dict `element`, `families`, `placements`. Runtime Python gọi trực tiếp
`get_campaign_deployment_groups()` để nhận tuple các `CampaignElementGroup`, không cần
đọc hoặc parse đầu ra terminal. `--json` chỉ dùng khi muốn truyền kết quả cho tiến trình khác.
Vị trí dùng tọa độ `hàng-cột`, tính từ góc trên trái, bắt đầu từ `1-1`. Kết quả chia theo
**hệ → family → Tatari/vị trí**;
mỗi hệ xuất hiện một lần để có thể chọn bộ lọc hệ, xử lý hết nhóm rồi chuyển sang hệ khác.
Thứ tự hệ và family theo lần xuất hiện đầu tiên trên bàn. Bản JSON có thêm bậc, đường dẫn
ảnh và nguồn dữ liệu để các bước tự động hóa tiếp theo sử dụng. Script đọc dữ liệu đội
hình tham khảo theo mã màn; nó chưa nhận diện từng Tatari đã triển khai từ ảnh chụp màn
hình.

```python
from gametool.features.campaign.formations import get_campaign_deployment_groups
from gametool.desktop.session import resource_root

groups = get_campaign_deployment_groups("35-35", resource_root() / "assets")
for group in groups:
    for family in group.families:
        for placement in family.placements:
            print(group.element, family.family, placement.tatari.name, placement.row, placement.column)
```

Ảnh Tatari nằm trong `assets/tatari/`, với tên, bậc và đường dẫn tương đối trong
`manifest.json`. Runtime có thể tra cứu bằng `TatariCatalog`:

```python
from gametool.desktop.session import resource_root
from gametool.tatari_assets import TatariCatalog

catalog = TatariCatalog(resource_root() / "assets")
reference = catalog.get("Ashlarva", 2)  # Firecoil, bậc 2
same_name = catalog.find_name("Firecoil")
all_images = catalog.entries
```

`reference.image_path` là đường dẫn tuyệt đối đến PNG để nạp bằng OpenCV khi xây dựng bộ
nhận diện. `get()` trả về `None` nếu nhánh hoặc bậc không có trong manifest.
`reference.element` lấy từ `assets/tatari/elements.json`, nhận một trong năm giá trị
`fire`, `water`, `grass`, `rock`, `lightning`. Bảng tĩnh bao phủ 70 dòng tiến hóa và 260 ảnh;
tra cứu theo tên hoặc nhánh/bậc là tra cứu trong bộ nhớ sau khi nạp catalog. Hai dòng
Bonobean và Wattail có đủ ảnh T1–T4 trong thư mục asset. Metadata hệ chỉ dùng sau khi đã
nhận diện được Tatari, chưa tự nhận diện Tatari từ màn hình.

## Câu Cá — bấm nút vào lượt

Mở trang chủ **Cuộc Thi Câu Cá** trên LDPlayer rồi chọn tab **Câu Cá** và bấm **Start**.
Tool nhận diện viền tròn xanh của nút ở giữa phía dưới màn hình và bấm để thả câu. Sau đó
tool chờ bảng **Ngay! Kéo cần đi!** cùng nút tím xuất hiện rồi bấm nút tím. Khi thanh
progress xuất hiện, tool theo dõi mốc mồi câu và vùng vàng trên từng khung hình; mốc
được dự đoán đi vào vùng vàng thì bấm nút tím. Tốc độ mốc được đặt sẵn trong source
(178 px/giây trên khung chuẩn 540 px); hai ảnh đầu xác định chiều chạy, sau đó tool
phản xạ vị trí tại hai giới hạn thanh và tính cả độ trễ chụp ảnh, gửi click. Tool nhắm vào nửa giữa
của vùng vàng; nếu ảnh đến chậm hơn 250 ms và sai số dự đoán lớn, tool bỏ qua cú bấm
đó để chờ lượt kế tiếp. Với ảnh còn mới, tool tính thời điểm mốc đến giữa vùng vàng
rồi hẹn click ngay từ trước khi mốc đi vào vùng, bất kể vùng vàng rộng hay hẹp. Vùng vàng có thể dài ngắn và nằm ở bất kỳ vị trí
nào trên thanh. Tool tiếp tục căn các lượt sau, chỉ bấm một lần cho mỗi lần mốc đi vào
vùng vàng. Thanh progress có thể không xuất hiện trong một lượt. Khi bảng kết quả hiện,
tool bấm nút xanh **Nhận Ngay** nếu có. Với bảng kết quả không có nút đó, tool bấm
vào khoảng trống bên trái dấu X và thử lại sau mỗi 150 ms nếu khung hình mới vẫn
hiện bảng và dấu X. Tool bỏ qua điểm bấm nếu phát hiện vật cản ở đó trên màn hình
thả câu hoặc trên lớp phủ. Lượt kết thúc khi về trang chủ.
Nếu thanh progress biến mất mà chưa về trang chủ, tool chờ thêm 10 giây trước khi kết thúc.
Tab Câu Cá chạy liên tục. Sau khi đóng bảng kết quả hoặc nhận thưởng, tool chờ 250 ms
từ lúc nhận diện lại trang chủ trước khi thả câu. Tool kiểm tra số mồi và hệ số trên
hai khung hình trước khi thả. Nếu nút thả câu vẫn hoạt động sau 500 ms, tool thử lại
tối đa 3 lần. Bấm **Stop** để dừng hoặc nhập ngưỡng **Dừng khi còn**.
Nếu để trống, tool vẫn kiểm tra đủ mồi cho hệ số hiện tại.
**Start** chỉ lưu ngưỡng mồi tại `%APPDATA%\GameTool\fishing\settings.json`.
Tool bỏ qua số lượt và thời gian nghỉ đã lưu ở phiên bản cũ.
Tab luôn hiển thị số lượt câu **Thành công** và **Thất bại** trong phiên mở app.
Màn kết quả hoặc phần thưởng được tính một lần thành công; lượt kết thúc không có hai
màn đó được tính thất bại. Lỗi kỹ thuật và tạm dừng không tăng bộ đếm thất bại.
Vùng biểu tượng cần câu ở giữa nút xanh được bỏ khỏi mẫu nhận diện vì cần câu thay đổi theo bậc.
**Stop** hủy phiên khi tool còn đang chờ. Sự kiện và ảnh tạm dừng
được lưu trong `%APPDATA%\GameTool\fishing\output`.

Flow nằm ở `config/fishing.yaml`. Hai sprite `txui_fish_btn01.png` và `txui_fish_btn02.png`
trong `assets/fishing/` lấy từ game VN 0.51.1, bản vá 200757. Tool nạp một lần khi
khởi chạy, so khớp viền trên và kiểm tra màu để loại nút bị khóa hoặc che tối.
Hai mẫu riêng dùng cho thông báo cá cắn và đầu thanh tiến độ.

Để chạy liên tục trên AVD khi đang mở trang chủ Câu Cá:

```bash
bun run test:fishing
```

Script dùng `emulator-5554` mặc định, không nghỉ giữa các lượt (0 ms) và chạy vô hạn cho tới khi bấm Ctrl+C; có thể
truyền serial khác bằng `bash scripts/test-fishing-avd.sh <serial>`. Để chạy một lượt,
dùng `bun run test:fishing:once`.
Script tự chuyển vào thư mục gốc của source. Log và ảnh lỗi/tạm dừng luôn nằm trong
`output/fishing_e2e/` của source, kể cả khi gọi script từ thư mục khác.
Trên Mac, lệnh test chụp trực tiếp cửa sổ Android Emulator để theo kịp thanh progress;
ADB chỉ dùng để xác định kích thước màn hình và gửi thao tác. Cấp quyền **Screen Recording**
cho ứng dụng terminal đang chạy lệnh trong System Settings → Privacy & Security,
sau đó mở lại terminal nếu macOS yêu cầu. Nếu thiếu quyền hoặc cửa sổ emulator không hiện,
lỗi được ghi vào `output/fishing_e2e/errors.jsonl`.

Để chạy cùng đường chụp cửa sổ nhanh của tab Câu Cá trên Windows với LDPlayer:

```powershell
bun run test:fishing:ldplayer
```

Lệnh này cũng chạy vô hạn. Dùng `bun run test:fishing:ldplayer:once` để chạy một lượt.

Để mở GUI từ mã nguồn trên Windows, dùng `bun run gui:windows`. Bản `GameTool.exe`
đã đóng gói thư viện chụp cửa sổ. Windows Graphics Capture giữ luồng hình của LDPlayer
khi cửa sổ khác che lên; không thu nhỏ LDPlayer vì game có thể ngừng vẽ khung hình.
Khi cửa sổ không phát khung hình mới, tool lấy ảnh qua ADB và vẫn bấm nhanh qua
PostMessage nếu vùng game còn hợp lệ. Nếu vùng game đổi vị trí, tool dùng ADB cho cả
ảnh và thao tác đến khi phiên chụp tiếp theo bắt đầu. Ảnh ADB có thể chậm hơn khi căn
thanh Câu Cá. Sự kiện terminal nằm trong `output/fishing_ldplayer_e2e/`.

Khi chạy Câu Cá, `events.jsonl` trong thư mục output của module ghi nguồn ảnh hiện tại,
lý do WGC chuyển sang ADB, thời gian lấy frame và việc frame sau click là ảnh mới hay cũ.
Khi phiên tạm dừng hoặc lỗi, `errors.jsonl` trỏ đến `traces/trace_*/trace.json` và tối đa
8 ảnh gần nhất. Trace ghi điểm khớp, ngưỡng và lý do từng detector không nhận diện được;
riêng Câu Cá còn có trạng thái thanh tiến độ, nút kết quả và bộ dự đoán thời điểm click.
Tab desktop dùng `%APPDATA%\GameTool\fishing\output`; lệnh test dùng
`output/fishing_e2e/` trên Mac hoặc `output/fishing_ldplayer_e2e/` trên Windows.

Có thể chép nguyên thư mục trace từ Windows sang Mac rồi chạy lại phần nhận diện trên
các ảnh đã lưu bằng cùng phiên bản `config/fishing.yaml` và `assets/fishing/`:

```bash
uv run gametool diagnose-trace --config config/fishing.yaml --assets assets \
  --trace /duong/dan/toi/trace_... > output/fishing_e2e/replay.json
```

Lệnh này phát lại **nhận diện trên từng ảnh** để so điểm và lý do; thử click thật và tốc
độ lấy ảnh vẫn cần chạy trên Windows.

## An toàn và hiệu chỉnh

- `ClickGate` đặt khoảng cách click tối thiểu 1 giây cho các flow thông thường.
  Riêng Câu Cá bấm theo chuyển màn và vị trí mốc vàng, không thêm độ trễ ngẫu nhiên.
- Sau click, tool chờ anchor đổi hoặc hết 5 giây; retry tối đa 3 lần rồi tạm dừng.
- Màu lạ, màn hình không nhận diện quá 30 giây hoặc vượt 40 click/phút sẽ tạm dừng và lưu
  frame vào `output/` cùng log `errors.jsonl`.
- Flow nhận ba màu tỷ lệ: xanh, vàng, đỏ; lựa chọn trong GUI quyết định khi nào rút lui.
  Bộ đọc glyph là module tùy chọn và
  chưa bật trong flow vì chưa có đủ crop chữ số.
- `accept` hoặc việc game quay về màn **Bắt Đầu Phiêu Lưu** sau khi đã vào lượt kết thúc
  một session. Đếm đuốc đang tắt vì chưa có crop chữ số `0`.
- Nút `advance` thử hai crop chữ từ AVD và LDPlayer trong vùng đáy màn hình, rồi dùng
  offset `[0, -45]` để bấm gần tâm vòng tròn. Kiểm tra điểm này trên `diagnose` trước
  khi chạy phiên thật.
- Matcher hiện dùng OpenCV grayscale CCOEFF. Mask chữ cho `tap_continue` được tạo tự động
  từ crop bằng Otsu. Có thể thêm matcher, policy hoặc action bằng class mới rồi đăng ký trong
  `config.py` / `engine.py`; popup mới chỉ cần thêm `interrupts` trong YAML.

## GameTool cho LDPlayer trên Windows

Trên máy build Windows có Bun, uv và Android platform-tools:

```powershell
$env:ADB_PATH = 'C:\path\to\platform-tools\adb.exe'
bun run test
bun run lint
bun run typecheck
bun run package:win
```

Lệnh tạo thư mục `dist/GameTool/` bằng PyInstaller `onedir`. Chạy `bun run package:setup`
để tạo `dist/GameToolSetup.exe`; gửi installer này cho người dùng. Họ chỉ cần mở một
instance LDPlayer và bấm **Start**. App tự tìm cửa sổ LDPlayer, xác định ADB serial của
instance đó và kiểm tra [cặp độ phân giải và DPI](#cấu-hình-màn-hình-ldplayer) trước cú click đầu tiên. Nếu không
tìm được instance, có nhiều instance mà chưa chọn cửa sổ, ADB chưa bật hoặc cấu hình sai, app
ghi lỗi trong bảng log và không click. Có thể chọn cửa sổ trong menu **LDPlayer**.

**Stop** dừng sau thao tác ADB đang thực hiện hoặc trong lúc chờ giữa hai lượt. Ô
**Timeout click (ms)** là thời gian chờ màn hình đổi sau mỗi click trước khi retry.
**Nghỉ giữa lượt (ms)** mặc định 5000 ms; **Số lượt** mặc định 1. Tick **Chạy vô hạn** để
lặp cho đến khi bấm Stop. Sau mỗi lượt, app đợi màn hình **Bắt Đầu Phiêu Lưu** xuất hiện
rồi mới chạy tiếp. **Apply** hoặc **Start** áp dụng và lưu các giá trị tại
`%APPDATA%\GameTool\settings.json`. GameTool giữ khoảng cách click tối thiểu 1 giây
và các giới hạn an toàn trong flow. Log và ảnh khi tạm dừng lưu tại
`%APPDATA%\GameTool\output`.
Mỗi module lưu sự kiện thường trong `events.jsonl`, còn lỗi, tạm dừng và các lần thử lại
trong `errors.jsonl`. Thư mục GUI
của các module đang hiển thị lần lượt là `output`, `fishing/output`, `campaign/output` và `rally/output`
dưới thư mục dữ liệu GameTool. Nút chung
**Mở thư mục log** mở thư mục tương ứng với tab đang chọn. Các script terminal dùng
thư mục `output/` trong source như chỉ định bởi lệnh chạy.

### Săn vàng · Auto Join Tổng Tấn Công

Mở bản đồ, chat Liên Minh hoặc danh sách Tổng Tấn Công trước khi bấm **Start**.
Nếu chạy lại ngay trong danh sách, bot xác minh tiêu đề và nút đóng rồi quét tiếp
từ vị trí hiện tại. Bot chờ màn hình và thẻ ổn định
ít nhất 250 ms, riêng nút **Tham gia** trong chi tiết và danh sách cần 350 ms. Các mốc
này dựa trên ảnh và chưa xác nhận được thời điểm game thực sự cho phép chạm.

Trong danh sách, bot đọc tên, đồng hồ và số chỗ của từng hàng. Khi hết mục có thể
tham gia trên màn hình, bot kéo xuống từng đoạn có phần chồng nhau. Bot chỉ đóng
danh sách sau hai lần kéo ở hai vị trí mà tên và vị trí các hàng vẫn giữ nguyên
khi màn hình ổn định. Số lần kéo không bị giới hạn ở 8.

Bot nhận dạng mỗi lượt theo hình ảnh vùng tên người mở và giờ hết hạn suy ra từ
đồng hồ đếm ngược, cho phép lệch 3 giây. Cùng người có thể mở nhiều lượt.
Khi chưa đọc được giờ, bot giữ dấu nhận dạng tối đa 5 phút từ lúc bấm để tránh gửi
trùng. Bộ nhớ tồn tại khi worker chạy lại trong cùng phiên ứng dụng.

Sau một lần gửi, bot đợi tối đa 6 giây để tìm **Đã tham gia**, **Đang chờ** hoặc
**Chờ chấp thuận** trên đúng rally. Khi màn chi tiết chồng lên bảng kết quả đã
hoàn tất và nút vẫn xanh, bot chờ tối đa 16 giây. Nếu hết hạn mà chưa xác nhận,
bot không tăng bộ đếm. Khi đóng chi tiết hoặc danh sách, nếu vẫn thấy đúng màn
hình ổn định sau 8 giây, bot tìm lại nút đóng và thử thêm một lần.

Khi nhận diện Đấu trường, bot bấm **Quay lại** một lần. Với hồ sơ nổi trong chat,
bot gửi một lần Back qua ADB. Bot chờ thấy bản đồ hoặc chat ổn định rồi mới tiếp tục.
Nếu thấy bộ sưu tập, bot chỉ bấm **X** khi nhận ra cả nhãn phần thưởng và nút đóng.
Nếu sau 8 giây vẫn kẹt, bot tạm dừng. Đưa game về bản đồ hoặc chat rồi bấm **Start**.

Khi kiểm tra một lần bấm nhầm, mở `rally/output/events.jsonl` và tìm sự kiện gần thời
điểm xảy ra lỗi. Trường `input` ghi số thứ tự ảnh, tuổi ảnh lúc gửi, thời gian gửi
và tọa độ chuẩn hóa nếu có. Xem thêm `trace` của lần tạm dừng hoặc lượt chưa xác nhận.

Để tự gửi lỗi lên PostHog EU Cloud, điền `POSTHOG_PROJECT_TOKEN` vào `.env` ở thư mục
dự án khi chạy từ source, hoặc `%APPDATA%\GameTool\.env` khi chạy bản Windows.
`POSTHOG_HOST` mặc định là `https://eu.i.posthog.com`; biến môi trường hệ thống được ưu
tiên hơn giá trị trong file. Khi token để trống, app chỉ ghi log local. Sự kiện lỗi trên
PostHog chứa stack trace, phiên bản app, hệ điều hành, dữ liệu sự kiện và nội dung cuối
của tối đa 8 file log text liên quan (48 KB mỗi file). Tên file, kích thước và trạng thái
bị cắt bớt đi kèm để biết giới hạn chẩn đoán. PostHog Error Tracking không nhận file
đính kèm trực tiếp; ảnh chụp và toàn bộ file gốc vẫn nằm ở thư mục log local.

### Thống kê sử dụng ẩn danh

Đặt `POSTHOG_USAGE_PROJECT_TOKEN` trong `.env` để bật thống kê. Tool gom dữ liệu
trong bộ nhớ và chỉ xếp hàng gửi nền **một sự kiện `app_session` cho mỗi phiên mở**
khi GUI đóng hoặc lệnh `gametool run` kết thúc. Không có heartbeat hay gửi liên tục.
Sự kiện chứa thời điểm bắt đầu/kết thúc, số giây hoạt động, các module đã dùng,
số lần khởi chạy mỗi module và phiên bản app; không chứa UID game, ảnh hay log.
Phiên bị tắt cưỡng bức có thể không kịp gửi. Một UUID lưu trong `%APPDATA%\GameTool\install_id`
giúp đếm số bản cài hoạt động theo ngày/tuần. Đây không phải số người chính xác nếu
một người dùng nhiều máy hoặc nhiều người dùng chung một máy. Xóa file này sẽ tạo
mã mới. Đặt `POSTHOG_USAGE_ENABLED=false` trong `.env` của thư mục dữ liệu để tắt
thống kê sử dụng trên máy đó.

Để bản Windows phát hành tự gửi thống kê, đặt GitHub repository variable
`POSTHOG_USAGE_PROJECT_TOKEN` trước khi chạy workflow **Build Windows Setup**.
Có thể đặt thêm `POSTHOG_USAGE_HOST`; mặc định là PostHog EU Cloud. Token thống kê
được đóng gói trong app, vì vậy chỉ dùng **project token** (không dùng personal API
key). Cấu hình này không bật gửi log lỗi; `POSTHOG_PROJECT_TOKEN` vẫn dành riêng cho
phần chẩn đoán lỗi ở trên. PostHog nhận IP của kết nối để suy ra vị trí gần đúng;
trong Project Settings nên bật **Discard client IP data** nếu chỉ cần thống kê theo
quốc gia. GeoIP không phải vị trí GPS và có thể sai khi người dùng dùng VPN.

Trong PostHog, dùng Trends với `app_session` và phép đếm **Unique users** để xem số
bản cài hoạt động; đếm tổng sự kiện để xem tần suất mở tool, breakdown theo `Country`
để xem phân bố quốc gia. `modules_used` là mảng tên module và `module_start_counts`
chứa số lần khởi chạy từng module trong phiên; có thể dùng SQL breakdown với
`arrayJoin` để xem số phiên dùng mỗi module.

**Rút lui khi tỷ lệ** mặc định **Đỏ**: xanh/vàng đánh, đỏ rút. Chọn **Vàng** để rút ở
vàng hoặc đỏ; chọn **Khô máu** để đánh ở cả ba màu. Màu không nhận diện được vẫn tạm dừng.
Khi một session tạm dừng hoặc phát sinh lỗi trong lúc chạy, app chờ 3 giây rồi thử lại
từ màn hình hiện tại, tối đa 5 lần. Lỗi lúc chờ màn bắt đầu cũng được thử lại. Sau khi
session chạy xong, bộ đếm retry về 0. Hết 5 lần mà vẫn lỗi, app dừng và giữ log cùng
ảnh chụp để kiểm tra.
Nút **Xóa log** xóa bảng log, cả hai file log và toàn bộ ảnh capture trong
`%APPDATA%\GameTool\output`. Nếu đang chạy, app dừng session trước rồi xóa;
cấu hình vẫn được giữ lại.

PyInstaller phải chạy trên Windows để tạo và thử file `.exe`. `bun run build` trên macOS
chỉ tạo wheel/sdist Python, không tạo được file Windows `.exe`.

## Tạo một file setup khi chỉ có Mac

Khi phát hành phiên bản mới, tăng `version` trong `package.json` và viết
`changelogs/X.Y.Z.md` tương ứng. Python package, file setup Windows và các script
tạo tag/release đều đọc phiên bản từ `package.json`. Có thể dùng skill
[$release](.agents/skills/release/SKILL.md) với `patch`, `minor` hoặc `major`
để Codex chuẩn bị cả hai file trước khi duyệt. Xem trước bằng `rtk bun run release:preview`.
Khi push lên `main`, nếu thiếu file hoặc nội dung trống thì workflow dừng trước khi build.

Repo có workflow [Build Windows Setup](.github/workflows/build-windows-setup.yml). Mỗi lần push
lên `main`, GitHub Actions dùng Windows runner để build `dist/GameTool/`, biên dịch
hai installer bằng Inno Setup và tải `GameToolSetup.exe` cùng `GameToolUpdate.exe` lên
GitHub Release. File setup dùng để cài mới; file update-only được phát hành qua R2.
GitHub Release sử dụng nội dung changelog. Nếu tag `vX.Y.Z` đã trỏ đến một commit
khác, build mới cùng version không triển khai manifest và không gửi Discord.
Vào mục **Releases** của
GitHub repository, tải trực tiếp file setup và gửi cho người dùng cuối. Mỗi Release có tag
gồm version và commit rút gọn, nên có thể xác định đúng source của file setup. Có thể chạy
thủ công từ **Actions → Build Windows Setup → Run workflow** trên `main` để kiểm tra build;
chạy thủ công không phát hành installer. Người dùng
cuối chỉ cần chạy file setup; không cần Bun, uv, Python hoặc source. Trong setup có ô
**Create a desktop shortcut**, mặc định chọn. Biểu tượng của app, shortcut và setup
được tạo từ `assets/logo.jpg`; chạy `bun run icon:build` nếu thay ảnh logo.

Nếu bạn có máy build Windows, chạy `bun run package:setup` tại repo để tạo
`dist/GameToolSetup.exe` và `dist/GameToolUpdate.exe`. Script sẽ tự gọi `bun run package:win` trước. Máy build cần Bun,
uv, Android platform-tools và Inno Setup 6; đặt `ADB_PATH` và `ISCC_PATH` nếu công cụ ở
đường dẫn khác mặc định. Máy Mac không chạy được `package:win` hoặc `package:setup` trực
tiếp vì PyInstaller tạo binary theo hệ điều hành đang chạy.

App kiểm tra `version.json` trong nền khi khởi động. Khi người dùng đồng ý cập nhật,
app tải `GameToolUpdate.exe` từ R2 vào `%APPDATA%\GameTool\updates`, xác minh kích thước và SHA256
theo manifest đã ký, chạy setup ở chế độ `/VERYSILENT`, thoát, rồi setup mở lại app sau
khi cài xong. `GameToolUpdate.exe` từ chối chạy như bản cài mới: nó yêu cầu
`/VERYSILENT /UPDATE=1` và bản GameTool đã được cài bằng Inno Setup. `GameToolSetup.exe`
cài vào `%LOCALAPPDATA%\Programs\GameTool` không cần quyền admin,
tạo shortcut Desktop và Start Menu, và đăng ký mục gỡ cài đặt. Config, log và dữ liệu
cập nhật nằm trong `%APPDATA%\GameTool`. Bản onedir không hỗ trợ tương thích ngược
với bản onefile.

## Thông báo phát hành trên Discord

1. Trong Discord, vào **Server Settings → Integrations → Webhooks**, tạo webhook
   cho kênh thông báo và đặt tên cùng ảnh đại diện cho GameTool.
2. Dán URL gốc của webhook vào **Settings → Secrets and variables → Actions →
   New repository secret** của GitHub với tên `DISCORD_WEBHOOK_URL`. Giữ kín URL.
3. Khi workflow đã có trên `main`, vào **Actions → Notify Discord → Run workflow**
   trên `main` để đăng [bài đầu tiên](changelogs/1.3.3.md) khi bản đang phát hành
   vẫn là `1.3.3`. Quy trình thủ công kiểm tra lại manifest và hai file tải xuống
   cho phiên bản trong `package.json`, không build hoặc deploy lại.

Các phiên bản tiếp theo tự gửi sau khi **Deploy Signed Update** xác minh bản cập nhật.
Tiêu đề Discord dẫn đến đúng GitHub Release của commit đã deploy. Nếu nội dung dài,
Discord hiển thị đoạn đầu kèm liên kết đọc tiếp. Lỗi gửi không thay đổi bản đã triển khai.

Khi cần thử lại, chạy **Notify Discord** trên `main`. Workflow dùng ghi chú ẩn trong
GitHub Release của bản đã deploy để tránh gửi trùng. Giữ nguyên `<!-- discord:ID -->`
khi sửa ghi chú. Nếu thấy `<!-- discord:pending -->` trong chế độ chỉnh sửa release,
hãy kiểm tra kênh trước. Nếu tin đã đăng, thay `pending` bằng ID tin nhắn.
Nếu chắc chắn chưa đăng, xóa ghi chú ẩn này rồi chạy lại workflow.

## Chuyển người dùng Windows sang bộ cài mới qua Discord

GameTool hỗ trợ chuyển đổi từ bản Python `1.4.0`. Ở chế độ bình thường,
GameTool vẫn chạy như cũ. Chỉ bật chuyển đổi khi đã thử cài bản mới và xác nhận
người dùng có thể tải bộ cài qua [Discord](https://discord.gg/JvdbQy6zz).

1. Vào **Actions → Manage Python Migration → Run workflow** trên `main`.
2. Chọn kênh đang dùng (ví dụ `1.x`), `force_migration`, phiên bản đích (ví dụ `2.0.0`) và URL mời
   dạng `https://discord.gg/...`. Kiểm tra lại phiên bản và liên kết trước khi chạy.
3. Workflow ký lại `version.json` trên Firebase, tăng `sequence` và đặt phiên bản
   tối thiểu bằng bản Python đang phát hành. Các bản cũ như `1.3.3` sẽ cài bản
   Python này qua updater hiện có. Để chuyển sang `2.x`, người dùng tải
   `GameToolSetup.exe` và chạy bộ cài sau khi đóng ứng dụng.
4. Để gỡ chặn, chạy lại với `normal`. Workflow khôi phục mức tối thiểu trước khi
   bật chuyển đổi. Người dùng mở lại ứng dụng khi có mạng để nhận cấu hình mới.

Ứng dụng kiểm tra khi mở và mỗi 5 phút lúc chạy. Khi nhận lệnh, GameTool dừng
tác vụ và chỉ hiện cửa sổ hướng dẫn. CLI Windows dừng với thông báo và liên kết.
Nếu mất mạng, chính sách đã ký gần nhất vẫn có hiệu lực. Máy chưa nhận lệnh
có thể tiếp tục dùng bản cũ đến khi kết nối lại.

Workflow dùng chung khóa ký và tài khoản Firebase với **Deploy Signed Update**.
Kênh `1.x` dùng `/version.json`, `releases/` trên R2 và biến `MIN_SUPPORTED_VERSION`.
Kênh `2.x` dùng `/v2/version.json`, `v2/releases/` và `MIN_SUPPORTED_VERSION_V2`
(mặc định `2.0.0`). Trạng thái và dữ liệu cập nhật của bản 2.x nằm trong
`%APPDATA%\GameTool\v2`. Cả hai bản dùng chung thư mục cài đặt và cài đặt cá nhân.
Mỗi lần deploy phải giữ cả hai manifest đã ký. Chỉ kênh đang bật chuyển đổi
mới bị chặn phát hành bản tiếp theo. Dùng workflow trên `main` để đổi chính sách,
tránh chạy lại các workflow cũ chỉ triển khai một manifest.
Biểu tượng Discord đóng gói trong `assets/discord.png` lấy từ
[bộ nhận diện Discord](https://discord.com/branding).
