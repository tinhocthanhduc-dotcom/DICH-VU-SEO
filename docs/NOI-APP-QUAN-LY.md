# Nối app Marketing với app quản lý (đọc ERP)

App Marketing **chỉ đọc** app quản lý qua cổng `/marketing/v1`: sản phẩm, giá, tồn, nhóm biên, đơn và báo giá.
Không ghi gì sang app quản lý, không thấy giá vốn, tên hay SĐT khách. Code: `app/erp_sync.py`.

## Cài một lần (anh làm trên Z2)

1. **Tạo khóa**: app quản lý › Quản trị › Trợ lý AI › dòng **Growth OS · Marketing (chỉ đọc)** › Tạo khóa.
   Khóa `tdai_…` chỉ hiện một lần. **Không gửi khóa qua chat.**
2. **Dán khóa**: trên Z2, mở `~/DICH-VU-SEO/deploy/.env` (anh tự mở, Claude không đọc file này), thêm dòng
   `ERP_API_KEY=tdai_…` rồi lưu.
3. **Cập nhật**: `cd ~/DICH-VU-SEO && git fetch && scripts/len-z2.sh <commit> that`.
   Script thấy mạng `thanhduc_one_feed` của app quản lý thì tự nối (file `deploy/docker-compose.erp.yml`), lên xong tự kiểm kết nối; hỏng thì in
   "LỖI KẾT NỐI" và nhắn Zalo.
4. **Thử**: app Marketing › khách Thành Đức › tab **Đơn hàng** › bấm **Đồng bộ app quản lý ngay**. Dòng thông báo ghi số sản phẩm,
   tồn, nhóm biên, đơn/báo giá đã đọc.
5. **Chạy mỗi giờ**: n8n › Import `deploy/n8n/dong-bo-erp.json`, điền ô Cấu hình như các workflow cũ (khóa n8n, Zalo), bật Active.
   Chỉ nhắn Zalo khi đọc lỗi.

## Đọc gì, ghi vào đâu

| Từ app quản lý | Vào app Marketing |
|---|---|
| Sản phẩm (tên, nhóm, đơn vị, giá đã gồm VAT, còn bán) | tab Sản phẩm, nguồn "App quản lý". Mã đã nhập tay trùng mã thì chuyển sang nguồn app quản lý, giữ hồ sơ/tin sàn/chiến dịch |
| Tồn khả dụng (kho bán hàng) | cột tồn của sản phẩm |
| Nhóm biên CAO/VỪA/THẤP/ÂM | chỉ hỏi mã đang dùng cho marketing (có hồ sơ hoặc trong chiến dịch) |
| Đơn bán, báo giá + nguồn khách, mã chiến dịch, mã khách hỏi, mã đơn web | tab Đơn hàng (nguồn ERP), tự quy về chiến dịch A/B/C/D |

- Đơn chưa chốt: ghi "Chưa chốt", không tính. Đơn hủy: không tính. Hàng trả (đã nhận) trừ vào doanh thu.
- Doanh thu đơn = tiền đã giao (sau giảm giá, trước VAT); chốt mà chưa giao thì tạm tính tiền hàng của đơn.
- Đơn lập từ báo giá kế thừa chiến dịch của báo giá; báo giá đã thành đơn không đếm lại.
- Giá hoặc tên sản phẩm đổi thì tin sàn / bài đã duyệt có nhắc giá phải duyệt lại (đúng quy tắc bộ xuất bản).
- Bản thử (cổng 8021) không bao giờ đọc app quản lý.

## Lỗi thường gặp

| Thông báo | Làm gì |
|---|---|
| Khóa đọc app quản lý sai hoặc đã thu hồi | Tạo lại khóa, dán lại vào `deploy/.env`, chạy lại `len-z2.sh` |
| App quản lý từ chối: gọi từ ngoài Z2 | Chạy lại `len-z2.sh` để nối mạng `thanhduc_one_feed` (app quản lý phải đang chạy trước) |
| Giám đốc đang tạm dừng khóa | Bật lại khóa ở app quản lý › Trợ lý AI |
| Không gọi được app quản lý | App quản lý đang tắt, hoặc web rơi khỏi mạng vì ai đó gõ tay `docker compose ... up` thiếu file nối. Kiểm: `scripts/dc.sh exec web python -m scripts.kiem_noi`. Sửa: chạy lại `len-z2.sh`. Đừng dùng `docker network connect` |

## Lãi đóng góp theo chiến dịch (tùy chọn)

App quản lý tính lãi từng đơn (doanh thu thuần − giá vốn lúc xuất kho − phí nội bộ) ở `POST /marketing/v1/contribution`.
App Marketing cộng theo chiến dịch (đơn mức A/B đã chốt, cửa sổ 7 và 30 ngày, nhân phần đơn tính cho chiến dịch), rồi trừ
chi phí chiến dịch anh nhập và chi phí AI đã ghi. Code: `app/profit.py`.

1. **Tạo khóa thứ hai**: app quản lý › Quản trị › Trợ lý AI › dòng **Growth OS · Lãi đóng góp (có giá vốn)** › Tạo khóa.
2. **Dán khóa**: `deploy/.env` thêm dòng `ERP_COST_API_KEY=tdai_…` (khác khóa `ERP_API_KEY`). Không gửi khóa qua chat.
3. **Cập nhật**: `git fetch && scripts/len-z2.sh <commit> that`.
4. **Thử**: mở một chiến dịch đang chạy › ô **Lãi đóng góp** › nhập khoản chi (quảng cáo, in ấn...) › bấm **Tính lãi ngay**.

- Chỉ tài khoản Chủ thấy ô lãi, bảng **Chiến dịch theo lãi đóng góp** ở trang Báo cáo. Link báo cáo gửi khách không có số lãi.
- Chỉ lưu một dòng tổng mỗi chiến dịch, mỗi cửa sổ (bảng `profit_snapshots`). Không lưu giá vốn từng đơn hay từng mã.
- Tự tính lại cùng lượt n8n đồng bộ mỗi giờ, nhưng mỗi chiến dịch tối đa 6 giờ một lần; chỉ chiến dịch đang chạy hoặc vừa
  hết (trong 44 ngày). Lỗi tính lãi không làm hỏng lượt đồng bộ, n8n nhắn Zalo một dòng.
- Luôn ghi **ước tính** khi còn thiếu phần nào: phí sàn, phí cổng thanh toán (app quản lý chưa ghi), đơn nhập tay, giá vốn
  vài dòng hàng, hoặc chưa nhập chi phí chiến dịch.
- Trợ lý phân tích đọc bằng `profit.summary(session, campaign)` và `profit.ranking(session, client_id)`.
