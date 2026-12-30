# Đổi đội hình chiến dịch sau ba trận thua

## Mục tiêu và các quyết định đã thống nhất

Tool thu thập tất cả biến thể từ các nguồn công khai, chuẩn hóa và gộp trước khi đóng gói. Khi chơi, tool chỉ tra cứu theo ải trong tài liệu nội bộ, không truy vấn mạng và không xếp hạng theo nguồn. Mỗi đội được thử tối đa ba trận thua đã xác nhận ở ải hiện tại trong một lần chạy. Khi hết đội, giữ cách dừng và thông báo hiện có. Không tự quay lại đội đầu. Người dùng có thể bấm chạy lại để thử mọi đội từ đầu sau khi nâng cấp tài khoản.

## Các phương án

Truy vấn nhiều website lúc chơi phụ thuộc mạng. Đóng gói từng nguồn riêng vẫn phải gộp lúc tra cứu. Người dùng chọn gộp sẵn để giảm dung lượng, tránh đánh lại cùng đội và cho phép thêm nguồn mà không đổi luồng chơi.

Với yêu cầu chỉ đọc ải đang chơi, đề xuất một tệp nhị phân có chỉ mục, mở chỉ đọc bằng mmap. SQLite dễ truy vấn linh hoạt nhưng có thêm chi phí cho mỗi truy vấn. Gzip theo chương nhỏ hơn nhưng phải bung cả chương. Gzip toàn bộ buộc nạp lại cả kho hoặc giữ dữ liệu trong RAM.

Khảo sát trên máy phát triển, dữ liệu đã nằm trong bộ nhớ đệm của hệ điều hành. Với 4.096 ải ngẫu nhiên, trung vị 9 lượt đo lấy khối byte của một ải bằng mmap khoảng 0,13 µs mỗi ải, SQLite chỉ đọc khoảng 0,69 µs, seek/read khoảng 1,74 µs. Giải nén riêng chương bằng gzip khoảng 5,75 µs, chưa tính tìm ải. Đây là phép đo mẫu trong bộ nhớ đệm, chưa tính khởi động, dựng đối tượng Tatari hoặc triển khai quân. Cần đo lại trên bản đóng gói Windows.

## Thu thập và chuẩn hóa

- Chạy đồng bộ chủ động trên máy phát triển, ngoài quá trình chạy game và build phát hành. Một adapter cho mỗi nguồn, cùng trả chương, danh sách ải cụ thể, ô, tên hoặc mã quân, tier và cấp đề xuất nếu có. TaTaTool lấy toàn bộ trang dữ liệu công khai của chế độ vượt ải và danh mục Tatari, đối chiếu thống kê độ phủ. CritterFormations lấy mọi thẻ đội hình trên từng trang chương kể cả khi các dải ải chồng nhau. Nhập thêm hai bản ghi cục bộ hiện có khi chuyển đổi.
- Lưu bản chụp dữ liệu và báo cáo theo nguồn ngoài thư mục assets để có thể xây lại khi offline. Phân biệt chương được website xác nhận trống với tải thiếu. Nếu thiếu trang, lỗi định dạng mới hoặc mất ải đã có thì giữ bản tốt trước đó và báo lỗi. Xuất tệp tạm, kiểm tra đọc lại rồi thay thế nguyên tử khi tool đã đóng tệp. Không gọi mạng khi đóng gói.
- Chuẩn hóa qua catalog cục bộ, duyệt 25 ô theo hàng từ trên xuống, trái sang phải. Đối chiếu tên, tier và family, dùng bảng ánh xạ rõ ràng cho khác biệt đã xác minh như Flametail của TaTaTool và Firefox ở Sparkit tier 2. Xử lý glitter như bản thường. Cách ly cả đội nếu quân mơ hồ, sai ô, lặp ô, lặp family hoặc số quân ngoài 1–15. Báo lý do, không tự xóa quân. Cho phép đội dưới 15 quân như các chương đầu.
- Khóa so sánh là danh sách có thứ tự (hàng, cột, family chuẩn), giống formation_signature. Khác vị trí vẫn là đội khác. Trong một ải, mỗi khóa chỉ có một lượt thử. Nếu khác tier, chọn một bản thực có trong nguồn một cách xác định, ưu tiên bản có cấp đề xuất rồi sắp theo bộ tên và tier chuẩn, cuối cùng theo cấp tăng dần. Không ghép quân từ nhiều bản. Sắp đội theo khóa bố cục để đầu vào đổi thứ tự không làm đổi kết quả.
- Dùng chung bản ghi 25 ô trên toàn bộ kho nếu cả tên và tier giống nhau. Nếu cùng bố cục nhưng các ải cần hiển thị tier khác nhau thì cho phép lưu hai bản hiển thị. Cấp đề xuất đi theo liên kết ải–đội. Mã số bản ghi chỉ có ý nghĩa trong một phiên bản tệp.

