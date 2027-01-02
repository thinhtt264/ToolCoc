<!-- CODEGRAPH_START -->
## CodeGraph

In repositories indexed by CodeGraph (a `.codegraph/` directory exists at the repo root), reach for it BEFORE grep/find or reading files when you need to understand or locate code:

- **MCP tool** (when available): `codegraph_explore` answers most code questions in one call — the relevant symbols' verbatim source plus the call paths between them, including dynamic-dispatch hops grep can't follow. Name a file or symbol in the query to read its current line-numbered source. If it's listed but deferred, load it by name via tool search.
- **Shell** (always works): `codegraph explore "<symbol names or question>"` prints the same output.

If there is no `.codegraph/` directory, skip CodeGraph entirely — indexing is the user's decision.
<!-- CODEGRAPH_END -->

## Kiểm tra trước khi hoàn tất

Khi yêu cầu chỉ là thảo luận, khảo sát, lập hoặc sửa kế hoạch, viết hoặc sửa tài liệu, không tự chạy toàn bộ test, lint hay typecheck. Chỉ kiểm tra nội dung liên quan hoặc chạy lệnh người dùng yêu cầu. Xét phạm vi công việc hiện tại, kể cả khi working tree có sẵn thay đổi từ việc khác.

Khi điều tra hoặc tái hiện lỗi, chỉ chạy các test cần thiết để tái hiện và xác nhận lỗi. Quy tắc này áp dụng cả khi thêm hoặc sửa test hay fixture phục vụ việc tái hiện. Chỉ chạy toàn bộ test, lint hoặc typecheck nếu người dùng yêu cầu.

Khi triển khai bản sửa lỗi hoặc thực hiện thay đổi khác đối với mã, kiểm thử, cấu hình chạy, quy trình build hoặc tài nguyên ứng dụng, kể cả khi kèm sửa tài liệu hay kế hoạch, AI agent phải chạy và đạt cả ba lệnh sau trên máy làm việc trước khi báo hoàn tất.

```bash
rtk bun run test
rtk bun run lint
rtk bun run typecheck
```

Khi áp dụng ba lệnh trên, chỉ báo hoàn tất khi cả ba trả về mã 0. Nếu môi trường không chạy được một lệnh, nêu rõ lệnh và lý do. Không báo kiểm tra đã đạt khi chưa có kết quả. GitHub Actions build không chạy hoặc cài các gói chỉ phục vụ kiểm thử.

## Debug bằng log khung hình

Khi điều tra lỗi từ chuỗi ảnh, xác định thao tác và thời điểm lỗi từ event trước. Chỉ mở các khung ngay trước, trong và sau thao tác đó nếu chúng giúp phân biệt nguyên nhân. Chỉ mở rộng khoảng xem khi bằng chứng còn thiếu; không mặc định quét hoặc chạy nhận dạng trên toàn bộ khung hình. Nêu rõ những khung đã dùng để kết luận.

## Tái hiện lỗi và duyệt phương án sửa

Khi tiếp nhận bất kỳ báo lỗi nào, thực hiện theo thứ tự sau.

1. Tái hiện lỗi trên phiên bản đang điều tra trước khi sửa mã. Ghi lại cách tái hiện, kết quả thực tế và kết quả mong đợi. Nếu chưa tái hiện được, báo rõ các bước đã thử và thông tin còn thiếu.
2. Sau khi tái hiện, báo cho người dùng nguyên nhân kèm bằng chứng, đề xuất phương án sửa và cách kiểm tra hồi quy. Nêu rõ phần nào của chẩn đoán còn là giả thuyết.
3. Chỉ bắt đầu sửa mã sau khi người dùng duyệt phương án cho lỗi đó, kể cả khi yêu cầu ban đầu đã đề nghị sửa lỗi.

## Sửa lỗi tận gốc

Khi được yêu cầu sửa lỗi, truy nguyên từ triệu chứng đến nguyên nhân gốc và sửa ở tầng sở hữu quy tắc đó. Xem xét các trường hợp khác đi qua cùng luồng, kể cả chuyển trạng thái, thử lại và dữ liệu cũ; chọn giải pháp xử lý chung dù cần refactor. Không vá riêng cho một ảnh, một màn hoặc một giá trị nếu cùng nguyên nhân còn có thể gây lỗi ở trường hợp khác. Thêm kiểm thử hồi quy cho nguyên nhân và các nhánh liên quan trước khi báo hoàn tất.

Khi người dùng chỉ yêu cầu chẩn đoán, nêu lý do và bằng chứng; không tự sửa mã cho lỗi đó.

Khi có ảnh chụp gây lỗi, lưu các khung liên quan tối thiểu vào `tests/fixtures` và tạo kiểm thử với kết quả mong muốn để lần sửa sau không làm lỗi tái phát. Nếu người dùng chưa yêu cầu sửa lỗi, đánh dấu bài kiểm thử lỗi đã biết bằng `xfail(strict=True)` và bỏ dấu này khi sửa; không viết kiểm thử xác nhận hành vi sai hiện tại là đúng. Không đưa cả chuỗi khung hình vào repository khi chỉ vài khung quanh thao tác đủ tái hiện lỗi.
