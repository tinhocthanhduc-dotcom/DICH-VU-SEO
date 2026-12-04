# Nhập bài từ chat ChatGPT

Dùng khi đã hỏi đáp, sửa đi sửa lại với ChatGPT và ra được kết quả (vd cách xử lý một lỗi máy in), muốn biến thành bài web.

## Cách dùng
1. Trong ChatGPT bấm **Chia sẻ → Sao chép liên kết** (link dạng `https://chatgpt.com/share/...`).
2. App Dịch vụ SEO → khách → **Lịch nội dung** → ô **Nhập bài từ chat ChatGPT** → dán link → **Viết thành bài**.
3. Có hình trong chat: tải hình từ ChatGPT về máy/điện thoại rồi chọn ở ô **Hình trong chat** (tối đa 10). Hình được lưu vào Thư viện và đặt đúng chỗ trong bài.
4. Nếu app báo không đọc được link (ChatGPT chặn máy chủ, link đã xóa): mở **Dán toàn văn cuộc chat**, chọn hết cuộc chat trong ChatGPT (Ctrl+A), chép, dán vào rồi bấm lại.

## Máy làm gì
- Z2 đọc trang chia sẻ (hiểu cả kiểu cũ `__NEXT_DATA__` và kiểu mới turbo-stream), chỉ lấy câu người hỏi và câu trả lời. Cuộc chat quá 60.000 ký tự thì giữ đoạn đầu và phần cuối.
- Máy viết (Codex/Claude trên Z2) **giữ toàn bộ nội dung các câu trả lời đã chốt** (mọi bước, lưu ý, bảng, hình, sơ đồ), chỉ bỏ phần hỏi lại, câu chào, cách đã thử sai và bản cũ đã bị sửa; kiểm tra lại thông tin kỹ thuật (sai thì sửa, không chắc thì bỏ); chuẩn SEO (tiêu đề, đoạn đầu, ##/###); không ghi giá, thời gian chỉ ghi "có mặt trong ngày"; không nhắc ChatGPT.
- Bảng: giữ dạng bảng Markdown, app đổi thành bảng WordPress (`wp-block-table`) khi đăng.
- Hình: hình tải kèm → `![mô tả](thu-vien:MÃ)` đúng chỗ. Hình trong chat không tải kèm (Z2 không lấy được ảnh gốc vì cần đăng nhập ChatGPT) → chỗ `[ẢNH: ...]` đúng vị trí, app lấy ảnh Thư viện khớp hoặc nhờ Codex vẽ lại.
- Sơ đồ kỹ thuật (ký tự, mermaid, mô tả luồng) → `[ẢNH: Sơ đồ ...]`, app tự vẽ sơ đồ (SVG → PNG). Bài từ chat được tự vẽ tối đa 6 hình (bài thường 2).
- Viết xong: tự gắn từ khóa nếu tiêu đề chứa từ khóa có sẵn, quét trùng bài cũ theo tiêu đề máy đặt, chèn ảnh Thư viện / nhờ vẽ ảnh, soát chéo.
- Khách bật Đội AI: bài thành phiếu **Viết bài mới**, tự đăng theo cấu hình như bài mới khác (Zalo báo trước, nút Hoãn, trần 1 bài mới/ngày). Có giá, bảo hành, thông số chưa khớp, có thể trùng bài, chưa đạt soát chéo → chờ duyệt tay.

## Kỹ thuật
- `app/chat_import.py`; cột `content_items.chat_url`, `chat_source` (migration 0071).
- Quay lại: `alembic downgrade 0070` (xóa 2 cột), bài đã nhập vẫn còn như bài thường.