Ảnh chụp ngày 30/12/2026 gồm 5.759 bản ghi TaTaTool, 1.876 Critter và 2 nội bộ. Khi loại 70 đội lặp family và 1 đội 16 quân, có 6.080 ải, 16.129 cặp ải–bố cục và 5.200 bố cục theo family. Có 735 ải một đội, 771 ải hai đội, 4.444 ải ba đội và 130 ải bốn đội. Đây là mốc kiểm tra lần nhập đầu, không cố định số chương hay số đội của các lần sau.

## Tệp nội bộ và cách tra cứu đề xuất

Một tệp trong `assets/campaign` được đóng gói cùng các tài nguyên hiện có. Tệp có dấu nhận dạng, phiên bản, số chương, số ô ải mỗi chương, vị trí và độ dài các vùng dữ liệu, từ điển mã quân tương ứng family và tier. Dùng số nguyên little-endian, mã 0 cho ô trống. Xác minh giới hạn kích thước khi ghi. Từ điển đi kèm giúp tránh phụ thuộc thứ tự manifest.

Với dữ liệu khảo sát và quy tắc chọn tier ở trên, có 5.525 bản ghi bàn hiển thị. Phần chỉ mục, liên kết và bàn chiếm 397.348 byte, khoảng 388 KiB trước header và từ điển. Con số này lớn hơn mẫu gzip 96 KiB chỉ giữ family. Đổi lại, khi chơi không cần giải nén hay dựng toàn bộ dữ liệu. Tận dụng nén của bộ cài khi phân phối.

1. Tính vị trí từ chương và ải bắt đầu từ 1, kiểm tra riêng cả hai giới hạn. Đọc hai offset 32 bit liền kề trong bảng chỉ mục, có phần tử kết thúc. Hai offset bằng nhau nghĩa là ải chưa có dữ liệu.
2. Mỗi liên kết gồm mã bàn 32 bit và cấp 16 bit, 0 nếu chưa biết cấp. Tính được tổng số biến thể từ độ dài đoạn. Đọc liên kết đang dùng và bàn tương ứng, gồm 25 mã quân 16 bit, tổng cộng 50 byte mỗi bàn. Không giới hạn bốn biến thể. Mỗi mã có quân trỏ đến một Tatari cụ thể trong catalog, giữ tên và tier. Khi tra cứu, trả đúng cấu trúc từng quân và vị trí mà luồng chọn và kéo đang dùng. Family là nhóm tiến hóa để so sánh và chọn quân tương ứng trong túi. Ví dụ Charflutter T3 và Chrysolaria T4 cùng nhóm Ashlarva.
3. Dùng một ánh xạ chỉ đọc cho vòng đời provider. Hệ điều hành phân trang theo nhu cầu, có thể đọc trước các trang lân cận. Khi khởi tạo chỉ đọc header và từ điển nhỏ. Không quét các bàn, không tạo sẵn đối tượng cho các ải. Chỉ chuyển đội được chọn thành CampaignFormation và FormationLookup. Dùng chung TatariCatalog với nhận diện. Đóng ánh xạ khi giải phóng runtime. Không dùng con trỏ seek chung giữa worker.

Đối chiếu kích thước, phiên bản và bảng mã lúc mở. Kiểm tra offset, mã bàn và mã quân lúc truy cập. Tệp lỗi phải báo lỗi qua luồng chẩn đoán, không dùng nhầm đội cũ. Với ải ngoài phạm vi hoặc trống hợp lệ, giữ luồng hiện có khi không có đề xuất và đủ 15 quân. Bỏ hoàn toàn truy vấn đội hình online khỏi runtime và CLI, kể cả khi thiếu ải hoặc lỗi tệp. Chỉ công cụ thu thập độc lập được truy vấn provider. Giữ API tra cứu một đội cho CLI với mặc định đội đầu. Giữ trường provider nội bộ, source_url rỗng, chỉ hiển thị cấp nếu có. UI và log hiển thị số thứ tự đội trên tổng số đội, số lần thua và lý do chuyển hoặc dừng.

## Trạng thái và chuyển đội

