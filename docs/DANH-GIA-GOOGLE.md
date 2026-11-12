# Đánh giá Google

Tab **Đánh giá Google** trong trang khách (`/khach-hang/{id}/danh-gia`):

1. **Link xin đánh giá**: lấy ở hồ sơ doanh nghiệp Google → Xin đánh giá (Tăng số lượng bài đánh giá) → chép link dạng `https://g.page/r/.../review`. App chỉ nhận link Google.
2. **Mã QR + thẻ in**: nút "In thẻ cảm ơn" mở trang 4 thẻ/A4 (màu đầu tiên trong hồ sơ thương hiệu, hotline lấy từ số điện thoại của khách). "Tải ảnh QR" cho file PNG nét để chèn vào ấn phẩm khác.
3. **Tin Zalo mẫu**: 3 tình huống (sau sửa máy, sau giao hàng/nạp mực, khách quen), bấm chép rồi gửi tay. Tin mời mọi khách, không lọc khách hài lòng, không hứa quà (đúng chính sách Google).
4. **Theo dõi số đánh giá**: ghi tay số sao + tổng số đánh giá theo ngày (ghi lại cùng ngày là sửa). Báo cáo tháng lấy dòng cuối tháng so với dòng cuối tháng trước, hiện khối "Đánh giá trên Google" và câu tóm tắt.

Không dùng API Google Business Profile (cần xin duyệt), nên không tự đọc số đánh giá. Migration `0023` (clients.review_link, bảng review_snapshots). Thư viện mới: `segno` (tạo QR, thuần Python).
