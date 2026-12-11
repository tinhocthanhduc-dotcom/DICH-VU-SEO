# Kênh Email qua Brevo

Kênh T2 lộ trình 2027, anh Tuấn cho làm sớm 11/12/2026. Code: `app/email_brevo.py`, `app/web/email_views.py`.
Trang: thẻ **Bán hàng › Email** của khách.

## Luật phải theo (NĐ 91/2020, app tự làm)

- Chỉ gửi cho người **Đồng ý nhận tin**. Email lấy từ app quản lý là email liên hệ / hóa đơn, vào danh bạ ở trạng thái
  **Chưa hỏi**. Nhân viên hỏi khách (gọi, Zalo, tại cửa hàng) rồi bấm Đồng ý và chọn cách hỏi; app ghi người bấm + giờ.
- Tiêu đề tự thêm **[QC]** ở đầu. Cuối thư tự có tên, địa chỉ, điện thoại, email, web của khách (lấy ở Thông tin khách)
  rồi tới link **Từ chối nhận thư** (link `{{ unsubscribe }}` của Brevo).
- Khách bấm từ chối: Brevo chặn ngay địa chỉ đó, báo về app (webhook), app ghi "Đã bấm từ chối" và gửi **một thư xác nhận**
  (giờ nhận yêu cầu, giờ ngừng gửi, không quảng cáo). Không ghi đồng ý lại được. Webhook trượt thì lượt mỗi giờ đối chiếu lại.
- Mỗi người tối đa 1 thư / 24 giờ (luật cho 3). Gửi 8:00–20:00; ngoài giờ thì hẹn 8:00 sáng.
- Tin gửi khách luôn duyệt tay: Nhân viên soạn → **Gửi duyệt** (Zalo báo Chủ) → chỉ **Chủ** bấm **Duyệt và gửi**.
- Bản thử (staging) không bao giờ gửi thư.

## Cài một lần

1. Brevo: tạo tài khoản gói Free (300 thư/ngày), xác thực tên miền (brevo-code TXT, DKIM, DMARC; DNS Cloudflare để
   **DNS only**), thêm người gửi, tạo khóa API `xkeysib-…`.
2. App: **Email › Kết nối Brevo**, dán khóa, email người gửi, bấm Lưu và kiểm tra. App tự kiểm tên miền / người gửi, tự tạo
   thư mục "DVSEO" và webhook báo từ chối. Brevo hỏi cho phép IP lạ (IP của Z2) thì bấm cho phép.
3. Lấy email khách từ app quản lý: app quản lý › Quản trị › Trợ lý AI › tạo khóa **Growth OS · Danh sách email khách
   (Email Brevo)**, dán vào `deploy/.env` trên Z2: `ERP_EMAIL_API_KEY=tdai_…`, rồi chạy lại app. Lượt mỗi giờ tự lấy
   (khách đổi / xóa email, ngừng dùng thì cập nhật). Đổi email thì địa chỉ mới phải hỏi lại.

## Mỗi giờ (đi nhờ n8n /n8n/dong-bo-erp)

Lấy email khách từ app quản lý, đối chiếu danh sách chặn của Brevo, gửi thư xác nhận từ chối còn sót, cập nhật số
đã tới / mở / bấm / từ chối của thư gửi trong 30 ngày. Khóa Brevo sai hoặc IP bị chặn thì Zalo báo (chủ đề EMAIL).

## Quay lại

`alembic downgrade 0075` xóa 3 bảng email (mất danh bạ + trạng thái đồng ý). Thư đã gửi vẫn ở Brevo › Campaigns.
