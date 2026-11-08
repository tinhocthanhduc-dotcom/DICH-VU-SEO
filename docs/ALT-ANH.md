# Alt ảnh chuẩn SEO

Anh Tuấn chốt (08/11/2026): **không cần trang, không cần duyệt, Z2 tự làm.**

## 1. Ảnh app đưa lên web

| Chỗ | Tên file | Alt | Tiêu đề ảnh |
| --- | --- | --- | --- |
| Ảnh đại diện bài (ảnh đăng kèm) | theo tên bài: `nap-muc-may-in-tai-binh-tan-a12.jpg` | tên bài, thêm từ khóa chính nếu tên bài chưa có | = alt |
| Ảnh đại diện bài (ảnh Thư viện) | theo alt | mô tả ảnh trong Thư viện + từ khóa chính | = alt |
| Ảnh chèn giữa bài | theo alt người ghi: `tho-thay-truc-tu-may-in-brother-7.jpg` | alt người ghi lúc chèn | = alt |
| Thay ảnh lên web (Xưởng ảnh) | theo mô tả ảnh | mô tả ảnh / tên bài, sản phẩm | = alt |

Trước đây tên file là `KH001-thuvien12.jpg`, alt ảnh đại diện là chữ in trên ảnh (câu quảng cáo).

## 2. Ảnh cũ trên web khách: máy tự sửa

Chạy cùng máy viết bài trên Z2 (`scripts/may_ai.py`, cron sẵn có, không cài thêm gì). Mỗi vòng máy hỏi
`GET /ai/alt/viec?may=claude|codex`:

1. **Quét** (mỗi khách một lần mỗi ngày): khách *Đang phục vụ*, có *Kết nối web*, dùng đúng máy này. App đọc thư viện
   ảnh WordPress (`wp/v2/media`, tối đa 5.000 ảnh) và dữ liệu "Lấy bài từ web" để biết ảnh nằm ở bài / sản phẩm nào.
2. **Đánh giá alt**: Thiếu alt; Alt là tên file (`IMG_1234`, `z123`, `anh-1`, có `.jpg`, có dấu `_`, trùng tên file);
   Quá ngắn (dưới 8 ký tự hoặc 1 chữ); Quá dài (trên 180 ký tự). Alt đạt thì để nguyên.
3. **AI nhìn ảnh viết alt**: mỗi lượt 2 ảnh, ảnh đang dùng trong bài / sản phẩm làm trước. App gửi ảnh thu nhỏ 768px,
   tên bài / sản phẩm dùng ảnh, từ khóa *Đã chọn* của khách, điều khách cấm. Yêu cầu: tiếng Việt có dấu, 5–15 chữ,
   ≤125 ký tự, tả đúng ảnh, lồng tự nhiên 1 từ khóa nếu hợp, không ghi giá, không hứa thời gian.
4. **Ghi lên web ngay**: alt của ảnh trong thư viện WordPress; tiêu đề ảnh nếu đang là tên file; alt của thẻ `<img>`
   đang trống / xấu trong nội dung bài, trang, mô tả sản phẩm dùng ảnh đó. Ngay trước khi ghi, app đọc lại: ai vừa
   sửa tay alt đạt trên wp-admin thì không ghi đè.
5. AI trả alt hỏng hoặc không tải được ảnh (ảnh không phải https…): thử lại tối đa 3 lần rồi thôi ảnh đó.

Mật khẩu ứng dụng WordPress cần quyền sửa ảnh và bài (Biên tập viên trở lên); sửa mô tả sản phẩm cần quyền
WooCommerce. Không có quyền sửa bài thì vẫn ghi được alt trong thư viện ảnh.

## 3. Hoàn tác

Mỗi ảnh máy sửa có lưu alt cũ, tiêu đề cũ, các bài đã đổi (bảng `image_alts`, cột `applied`; nhật ký `audit_log`
hành động `alt.apply`). Trả lại alt cũ:

```sh
docker compose exec web python -m scripts.hoan_tac_alt <mã> [<mã> ...]
```

Ảnh đã hoàn tác thì máy không tự sửa lại nữa. Xem các ảnh máy đã sửa:

```sql
select id, file_name, applied->>'old_alt' as cu, alt as moi, applied->>'at' as luc
from image_alts where status = 'DA_SUA' order by applied->>'at' desc;
```

Code: `app/alt_seo.py`, `app/alt_api.py`, migration `0018`.
