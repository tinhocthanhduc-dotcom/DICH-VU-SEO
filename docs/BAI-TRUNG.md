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
4. GOP, bài mạnh đã thay xong → phiếu `CHUYEN_301`. **Từ 10/12/2026 (anh Tuấn cho tự duyệt)** phiếu này nằm trong
   `AUTO_KINDS` (giờ chờ như bài sửa, Zalo báo trước, có Hoãn, trần 2 cặp/ngày). Rào an toàn `dup_fix.redirect_block`
   (chặn thì chờ Chủ bấm tay): chỉ bài viết ↔ bài viết; không trang chủ; bài giữ lại và bài yếu phải còn đăng; đường
   dẫn bài yếu không trùng trang sản phẩm; bài yếu không có nhiều lượt bấm Google hơn bài giữ lại.
   Chủ vẫn bấm "Duyệt chuyển hướng 301" được bất cứ lúc nào: web ghi 301 bài yếu → bài mạnh (REST
   `thanhduc-tools/v1/chuyen-huong`, plugin 1.8.6.1), rồi bài yếu về nháp (không xóa). Đưa về nháp lỗi thì gỡ chuyển
   hướng vừa ghi. Link nội bộ trỏ vào bài yếu được web đổi sang bài mạnh lúc hiển thị.
   **Cặp bài viết ↔ trang dịch vụ / danh mục sản phẩm** (vd "Máy in cũ"): cũng được lấy, nhưng chỉ Tách hướng bài viết
   hoặc Bỏ qua (`dup_fix.mixed`), không Gộp, không 301. Trang chủ, trang hệ thống, trang kéo thả không bao giờ lấy.
   Thứ tự: cặp Google cho hiện cùng từ khóa trước, cặp nhiều lượt hiện nhất trước. Hạn mức `trung` mặc định 6/tuần.
5. **Hoàn tác**: xóa chuyển hướng + đăng lại bài yếu. Bài mạnh giữ bản viết lại (có Hoàn tác riêng ở trang bài).

Người cũng chọn tay được (Gộp / Tách hướng / Bỏ qua) khi cặp đang chờ AI, lỗi hoặc đã bỏ qua.
