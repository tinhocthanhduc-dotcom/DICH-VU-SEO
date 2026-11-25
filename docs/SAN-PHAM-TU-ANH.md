# Sản phẩm từ ảnh (chụp sản phẩm → trang trên web)

Kế hoạch 25/11/2026, anh Tuấn chọn phương án **A: tự đăng, không giá, không ghi số tháng bảo hành**.

| Đợt | Việc | Ở đâu | Trạng thái |
| --- | --- | --- | --- |
| 1 | Cổng tải nhận đợt "Tạo trang sản phẩm trên web", khớp model ra mã TD, chia nhánh, Zalo hỏi khi không chắc | App này | Xong |
| 2 | Tạo trang sản phẩm mới + tự đăng (Zalo báo trước 4 giờ, Hoãn, Gỡ 7 ngày) | App quản lý (màn Đăng web) + app này gửi/theo dõi | Xong |
| 3 | Tự làm Bộ 5 ảnh từ ảnh vừa chụp, đưa lên album | App này | Chưa làm |

## Dùng (Đợt 1)

1. Mở cổng tải cửa hàng (`http://192.168.10.200:8025`) hoặc **Thư viện › Tải ảnh, video** trong app.
2. **Cảnh gì** chọn **Sản phẩm**. Hiện ô **Tạo trang sản phẩm trên web**: tick vào.
3. Ô **Sản phẩm, model máy** lúc này bắt buộc: gõ model (vd. `HP 107a`, `12A/303/FX9 Topzon`) hoặc mã `TD-0248`.
4. Chụp, chọn ảnh, bấm **Tải lên**. Xong đợt, trang báo ngay kết quả khớp mã.

Máy chỉ đi tiếp khi khớp **chắc một mã** trong Sản phẩm (đồng bộ từ app quản lý, chỉ hàng đang bán):

- Gõ mã TD: khớp đúng mã đó. Mã vừa tạo bên app quản lý mà chưa tới lượt đồng bộ thì máy hỏi ngay app quản lý rồi khớp
  lại (không phải chờ). Phiếu đang "Cần anh chọn mã" cũng tự khớp lại sau mỗi lượt đồng bộ (mỗi giờ, hoặc nút Đồng bộ ở
  Đơn hàng) nếu giờ khớp chắc được một mã.
- Gõ model: so mã model (107a khác 107w, 12A là mã mực ngắn vẫn nhận). Nhiều mã cùng model thì chấm thêm theo chữ
  (hãng, dòng); vẫn ngang điểm thì **không đoán**.

Kết quả mỗi đợt nằm ở **Khách › Bán hàng › Sản phẩm từ ảnh**:

| Trạng thái | Nghĩa |
| --- | --- |
| Chờ tạo trang trên web | Web chưa có mã này, chờ gửi sang Đăng web (chưa có khóa, hoặc app quản lý chưa nhận). |
| Web đã có, chờ làm bộ ảnh | Đã ghép trang, hoặc ô SKU trên web = mã TD. Không tạo trùng, Đợt 3 làm bộ ảnh. |
| Cần anh chọn mã | Không khớp chắc. App nhắn Zalo (hộp thư ra) kèm link; anh chọn mã gợi ý hoặc gõ mã, hay Bỏ qua. |

Đóng trang trước khi tải xong đợt thì sau 30 phút máy tự chốt đợt đó (khi mở trang Sản phẩm từ ảnh). Video không
dùng làm ảnh sản phẩm. Chỉ Chủ hoặc Người duyệt chọn mã được.

Code: `app/product_intake.py`, bảng `product_intakes` (migration 0068), cổng `POST /dot-xong` (8025) và
`POST /thu-vien/tai-nhanh/dot-xong` (app).

## Tự đăng (Đợt 2)

Phiếu **Chờ tạo trang trên web** được gửi ngay (và mỗi giờ cùng lượt n8n `/n8n/dong-bo-erp`) sang màn Đăng web của app
quản lý: tối đa 6 ảnh (thu nhỏ còn cạnh dài 2400px) + mã TD. Bên đó kiểm trùng, tách nền, Codex viết, **không giá, không
số tháng bảo hành**, thông số chỉ lấy theo trang hãng.

| Trạng thái | Nghĩa |
| --- | --- |
| Đã gửi, app quản lý đang soạn | Đang soạn. Soạn xong lượt sau app nhắn Zalo cho anh. |
| Đã nhắn Zalo, chờ tự đăng | App đã nhắn Zalo (link Xem/Hoãn), rồi mới báo app quản lý; 4 giờ sau máy tự đăng công khai. |
| Cần anh xem ở Đăng web | Không tự đăng: AI còn điểm chưa chắc, có thể trùng, lỗi, anh đã hoãn hoặc tự đăng đang dừng. Hộp thư ra nhắn anh một lần. |
| Đã lên web / Đã gỡ về nháp | Có link trang. Gỡ về nháp làm ở Đăng web trong 7 ngày. |

Không nhắn được Zalo thì **không** hẹn tự đăng (phiếu đứng ở "Đã gửi", lượt sau thử lại). App quản lý giới hạn 3 sản
phẩm tự đăng mỗi ngày, lỗi 2 lần liên tiếp thì tự dừng.

Cài một lần: app quản lý › Quản trị › Trợ lý AI › dòng **Growth OS · Gửi ảnh sản phẩm lên Đăng web** › Tạo khóa, dán vào
`deploy/.env` dòng `ERP_PUBLISH_API_KEY=tdai_…`, rồi `git fetch && scripts/len-z2.sh <commit> that`. Chỉ mã đồng bộ từ
app quản lý (không phải mã nhập tay) mới được gửi.

Code: `app/intake_publish.py` (migration 0069), bên app quản lý `app/marketing_publish.py`.