- Mỗi lần người dùng bấm chạy tạo trạng thái riêng trong RAM cho thiết bị đó, gồm ải đang chơi, khóa đội thực tế, số lần thua theo khóa và đội tiếp theo nếu đang chuyển. Không đọc, ghi hay xóa losses.json cũ. Không đặt bộ đếm trong cache runtime dùng lại giữa các lần chạy. Reset khi sang ải khác hoặc khi người dùng bắt đầu lượt chạy mới, kể cả cùng ải và cùng thiết bị. Worker tự thử lại do lỗi trong cùng lượt chạy vẫn dùng chung trạng thái.
- Sau khi nhận thua, bấm thử lại và xác nhận đúng ải bằng luồng hiện có. Chỉ ghi một lần cho trận vừa đánh, trước khi chọn và phát đề xuất mới cho UI. Không cộng khi chưa xác nhận, khi nhận diện lại cùng màn hình, khi triển khai lỗi hoặc khi chỉ khởi động lại worker. Nếu chưa biết đội vừa thua, không quy thua cho đội đề xuất mới.
- Thua lần một hoặc hai giữ đội. Lần ba đánh dấu đội đã hết lượt, chọn đội tiếp theo chưa hết lượt, phát sự kiện chuyển và triển khai ngay khi bàn sẵn sàng. Ghi nhớ đội sắp chuyển trong RAM trước khi kéo quân, chỉ ghi nhận đã triển khai khi xác nhận thành công.
- Khi mọi đội đã đủ ba lần thua, phát loss_limit và dừng lượt chạy hiện tại. Ví dụ 64-67 có ba đội khác nhau, tối đa chín trận thua mỗi lần chạy. Ải một đội vẫn dừng sau ba lần.
- Khi đã quét hết túi của hệ cần tìm và quét xác nhận lại mà vẫn không tìm thấy Tatari phù hợp cùng nhóm tiến hóa, báo lỗi thiếu quân và dừng ngay lượt chạy của thiết bị đó. Áp dụng cả khi tự động và chỉnh tay. Không đổi đội, không cộng thua, không tự chạy lại worker. Hiện một hộp thoại lỗi ghi rõ ải, số thứ tự đội trên tổng số đội nếu đang tự động, tên và tier từng quân đề xuất chưa tìm thấy trong lần quét. Ví dụ “Đã dừng ở ải 64-67 · Đội 2/3. Không tìm thấy Charflutter T3 hoặc dạng tiến hóa tương ứng trong túi. Vui lòng kiểm tra lại danh sách Tatari.” Không suy đoán quyền sở hữu từ ảnh. Lỗi đọc túi, ảnh không ổn định hoặc đã thấy quân nhưng kéo thất bại vẫn đi theo luồng lỗi kỹ thuật riêng.
- Đề xuất giữ nguyên quyền chọn đội khi bật chỉnh tay. Chờ người dùng xác nhận trước khi đánh. Đủ ba lần thua với cùng đội thì dừng bằng loss_limit, kể cả đội nằm ngoài danh sách. Không tự ghi đè đội chỉnh tay. Khi đổi sang một đội khác, dùng bộ đếm của chính đội đó. Khi tắt chỉnh tay, chế độ tự động bỏ qua các đội đã hết lượt có cùng khóa.
- Khi bật giữ đội thắng, tiếp tục theo quy tắc cũ về ải liên tiếp và trùm. Nếu đội giữ lại thua, chỉ tính cho đúng bố cục vừa đánh nếu thuộc danh sách ải này, rồi trở lại luồng đề xuất. Không phạt đội chưa ra trận.

## Kiểm chứng khi triển khai

- Dùng mẫu cố định offline cho phân trang, chương trống, dải chồng nhau, tên khác biệt, glitter, sai dữ liệu, lặp family, cùng quân khác ô và khác tier. Đảo thứ tự nguồn vẫn ra cùng tệp. Đọc lại từng ải và so với kết quả chuẩn hóa. Kiểm tra ải đầu, cuối, trống, ngoài phạm vi, tệp thiếu, cắt cụt và sai phiên bản.
- Đo riêng khởi động, tra cứu lần đầu, tra cứu lặp và bộ nhớ. Kiểm tra không dựng toàn bộ kho, không gọi mạng. Kiểm tra bản phân phối có tệp và mở được khi chỉ đọc.
- Kiểm thử thiếu một hoặc nhiều quân khi vẫn còn đội khác. Xác nhận dừng, chỉ báo lỗi một lần, liệt kê đúng quân, không đổi đội hay tự thử lại. Kiểm tra có quân cùng nhóm khác tier, quét lại tìm thấy quân, lỗi đọc túi và lỗi kéo không gây cảnh báo thiếu quân.
- Kiểm thử sau 3, 6, 9 lần thua, thắng giữa chừng, đổi ải cùng đội, chỉnh tay, giữ đội thắng, thiếu đề xuất, bỏ qua losses.json cũ, hai serial, lỗi trước và sau khi xếp quân, worker tự thử lại, người dùng bấm chạy lại cùng ải sau khi hết lượt và sự kiện UI. Chạy test, lint và typecheck theo AGENTS.md.

Tên hàm, cách tổ chức module, chi tiết header và công cụ đo giao cho bước triển khai. Chưa thay đổi mã chạy trong giai đoạn thảo luận này.
