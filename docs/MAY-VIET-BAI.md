# Máy viết bài trên Z2: Codex hoặc Claude

Việc viết bài chạy tự động, không còn chép tay sang ChatGPT / Claude:

- Thêm bài mới (thêm tay hoặc từ từ khóa) là bài **tự vào hàng chờ**, nếu khách đang bật "Tự viết bài mới".
- Mỗi khách chọn một **máy viết mặc định**: Codex trên Z2 (gói ChatGPT) hoặc Claude trên Z2 (gói Claude). Sửa ở
  trang khách hàng, nút Sửa.
- Trên trang từng bài có thể chọn máy khác rồi bấm **Viết bài / Viết lại** (ví dụ Codex hết lượt thì đổi sang Claude).
- Bài khách yêu cầu sửa: bấm Viết lại, máy nhận kèm góp ý của khách và bản cũ.

Máy hỏi việc mỗi 30 giây, viết xong gửi về app ở trạng thái **Có nháp**. Người vẫn phải đọc, duyệt nhóm rồi gửi khách
duyệt như thường. Cả hai máy dùng gói đã đăng nhập, **không tốn phí API**.

## Cài một lần trên Z2

Dán **từng dòng một**. Đã cài Codex theo bản hướng dẫn cũ thì bỏ qua bước 1–4 và dòng cron Codex cũ vẫn chạy.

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
4. Cập nhật và khởi động lại app:
   ```
   cd ~/DICH-VU-SEO && git pull && docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
   ```

### Codex (gói ChatGPT)

5. Codex phải đăng nhập sẵn (`codex login`). Chạy thử một lượt, không báo lỗi là được:
   ```
   SEO_CODEX_CHAY_GIAY=1 python3 ~/DICH-VU-SEO/scripts/may_ai.py --may codex
   ```

### Claude (gói Claude)

6. Cài Claude Code nếu chưa có, rồi đăng nhập bằng tài khoản gói Claude (chọn đăng nhập bằng tài khoản Claude,
   không dùng API key):
   ```
   curl -fsSL https://claude.ai/install.sh | bash
   ```
   ```
   claude
   ```
   Đăng nhập xong gõ `/exit`. Script tự bỏ biến `ANTHROPIC_API_KEY` khi gọi Claude nên không bị tính tiền API.
7. Chạy thử một lượt:
   ```
   SEO_CODEX_CHAY_GIAY=1 python3 ~/DICH-VU-SEO/scripts/may_ai.py --may claude
   ```

### Cho cron chạy mỗi 5 phút

8. Mở cron:
   ```
   crontab -e
   ```
   Thêm dòng cho máy anh dùng (dùng cả hai thì thêm cả hai):
   ```
   */5 * * * * python3 /home/tuan/DICH-VU-SEO/scripts/may_ai.py --may codex >> /home/tuan/may-ai-codex.log 2>&1
   */5 * * * * python3 /home/tuan/DICH-VU-SEO/scripts/may_ai.py --may claude >> /home/tuan/may-ai-claude.log 2>&1
   ```
   Dòng cũ `scripts/codex_viet_bai.py` vẫn chạy (là Codex), có thể để nguyên hoặc thay bằng dòng `--may codex`.
   Đừng để cả hai dòng Codex cùng lúc.

## Khi có trục trặc

- Trang bài báo "... chưa hỏi việc lần nào" hoặc "... không hỏi việc đã N phút": cron của máy đó chưa chạy.
  Xem `tail -20 ~/may-ai-codex.log` hoặc `tail -20 ~/may-ai-claude.log`.
- Log báo `Lỗi 401`: khóa trong `~/.dichvuseo-ai-key` khác `AI_WORKER_KEY` trong `deploy/.env`. Chạy lại bước 3 và 4.
- Log báo `Lỗi 404 ... Chưa bật máy viết bài`: chưa khởi động lại app sau khi thêm khóa (bước 4).
- Log báo `Không thấy lệnh claude` (hoặc codex): cron không thấy đường dẫn. Chạy `which claude` rồi thêm vào đầu dòng
  cron, ví dụ `SEO_CLAUDE_BIN=/home/tuan/.local/bin/claude python3 ...`.
- Trang bài báo "Lần trước ... không viết được": thường do hết lượt gói hoặc phiên đăng nhập hết hạn (chạy lại
  `codex login` hoặc `claude`). Chọn máy còn lại trên trang bài rồi bấm Viết lại.
- Log báo `mất giữ chỗ` hoặc `Lỗi 409`: việc đó đã giao lại cho lượt khác (máy chạy quá lâu, hoặc mất mạng hơn
  10 phút), kết quả trễ bị app bỏ để không ghi đè bài của lượt mới. Không cần làm gì.

### Giữ chỗ việc (từ Đợt 4)

Mỗi việc máy nhận có một mã giữ chỗ (`claim`). Trong lúc AI đang làm, máy báo app "còn đang làm" mỗi phút
(`POST /ai/giu-cho`) cho từng việc chưa xong trong lô. Quá 10 phút không báo thì app coi như máy chết; tới hạn treo của
loại việc (thường 30 phút) việc tự về hàng chờ cho máy khác. Máy trả kết quả kèm mã giữ chỗ ở đầu `X-Claim`;
mã không còn khớp thì app trả 409 và bỏ kết quả. Lỗi được xếp loại (tạm thời, hết lượt, cần người, kết quả sai,
lỗi code...); loại cần người được báo Zalo qua hộp thư ra (docs/N8N-NHAN-VIEC.md).

## Tự chèn ảnh giữa bài và gắn từ khóa

- Máy viết xong bài web, app tự thay mỗi chỗ `[ẢNH: mô tả]` bằng một ảnh trong Thư viện của khách nếu mô tả ảnh
  khớp (chung ít nhất 2 chữ và khoảng 40% chữ của chỗ gợi ý; mỗi ảnh dùng một lần trong bài). Chỗ không có ảnh hợp
  thì để trống cho người chọn. Không tốn AI, chỉ so chữ.
- Thư viện có thêm ảnh sau đó: trên trang bài bấm **Tự chèn ảnh Thư viện vào … chỗ gợi ý**.
- Bài vẫn phải có người duyệt; chèn ảnh tự động không đổi bước duyệt.
- **Thêm bài** ở Lịch nội dung có ô chọn từ khóa (để trống chủ đề thì lấy từ khóa làm chủ đề). Bài đã có thì gắn
  hoặc đổi từ khóa ở mục **Kế hoạch**. Từ khóa đang "Mới" được gắn vào bài thì chuyển sang "Đã chọn".
