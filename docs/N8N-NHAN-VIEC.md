# n8n trên Z2: nhắn Zalo việc chờ duyệt, tự lập lịch tuần

n8n trên Z2 hỏi app Dịch vụ SEO lúc 8:00 và 16:00, có việc chờ thì nhắn Zalo cho anh một tin gom hết: bài chờ duyệt
(bài chờ hơn 1 ngày có ghi chú), khách yêu cầu sửa, bài đã duyệt chưa lên web, bài nghi trùng, máy viết/vẽ lỗi,
máy trên Z2 im lặng, báo cáo tháng chưa gửi. Không có việc thì không nhắn. Mỗi dòng có link mở thẳng bài trong app.

n8n **chỉ đọc**: không duyệt, không đăng. Anh bấm link trong tin, đọc bài rồi tự bấm Duyệt và đăng trong app.

## Cài một lần

1. Tạo khóa cho n8n trên Z2:
   ```bash
   openssl rand -hex 32
   ```
   Thêm dòng sau vào `~/DICH-VU-SEO/deploy/.env` (dán khóa vừa tạo):
   ```
   N8N_KEY=<khóa vừa tạo>
   ```
2. Cập nhật app:
   ```bash
   cd ~/DICH-VU-SEO && git pull
   docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
   ```
3. Kiểm tra cổng (thay `<khóa>`):
   ```bash
   curl -s -H "Authorization: Bearer <khóa>" https://marketing.quanlythanhduc.com/n8n/viec-cho
   ```
   Phải thấy `{"so_viec": ..., "co_tin": ..., "tin": "..."}`. Báo 401 là sai khóa, 404 là app chưa đọc được `N8N_KEY`.
4. Mở n8n (`http://192.168.10.200:5678`) → **Workflows → Add workflow → ⋯ → Import from File** → chọn
   `deploy/n8n/nhan-viec-cho-duyet.json` (chép từ Z2 về máy, hoặc mở file trên GitHub, chép nội dung, dán vào n8n).
5. Mở nút **Cấu hình**, điền 4 ô:
   - `app_url`: để nguyên `https://marketing.quanlythanhduc.com`
   - `khoa_n8n`: khóa ở bước 1
   - `zalo_token`: token bot Zalo (dùng chung bot đang nhắn canh máy, là `CANH_MAY_ZALO_BOT_TOKEN` hoặc
     `TD_ZALO_BOT_TOKEN` trong `~/THANHDUC-APP/deploy/.env`)
   - `zalo_chat_id`: mã chat của anh (`CANH_MAY_ZALO_CHAT_ID` trong cùng file, lấy một mã)
6. Bấm **Test workflow** để thử ngay: có việc chờ là Zalo nhận tin. Ổn thì bật **Active** (góc trên phải).

Không gửi khóa, token vào chat. Không xuất workflow đã điền ra ngoài vì trong đó có token.

## Đổi giờ, tắt

- Đổi giờ: mở nút **8:00 và 16:00**, sửa biểu thức `0 8,16 * * *` (phút giờ * * *), giờ Việt Nam.
- Tắt tạm: tắt **Active** của workflow. App vẫn chạy bình thường, chỉ mất tin nhắc.

## Tự lập lịch tuần (sáng Thứ 2, 6:00)

Workflow thứ hai `deploy/n8n/lap-lich-tuan.json`. Sáng Thứ 2, n8n nhờ app lấp lịch **tuần sau** cho các khách
Đang phục vụ có bật tự lập lịch: lấy bài web chưa có ngày trước, rồi tới từ khóa "Đã chọn" chưa thành bài (khu vực đứng
đầu hồ sơ thương hiệu ưu tiên), rải Thứ 2 / 4 / 6 khi 3 bài. Bài mới tự qua quét trùng và vào hàng chờ viết. Xếp xong
nhắn Zalo danh sách bài; thiếu từ khóa thì nhắc chọn thêm. Không duyệt, không đăng.

1. Bật cho khách: **Khách hàng → Sửa thông tin → Tự lập lịch: số bài web mỗi tuần** (Thành Đức: 3). 0 là tắt.
2. Đưa workflow vào n8n (khóa, token, mã chat giống workflow nhắn việc):
   ```bash
   cd ~/DICH-VU-SEO
   docker cp deploy/n8n/lap-lich-tuan.json n8n-n8n-1:/tmp/llt.json
   docker exec n8n-n8n-1 n8n import:workflow --input=/tmp/llt.json
   ```
3. Mở workflow **Dịch vụ SEO - lập lịch tuần** → nút **Cấu hình** điền 3 ô như trên → Save → **Test workflow** → bật
   **Active**.

Muốn lập ngay không chờ Thứ 2: trang **Lịch** của khách có nút **Lập lịch tuần sau ngay**. Chạy lại nhiều lần không
tạo thừa: tuần đã đủ bài thì thôi.

## Hộp thư ra: báo khi máy AI cần người (mỗi 10 phút)

Workflow `deploy/n8n/hop-thu.json` (Đợt 4). App ghi tin vào hộp thư ra cùng lúc với thay đổi nghiệp vụ, ví dụ máy AI
báo lỗi cần người: hết lượt gói, đăng nhập hết hạn, lỗi code. Mỗi loại lỗi của mỗi máy chỉ báo một lần mỗi ngày.
n8n hỏi `/n8n/hop-thu`, nhắn Zalo, rồi báo lại `/n8n/hop-thu/da-gui`. Zalo lỗi thì tin còn đó, 10 phút sau gửi lại.

```bash
cd ~/DICH-VU-SEO
docker cp deploy/n8n/hop-thu.json n8n-n8n-1:/tmp/hop-thu.json
docker exec n8n-n8n-1 n8n import:workflow --input=/tmp/hop-thu.json
```
Mở workflow **Dịch vụ SEO - hộp thư ra** → nút **Cấu hình** điền 3 ô như workflow nhắn việc → Save → bật **Active**.
