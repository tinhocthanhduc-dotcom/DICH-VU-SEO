# Cho Codex trên Z2 tự viết bài

Bấm **Nhờ Codex viết** trên trang bài là bài vào hàng chờ. Codex trên Z2 (đang đăng nhập gói ChatGPT, dùng chung với
máy Đăng web của Thành Đức) hỏi việc mỗi 30 giây, viết xong gửi về app. Bài về ở trạng thái **Có nháp**, người vẫn
phải đọc và duyệt như thường. Không tốn phí API.

## Cài một lần trên Z2

Dán **từng dòng một**.

1. Tạo khóa riêng cho máy viết bài:
   ```
   openssl rand -hex 32
   ```
2. Mở cấu hình, thêm dòng `AI_WORKER_KEY=` rồi dán chuỗi vừa tạo vào sau dấu `=`:
   ```
   nano ~/DICH-VU-SEO/deploy/.env
   ```
3. Chép khóa từ `deploy/.env` sang file khóa (máy tự chép, khỏi gõ sai):
   ```
   cd ~/DICH-VU-SEO && grep '^AI_WORKER_KEY=' deploy/.env | cut -d= -f2- | tr -d " \"'\r" > ~/.dichvuseo-ai-key && chmod 600 ~/.dichvuseo-ai-key
   ```
4. Khởi động lại app để nhận khóa:
   ```
   cd ~/DICH-VU-SEO && docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
   ```
5. Chạy thử một lượt (không báo lỗi là được):
   ```
   SEO_CODEX_CHAY_GIAY=1 python3 ~/DICH-VU-SEO/scripts/codex_viet_bai.py
   ```
6. Cho cron chạy mỗi 5 phút:
   ```
   crontab -e
   ```
   thêm dòng:
   ```
   */5 * * * * python3 /home/tuan/DICH-VU-SEO/scripts/codex_viet_bai.py >> /home/tuan/codex-viet-bai.log 2>&1
   ```

## Khi có trục trặc

- Trang bài báo "Codex trên Z2 không hỏi việc đã N phút": cron chưa chạy. Xem `tail -20 ~/codex-viet-bai.log`.
- Log báo `Lỗi 401`: khóa trong `~/.dichvuseo-ai-key` khác `AI_WORKER_KEY` trong `deploy/.env`. Chạy lại bước 3 rồi bước 4.
- Log báo `Lỗi 404 ... Chưa bật máy viết bài`: chưa khởi động lại app sau khi thêm khóa (bước 4).
- Trang bài báo "Codex không viết được ...": thường do hết lượt gói ChatGPT hoặc phiên đăng nhập Codex hết hạn
  (chạy `codex login` trên Z2). Bấm nhờ lại, hoặc tự chép sang ChatGPT như cũ.
