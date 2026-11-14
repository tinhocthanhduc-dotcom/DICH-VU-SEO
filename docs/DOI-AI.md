# Đội AI (đợt 1)

Trưởng nhóm AI đọc số liệu có sẵn trong app rồi giao việc cho từng vai. Nó **không viết, không vẽ, không duyệt, không đăng**:
mọi việc vẫn do máy Codex/Claude trên Z2 làm như cũ và dừng ở bản nháp chờ anh duyệt.

## Vai và luật giao việc

| Vai | Luật | Dùng lại |
|---|---|---|
| Nghiên cứu | Quét Search Console 28 ngày (nếu lần trước cũ hơn 20 giờ), báo số gợi ý tối ưu | `opportunities.py` |
| SEO | Gợi ý Search Console có bài trên web chiếm suất **sửa bài cũ** của tuần; phần còn lại do bộ lập lịch lấp theo "Bài web mỗi tuần" | `planner.py`, `content_plan.py` |
| Thiết kế | Bài trên web thiếu ảnh đại diện → AI vẽ (mẫu Mẹo); sản phẩm chưa có bộ ảnh, nhiều lượt hiện Google trước → Bộ ảnh sản phẩm | `studio.create_batch_from_web`, `product_sets.create_set` |
| Mạng xã hội | Đợt 3 | |
| Video | Khi có clip thật | |

Mỗi phiếu ghi **vì sao chọn** (số liệu) và **kết quả kỳ vọng**. Trạng thái tự theo bài / phiếu ảnh thật:
Đang làm → Chờ anh duyệt → Xong (bài đã duyệt, ảnh đã vào Thư viện). Máy lỗi thì "Lỗi, cần xem".

## Cách dùng

1. Menu **Đội AI** (hoặc tab Đội AI trong trang khách) → **Bật Đội AI**.
2. Đặt hạn mức tuần: Bài web (gồm bài sửa; từ 2 bài thì 1 bài là sửa), Ảnh đại diện, Bộ ảnh sản phẩm.
   Đề xuất cho Thành Đức: 4 bài web (3 mới + 1 sửa), 3 ảnh đại diện, 2 bộ ảnh.
3. Sáng Thứ 2, 6:00 workflow n8n **lập lịch tuần** (`deploy/n8n/lap-lich-tuan.json`, không cần sửa) gọi Trưởng nhóm cho
   tuần sau; tin Zalo có thêm dòng "Đội AI KH001: giao N việc". Muốn chạy ngay thì bấm **Giao việc ngay**. Bấm lại
   không tạo việc trùng.
4. Tin Zalo 8:00/16:00 có dòng "Đội AI: N việc chờ duyệt, M việc lỗi, K việc trễ hạn".
5. **Tạm dừng Đội AI**: Trưởng nhóm thôi giao việc mới; việc đang làm vẫn chạy tiếp. **Bỏ phiếu** để bỏ một việc.

Chi phí thêm: 0đ (dùng gói ChatGPT/Claude đang chạy trên Z2). Cập nhật Z2: `git pull` rồi build lại như thường
(có migration 0031).
