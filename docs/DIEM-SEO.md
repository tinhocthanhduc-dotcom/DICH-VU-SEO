# Điểm SEO bài trên web

Tab **Điểm SEO** của mỗi khách: mọi bài viết, trang, sản phẩm trên web được chấm thang 100, bài điểm thấp nằm trên cùng.

## Chấm những gì

| Nhóm | Điểm | Tiêu chí |
| --- | --- | --- |
| Nội dung | 30 | độ dài (bài viết từ 1000 chữ, trang 500, sản phẩm 300), số mục H2, mục câu hỏi thường gặp, gạch đầu dòng/bảng |
| On-page | 25 | tiêu đề Google 30–70 ký tự, mô tả Google (Yoast) 120–165 ký tự, từ khóa ở tiêu đề, ở đoạn đầu/tiêu đề mục, đường dẫn gọn |
| Ảnh | 10 | ảnh đại diện, ảnh trong bài, alt |
| Link nội bộ | 15 | bài viết dẫn từ 2 link sang bài khác, có bài khác trỏ tới (không chấm cho trang và sản phẩm) |
| Google | 10 | lượt hiện, vị trí, lượt bấm 28 ngày (cần nối Search Console) |
| Không tranh từ khóa | 5 | không có bài khác của mình cùng tranh một từ khóa |
| Độ mới | 5 | sửa trong 12 tháng |

Mục nào chưa đủ dữ liệu (web không có Yoast, chưa nối Search Console, chưa rõ từ khóa chính) thì **bỏ khỏi thang**,
không trừ điểm. Từ khóa chính của bài: từ khóa đã chọn khi app viết bài đó, nếu không có thì từ khóa Google cho bài
hiện nhiều nhất.

Bài nháp trong app được chấm cùng thang (khối "Kiểm tra nhanh" ở trang bài, "Điểm SEO dự kiến").

## Ăn thịt từ khóa

- **Theo Google**: một từ khóa mà 2 trang của mình đều được hiện từ 10 lần, vị trí trong top 50.
- **Theo tiêu đề**: 2 bài viết giống chủ đề từ 60% (cùng cách quét trùng trước khi viết).

## Khi nào chấm lại

- Bấm "Lấy bài từ web" (hoặc app tự lấy lại khi tạo bài mới mà dữ liệu cũ quá 24 giờ).
- Quét Search Console (n8n sáng Thứ 2, hoặc nút "Quét ngay" ở Tổng quan).
- Nút "Chấm lại" ở tab Điểm SEO (không gọi mạng).

Chỉ đọc web, không sửa gì trên web. Sau khi cập nhật Z2, bấm "Lấy bài từ web" một lần để app lấy thân bài và mô tả Yoast.

# Kế hoạch nội dung không trùng bài cũ

Tab **Kế hoạch** của mỗi khách:

- **Bảng dịch vụ × khu vực**: bài viết trên web xếp theo dịch vụ (lấy từ Hồ sơ thương hiệu, mỗi dòng một dịch vụ) và khu
  vực (danh sách khu vực, khu vực đứng đầu được ưu tiên). Ô "·" là chưa có bài.
- **Từ khóa đã có bài chưa** (cũng hiện ở cột "Trên web" của tab Từ khóa):
  - *Sửa bài cũ*: Google đang cho một trang của mình hiện với đúng từ khóa đó, tiêu đề bài đã có đủ chữ của từ khóa, hoặc
    tiêu đề giống từ 60%. Viết thêm bài mới sẽ thành hai bài tự tranh nhau, nên app tạo **bài cập nhật** bài cũ.
  - *Đã có trong lịch*: trong app đã có bài chưa đăng giống chủ đề.
  - *Viết mới*: chưa có bài.
