# Landing page chiến dịch

Trang chiến dịch → mục **Landing page**. Cần web có plugin thanhduc-tools **1.8.6.0** trở lên (mẫu trang chiến dịch).

1. **Soạn**: bấm "Nhờ máy soạn landing" (máy Codex/Claude trên Z2, loại việc `LANDING_CD`) hoặc tự gõ vào ô. Máy soạn thì dòng nào
   có giá tiền, hứa số phút/giờ, "rẻ nhất/tốt nhất/số 1/hàng đầu/duy nhất" bị bỏ và hiện cảnh báo; người gõ thì báo lỗi ngay.
2. **Duyệt** (Chủ): lưu dấu băm nội dung + sản phẩm chiến dịch. Sửa nội dung hoặc đổi sản phẩm sau duyệt thì phải duyệt lại.
3. **Đẩy lên web (nháp)** (Chủ): tạo/sửa Trang WordPress `status=draft`, meta `_tdt_lp` (mã chiến dịch, mã giới thiệu, sản phẩm theo mã
   hàng = SKU web, ngày kết thúc = ngày kết thúc chiến dịch, noindex mặc định). Trang đã đăng thì app không ghi đè.
4. Vào wp-admin xem trước, bấm **Đăng**.
5. **Kiểm tra đã đăng**: app lấy link thật, tạo sẵn link theo dõi Facebook / Zalo / Google Maps (utm_content=landing), một lần.

Dữ liệu nằm ở `campaigns.landing` (migration 0049). Test: `tests/test_landing_chien_dich.py`.

## Mẫu chiến dịch
Trang Chiến dịch → **Tạo nhanh từ mẫu**: Nạp mực định kỳ cho văn phòng, Sửa máy in tận nơi theo quận, Đẩy một mã hộp mực
(cần chọn sản phẩm), Ưu đãi theo mùa. Mỗi mẫu tạo chiến dịch 4 tuần (mặc định từ Thứ 2 tới) với kênh, kế hoạch **nháp** và landing
**nháp**; `{sp}` = tên sản phẩm đầu tiên, `{kv}` = khu vực. Chủ sửa rồi duyệt như thường. Mẫu ở `app/campaign_templates.py`;
test kiểm mọi chữ trong mẫu theo luật cứng.
