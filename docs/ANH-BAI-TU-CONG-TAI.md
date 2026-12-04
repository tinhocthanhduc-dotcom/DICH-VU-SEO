# Cập nhật ảnh mô tả cho bài viết (từ cổng tải)

Anh tải ảnh thật ở cổng tải 8025 (hoặc trang Tải nhanh trong app), tick **Cập nhật ảnh mô tả cho bài viết**.
Tải xong đợt, máy làm tiếp (code: `app/post_photos.py`):

1. **Khớp bài**: so đợt ảnh với *Bài trên web* (chỉ bài viết, không trang chủ/trang hệ thống/bài đã ẩn):
   - Có gõ model (vd. HP 107a): bài phải nhắc đúng model đó, nhắc ở tiêu đề thì điểm cao hơn.
   - Thẻ Dịch vụ, Khu vực đã chọn: có trong tiêu đề bài thì cộng điểm, chỉ có trong thân bài thì cộng ít.
   - Chữ trong Mô tả chung trùng tiêu đề bài: cộng thêm.
   - Lấy tối đa 3 bài khớp rõ. Không có bài nào khớp: trang tải báo lại, **không tạo bài mới** (ảnh vẫn ở Thư viện).
2. **Bài cập nhật**: mỗi bài khớp thành một bài cập nhật (như Sửa bài điểm thấp), lời dặn máy viết: giữ nguyên nội dung,
   chèn từng ảnh thật đúng đoạn nó minh họa, alt có từ khóa. Bài đang có bản sửa chưa đăng thì thêm ảnh vào bản đó.
3. **Sau khi máy viết**: ảnh nào máy quên, app tự đặt vào chỗ hợp nhất; ảnh bị AI gắn thẻ "Không đăng" thì bỏ khỏi bài.
4. **Đăng**: phiếu *Bài sửa* của Đội AI, soát chéo, Zalo báo trước + nút Hoãn, tự đăng theo mức tự đăng bài sửa.
   Hoàn tác được như mọi bài cập nhật.

Lưu ý: giống mọi bài cập nhật, bản mới thay toàn bộ nội dung bài cũ (ảnh cũ trong thân bài không giữ lại).
