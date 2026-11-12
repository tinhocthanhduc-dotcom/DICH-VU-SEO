# Giới thiệu sản phẩm

Tab **Giới thiệu sản phẩm** của từng khách: chọn một sản phẩm đang có trên web, xem nội dung đã có, rồi tạo bài
Facebook / Zalo kèm ảnh mẫu Thông số từ **cùng một bộ dữ liệu** sản phẩm, dẫn link về đúng trang sản phẩm.
Code: `app/product_post.py`, `app/web/product_views.py`. Migration `0028`.

## Luồng

1. **Chọn sản phẩm**: danh sách là các dòng Sản phẩm trong Bài trên web (lấy từ WooCommerce). Không có danh mục
   sản phẩm riêng. Lần lấy bài từ web có lưu thêm SKU và thông số (thuộc tính WooCommerce + dòng "Nhãn: giá trị").
2. **Kiểm tra nội dung đã có** (trên web và bài trong app đang soạn / lên lịch / đã đăng):
   - *Trang của sản phẩm này*: cùng mã web (ID).
   - *Cùng sản phẩm*: cùng SKU, cùng đường dẫn, hoặc cùng model và tên gần như giống hệt.
   - *Đã có bài cùng sản phẩm, cùng mục đích*: bài trong app gắn cùng sản phẩm, cùng kênh, chưa đăng.
     Muốn tạo thêm phải ghi lý do.
   - *Cùng sản phẩm, khác mục đích*: bài hướng dẫn / tư vấn / so sánh nhắc đúng model; được tồn tại riêng.
   - *Model gần giống, là sản phẩm khác*: cùng số khác đuôi (M42625dn và M42625fdn). Không gộp, không tính trùng.
   - *Gần chủ đề*: tiêu đề giống chữ, chỉ để xem.
   Chưa lấy bài từ web lần nào, lần lấy gần nhất bị lỗi, hoặc dữ liệu trống thì app ghi
   **"Chưa đủ dữ liệu để kiểm tra"**, không bao giờ báo "không trùng". Nút "Lấy lại dữ liệu web" dùng đúng cơ chế
   lấy bài hiện có.
3. **Chọn hướng làm**: A. Quảng bá trang hiện có (đã làm). B. Đề xuất cập nhật trang cũ và C. Viết chủ đề khác
   hiện ghi rõ "Chưa làm (đợt sau)".
4. **Tạo ảnh và bài**: bài thường của Lịch nội dung (kênh Facebook hoặc Zalo, không đổi sang Bài web được), ảnh
   mẫu Thông số ghép từ ảnh sản phẩm trên web. Máy viết nhận đúng tên, model, mã, thông số, link trang sản phẩm và
   lệnh không tự thêm giá, bảo hành, tính năng. Máy quên link thì app thêm một dòng "Xem chi tiết" cuối bài.
5. **Xem, sửa, duyệt**: trang bài có mục Sản phẩm (thông số dùng chung, ô "Đã kiểm thông số"), ảnh và bài đặt
   cạnh nhau. Chưa gửi duyệt được khi: chưa có bài, chưa có ảnh, chưa tick đã kiểm thông số, bài thiếu link trang
   sản phẩm, hoặc bài / chữ trên ảnh ghi model gần giống mà khác (vd. ghi M42625fdn cho máy M42625dn).
   Sửa thông số thì ảnh mẫu Thông số tự ghép lại và bài phải duyệt lại; bài đã duyệt thì phải Đưa về nháp mới sửa.
6. **Lịch và đăng**: ngày dự kiến là ngày trong Lịch nội dung. Đăng tay: Tải ảnh, Chép bài, Đánh dấu đã đăng.
   App không tự đăng Facebook / Zalo và không tạo bài web.

Sản phẩm trên web đổi (tên, SKU, link, ảnh, thông số) sau khi tạo bài thì trang bài báo "đã đổi"; bài và ảnh không
tự sửa, không tự đăng lại.

## C. Viết chủ đề khác

- Bắt buộc tiêu đề và mục đích / góc nội dung (chọn sẵn: tư vấn chọn máy, so sánh, hướng dẫn, lỗi thường gặp, mực
  linh kiện, hoặc tự ghi). Ví dụ trang sản phẩm "HP M42625dn" khác bài tư vấn "HP M42625dn phù hợp văn phòng nào?".
- Cùng model mà khác ý thì không chặn. Tiêu đề vẫn gần bài đã có (mức "có thể trùng" của quét trùng) hoặc gần như
  chép tên trang sản phẩm thì app báo bài gần và **bắt ghi lý do viết mới**; lý do lưu vào lịch sử bài.
- Máy viết nhận góc nội dung, dữ liệu sản phẩm, lệnh không chép mô tả sản phẩm và chèn link Markdown về trang sản
  phẩm; quên link thì app thêm "Xem chi tiết sản phẩm: [tên](link)". Thiếu link thì chưa gửi duyệt được.
- Duyệt xong là bài web mới bình thường (Duyệt và đăng / Đăng lên web như mọi bài).