- **Tự lập lịch tuần** (n8n sáng Thứ 2 hoặc nút "Lập lịch tuần sau ngay"): từ 2 bài/tuần thì 1 bài là sửa bài cũ (từ 5
  bài/tuần thì 2), cần kết nối web. Bài sửa chọn theo thứ tự: bài đang giữ từ khóa Đã chọn, rồi bài điểm SEO dưới 50 ở
  khu vực ưu tiên. Bài vừa sửa trong 90 ngày không chọn lại. Còn lại viết mới: khu vực ưu tiên trước, trong cùng khu
  vực thì ô còn ít bài trước.
- Bài sửa dựa trên nội dung đã lấy về (không gọi web), yêu cầu cho máy viết liệt kê các mục bị trừ điểm. Vẫn qua duyệt;
  duyệt xong mới thay nội dung bài cũ, giữ đường dẫn.
- "Đưa thành bài vào lịch" ở tab Từ khóa: từ khóa đã có bài trên web thì tạo bài sửa bài cũ thay vì bài mới.

# Chuẩn SEO bài cũ

- Tab **Điểm SEO** (Bài viết / Trang): tick bài rồi bấm **Chuẩn SEO các bài đã tick** (tối đa 10 bài mỗi lần; cần kết
  nối web). Mỗi bài thành một bài cập nhật trong Lịch (mục Chưa xếp ngày; tự lập lịch xếp những bài này trước). Yêu cầu
  cho máy viết liệt kê đúng các mục bị trừ điểm. Bài đang sửa hiện nhãn "Đang sửa", không tạo trùng.
- Trang bài cập nhật: "Bài cũ 35 → Điểm SEO bản mới 82/100" để thấy bản mới tốt hơn trước khi duyệt.
- Duyệt xong: app **lưu bản cũ** (tiêu đề, nội dung, tóm tắt, ảnh đại diện) rồi mới thay. Bài đã thay có nút
  **Hoàn tác: trả lại bài cũ trên web** (chỉ Chủ, một lần).
- Mô tả Google và từ khóa chính được ghi thẳng vào Yoast (thanhduc.vn cần plugin thanhduc-tools từ 1.8.5.3). Web chưa
  cho ghi thì lịch sử bài có dòng "Web chưa cho ghi mô tả Google vào Yoast", mô tả vẫn nằm ở Tóm tắt.
- Migration 0026 (`content_items.update_backup`).

# Tự tạo liên kết nội bộ

Trang **Bài trên web → Liên kết nội bộ**, khối "Đề xuất chèn link":

- Máy tìm trong bài viết cũ một cụm chữ **đang có sẵn** nói đúng chủ đề bài khác (từ khóa chính, từ khóa Google cho bài
  đó hiện, phần đầu tiêu đề) mà bài cũ chưa link tới. Không viết thêm chữ; bỏ qua chữ trong tiêu đề mục và trong link có sẵn.
- Bài mồ côi, bài ít bài trỏ tới (gồm bài mới đăng) được ưu tiên. Mỗi bài đích tối đa 3 đề xuất, mỗi bài nguồn tối đa
  3 link mới. Đề xuất tự tìm lại sau mỗi lần "Lấy bài từ web"; nút "Tìm đề xuất mới" tìm ngay (không gọi mạng).
- Tick dòng đúng ý → **Chèn lên web các dòng đã tick** (chỉ Chủ, tối đa 30 link/lần, cần kết nối web). App lấy bản gốc
  của bài trên web, chèn link, chỉ thay phần nội dung. Bài đã đổi chữ không còn cụm đó thì bỏ qua.
- "Đã chèn gần đây": mỗi bài một dòng, nút **Hoàn tác** gỡ đúng các thẻ link app đã chèn (giữ chữ và mọi chỗ người sửa sau).
- Bỏ qua / hoàn tác rồi thì không đề xuất lại cặp bài đó.
- Link plugin web tự thêm lúc hiển thị (bài → danh mục/sản phẩm cùng mã máy) không nằm trong nội dung bài nên không đụng tới.
- Migration 0027 (`link_batches`, `link_suggestions`).
