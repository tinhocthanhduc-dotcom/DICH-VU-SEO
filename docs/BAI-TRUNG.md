# Xử lý bài trùng chủ đề / ăn thịt từ khóa

Anh Tuấn chốt 18/11/2026 ("Như đề xuất"). Code: `app/dup_fix.py`, trang `/khach-hang/{id}/bai-trung`, migration 0063.

## Luồng
1. **Tìm cặp** (chỉ bài viết ↔ bài viết, bỏ trang chủ/trang hệ thống): cặp Google cho hiện cùng từ khóa
   (`WebItem.conflicts`) trước, rồi cặp tiêu đề giống từ 60% (`seo_score.dup_pairs`).
2. **Đội AI** (sáng Thứ 2, hạn mức `trung` mặc định 3 cặp/tuần, sửa ở trang Đội AI) hoặc nút "Giao AI xem 5 cặp ngay":
   mỗi cặp một phiếu `BAI_TRUNG`. Máy trên Z2 (`/ai/bai-trung/viec`, loại việc `PHAN_LOAI_TRUNG`) đọc 2 bài, trả:
   ```
   CACH: GOP | TACH | BO_QUA
   LY_DO: ...
   HUONG_MOI: ... (chỉ TACH)
   ```
   Bài mạnh chọn theo số liệu: lượt bấm, lượt hiện 28 ngày, điểm SEO, độ dài.
3. **GOP**: tạo bài cập nhật cho bài mạnh, nguồn gồm cả bài yếu; **TACH**: bài cập nhật cho bài yếu theo hướng mới,
   đổi tiêu đề. Cả hai là phiếu `BAI_SUA` thường → tự đăng sau 24h (Zalo báo + Hoãn) theo chính sách tự đăng.
   **BO_QUA**: cặp không hiện lại ở Điểm SEO.
4. GOP, bài mạnh đã thay xong → phiếu `CHUYEN_301` **chờ Chủ bấm tay** (không nằm trong `AUTO_KINDS`, không bao giờ tự
   chạy). Bấm "Duyệt chuyển hướng 301": web ghi 301 bài yếu → bài mạnh (REST `thanhduc-tools/v1/chuyen-huong`,
   plugin 1.8.6.1), rồi bài yếu về nháp (không xóa). Đưa về nháp lỗi thì gỡ chuyển hướng vừa ghi.
   Link nội bộ trỏ vào bài yếu được web đổi sang bài mạnh lúc hiển thị.
5. **Hoàn tác**: xóa chuyển hướng + đăng lại bài yếu. Bài mạnh giữ bản viết lại (có Hoàn tác riêng ở trang bài).

Người cũng chọn tay được (Gộp / Tách hướng / Bỏ qua) khi cặp đang chờ AI, lỗi hoặc đã bỏ qua.
