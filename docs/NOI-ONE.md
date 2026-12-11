# Nối app Marketing với ONE (khách hỏi)

Anh chốt 11/12/2026: nhân viên Thành Đức **chỉ ghi khách hỏi ở ONE** (Office AI ONE). ONE có SĐT/MST nên tự tìm được đơn đầu
của khách trong app quản lý. App Marketing đọc lại khách hỏi từ ONE qua cổng chỉ đọc `GET /feeds/inquiries` rồi gắn chiến dịch
và đơn. Code: `app/one_sync.py`.

## ONE gửi gì

Chỉ: lúc hỏi, nguồn, mã khách đọc (mã chiến dịch), giai đoạn, id đơn đầu bên app quản lý. **Không** có tên, SĐT, MST, nhu cầu,
số tiền. App Marketing vẫn không lưu thông tin cá nhân của khách. App không ghi gì sang ONE.

| Bên ONE | Vào app Marketing |
|---|---|
| Khách hỏi (id) | tab Khách hỏi, người ghi "ONE", mã L-… tự cấp |
| Nguồn (Gọi điện, Zalo, Facebook, Website, Google Maps, Quảng cáo Google, Người quen giới thiệu, khác) | kênh tương ứng (Đến cửa hàng, Đi gặp tận nơi → Khác) |
| Mã khách đọc (VD TD136X) | khớp chiến dịch thì gắn, bằng chứng "Khách đọc mã" (mức A) |
| Giai đoạn: mới/đã trả lời, đã báo giá, đã chốt, không mua | Mới, Đã báo giá, Đã mua, Không mua |
| Đơn đầu ONE tìm được (nguồn app quản lý) | số đơn ghi vào khách hỏi → đơn quy về chiến dịch của khách hỏi |

- Đơn đầu chưa đồng bộ về app Marketing thì giữ tạm, lượt sau tự gắn.
- Đã nối ONE thì form **Ghi khách hỏi** và nút **Ghi cuộc gọi** ẩn đi (một chỗ ghi, không đếm đôi). Khách ngoài vẫn ghi tay như cũ.
- Đọc mỗi giờ cùng lượt n8n `dong-bo-erp`, hoặc bấm **Đồng bộ app quản lý ngay** ở tab Đơn hàng. Lỗi đọc ONE không làm hỏng
  lượt đọc app quản lý, n8n nhắn Zalo một dòng.

## Cài một lần (anh làm trên Z2)

1. **ONE**: tạo khóa `openssl rand -hex 32`. Trong `~/ONE_AI_COMPANY/.env` thêm `INQUIRY_FEED_ORG_ID=<id tổ chức Thành Đức>`
   và `INQUIRY_FEED_KEY=<khóa>` (anh tự mở file, không gửi khóa qua chat). Cập nhật ONE (`git pull`, `docker compose up -d --build`):
   compose tạo mạng riêng `one_inquiry_feed` chỉ có api của ONE.
2. **App Marketing**: `~/DICH-VU-SEO/deploy/.env` thêm `ONE_FEED_KEY=<cùng khóa>`.
3. **Cập nhật**: `cd ~/DICH-VU-SEO && git fetch && scripts/len-z2.sh <commit> that`. Script thấy mạng `one_inquiry_feed` thì tự nối
   (file `deploy/docker-compose.one.yml`). Mạng này không có database hay dịch vụ nào khác của ONE.
4. **Thử**: tab Đơn hàng › **Đồng bộ app quản lý ngay**. Dòng thông báo có "Khách hỏi từ ONE: mới …".

## Lỗi thường gặp

| Thông báo | Làm gì |
|---|---|
| Khóa đọc ONE sai hoặc đã đổi | Dán lại đúng khóa `INQUIRY_FEED_KEY` của ONE vào `ONE_FEED_KEY`, chạy lại `len-z2.sh` |
| Cổng khách hỏi bên ONE đang tắt | Thiếu `INQUIRY_FEED_ORG_ID` / `INQUIRY_FEED_KEY` trong `.env` của ONE, hoặc ONE chưa cập nhật |
| Không gọi được ONE | ONE đang tắt hoặc app chưa nối mạng `one_inquiry_feed`: chạy lại `len-z2.sh` sau khi ONE đã chạy |
