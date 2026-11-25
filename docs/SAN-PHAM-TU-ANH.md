# Sản phẩm từ ảnh (chụp sản phẩm → trang trên web)

Kế hoạch 25/11/2026, anh Tuấn chọn phương án **A: tự đăng, không giá, không ghi số tháng bảo hành**.

| Đợt | Việc | Ở đâu | Trạng thái |
| --- | --- | --- | --- |
| 1 | Cổng tải nhận đợt "Tạo trang sản phẩm trên web", khớp model ra mã TD, chia nhánh, Zalo hỏi khi không chắc | App này | Xong |
| 2 | Tạo trang sản phẩm mới + tự đăng (Zalo báo trước 4 giờ, Hoãn, Gỡ 7 ngày) | App quản lý, màn Đăng web | Chưa làm |
| 3 | Tự làm Bộ 5 ảnh từ ảnh vừa chụp, đưa lên album | App này | Chưa làm |

## Dùng (Đợt 1)

1. Mở cổng tải cửa hàng (`http://192.168.10.200:8025`) hoặc **Thư viện › Tải ảnh, video** trong app.
2. **Cảnh gì** chọn **Sản phẩm**. Hiện ô **Tạo trang sản phẩm trên web**: tick vào.
3. Ô **Sản phẩm, model máy** lúc này bắt buộc: gõ model (vd. `HP 107a`, `12A/303/FX9 Topzon`) hoặc mã `TD-0248`.
4. Chụp, chọn ảnh, bấm **Tải lên**. Xong đợt, trang báo ngay kết quả khớp mã.

Máy chỉ đi tiếp khi khớp **chắc một mã** trong Sản phẩm (đồng bộ từ app quản lý, chỉ hàng đang bán):

- Gõ mã TD: khớp đúng mã đó.
- Gõ model: so mã model (107a khác 107w, 12A là mã mực ngắn vẫn nhận). Nhiều mã cùng model thì chấm thêm theo chữ
  (hãng, dòng); vẫn ngang điểm thì **không đoán**.

Kết quả mỗi đợt nằm ở **Khách › Bán hàng › Sản phẩm từ ảnh**:

| Trạng thái | Nghĩa |
| --- | --- |
| Chờ tạo trang trên web | Web chưa có mã này. Đợt 2 sẽ tạo trang. |
| Web đã có, chờ làm bộ ảnh | Đã ghép trang, hoặc ô SKU trên web = mã TD. Không tạo trùng, Đợt 3 làm bộ ảnh. |
| Cần anh chọn mã | Không khớp chắc. App nhắn Zalo (hộp thư ra) kèm link; anh chọn mã gợi ý hoặc gõ mã, hay Bỏ qua. |

Đóng trang trước khi tải xong đợt thì sau 30 phút máy tự chốt đợt đó (khi mở trang Sản phẩm từ ảnh). Video không
dùng làm ảnh sản phẩm. Chỉ Chủ hoặc Người duyệt chọn mã được.

Code: `app/product_intake.py`, bảng `product_intakes` (migration 0068), cổng `POST /dot-xong` (8025) và
`POST /thu-vien/tai-nhanh/dot-xong` (app).
