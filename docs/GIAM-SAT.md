# Giám sát trên Z2: Uptime Kuma + SEOnaut

Hai phần mềm mã nguồn mở, miễn phí, chạy riêng trên Z2 (file `deploy/docker-compose.giam-sat.yml`, tên dự án Docker
`giamsat`). Không đụng database, ảnh hay khóa của app Dịch vụ SEO.

| Phần mềm | Làm gì | Mở ở đâu |
| --- | --- | --- |
| **Uptime Kuma** 2.5.12 (MIT) | 1–2 phút kiểm một lần thanhduc.vn, app marketing, n8n, cổng tải ảnh. Sập hoặc SSL sắp hết hạn thì nhắn Zalo ngay qua bot canh máy. Có % hoạt động theo tháng. | `http://192.168.10.200:8027` |
| **SEOnaut** (MIT, ghim commit a67387f) | Chiều Chủ nhật quét cả web thanhduc.vn: link hỏng 404, link trỏ vào bài đã gộp 301, chuyển hướng vòng, tiêu đề/mô tả trùng hoặc thiếu, ảnh thiếu alt, trang mồ côi. Sáng Thứ 2 nhắn Zalo tóm tắt tiếng Việt, so với tuần trước. | `http://192.168.10.200:8026` |

Hai trang chỉ mở trong **Wi-Fi cửa hàng**, không đưa lên Cloudflare: SEOnaut cho bất kỳ ai mở trang tự tạo tài khoản.
Ngoài cửa hàng anh vẫn nhận tin Zalo bình thường.

Lưu ý: cả hai chạy trên Z2, nên **Z2 tắt hẳn hoặc mất mạng thì không báo được** (giống canh máy). Canh máy vẫn lo
phần máy Z2 (ổ đĩa, RAM, container, sao lưu); Uptime Kuma lo các trang web khách và anh nhìn thấy.

RAM thêm khoảng 300–400 MB (MySQL của SEOnaut ~200 MB, Uptime Kuma ~100 MB).

## 1. Cài (một lần, khoảng 15 phút)

SSH vào Z2:

```sh
cd ~/DICH-VU-SEO && git fetch
cp deploy/env.giam-sat.example deploy/.env.giam-sat
openssl rand -hex 24          # chép chuỗi này vào SEONAUT_DB_PASSWORD
nano deploy/.env.giam-sat      # điền GS_BIND = IP Z2 (hostname -I), SEONAUT_DB_PASSWORD; email/mật khẩu điền sau bước 3
docker compose -f deploy/docker-compose.giam-sat.yml --env-file deploy/.env.giam-sat up -d
docker compose -f deploy/docker-compose.giam-sat.yml --env-file deploy/.env.giam-sat ps   # 3 dòng "running"/"healthy"
```

Z2 tự lên bản mới mỗi 15 phút nên sau khi PR merge thư mục đã có sẵn file `deploy/docker-compose.giam-sat.yml`
(kiểm: `ls deploy/docker-compose.giam-sat.yml`).

## 2. Uptime Kuma

1. Điện thoại/máy tính bắt Wi-Fi cửa hàng, mở `http://192.168.10.200:8027`. Lần đầu nó hỏi tạo tài khoản quản trị:
   chọn database **SQLite** (Embedded/SQLite) rồi tạo tài khoản quản trị ngay (tên + mật khẩu riêng, không dùng lại mật khẩu app). Chọn ngôn ngữ Tiếng Việt ở Cài đặt › Giao diện.
2. **Cài đặt › Thông báo › Thiết lập thông báo**:
   - Loại: **Webhook**. Tên: `Zalo canh máy`.
   - URL: `https://bot-api.zaloplatforms.com/bot<TOKEN>/sendMessage`, thay `<TOKEN>` bằng `CANH_MAY_ZALO_BOT_TOKEN`
     trong `~/THANHDUC-APP/deploy/.env` (bot riêng của canh máy, để app hỏng vẫn báo được).
   - Kiểu nội dung: **Custom Body**. Dán nội dung file `deploy/giam-sat/zalo-uptime-kuma.liquid`
     (`cat deploy/giam-sat/zalo-uptime-kuma.liquid`), thay `MA_CHAT_CUA_ANH` bằng `CANH_MAY_ZALO_CHAT_ID`.
   - Thêm tiêu đề (Additional Headers): `{"Content-Type": "application/json"}`
   - Tick **Bật mặc định** và **Áp dụng cho mọi theo dõi hiện có**. Bấm **Kiểm tra**: Zalo nhận "Thử báo Zalo từ Uptime Kuma".
3. **Thêm theo dõi** (Add New Monitor), mỗi dòng một cái:

| Tên | Loại | Địa chỉ | Ghi chú |
| --- | --- | --- | --- |
| thanhduc.vn | HTTP(s) - Từ khóa | `https://thanhduc.vn/` , từ khóa `Thành Đức` | Khoảng 120 giây, thử lại 2 lần, quá giờ 48 giây (hosting chậm ban đêm, tránh báo nhầm). Tick **Thông báo hết hạn chứng chỉ**. Trang "Error establishing a database connection" không có chữ này nên cũng bị bắt. |
| App marketing | HTTP(s) - Từ khóa | `https://marketing.quanlythanhduc.com/health`, từ khóa `commit` | Khoảng 60 giây, tick hết hạn chứng chỉ. |
| App quản lý | HTTP(s) | `https://quanlythanhduc.com/health` | Canh máy đã canh; thêm để có % hoạt động tháng. |
| n8n | HTTP(s) | `http://192.168.10.200:5678/healthz` | n8n chết thì tin Zalo đơn mới, việc chờ duyệt cũng ngừng. |
| Cổng tải ảnh | HTTP(s) | `http://192.168.10.200:8025/` | Cổng 8025 trong cửa hàng. |

4. (Tùy chọn) **Trang trạng thái**: tạo một trang gom 5 theo dõi để mở xem nhanh % hoạt động 30 ngày khi làm báo cáo tháng.

## 3. SEOnaut

1. Mở `http://192.168.10.200:8026` (Wi-Fi cửa hàng) → **Sign up**: tạo tài khoản (email + mật khẩu riêng). Điền đúng
   email/mật khẩu này vào `SEONAUT_EMAIL`, `SEONAUT_PASSWORD` trong `deploy/.env.giam-sat`.
2. **Add project**: URL `https://thanhduc.vn/`. Tick **Crawl sitemap** (lấy cả trang sản phẩm có trong sitemap) và
   **Check external links** nếu muốn bắt cả link ra ngoài bị hỏng. Không tick "Ignore robots.txt".
3. Bấm **Crawl** để quét lần đầu (web vài nghìn trang mất khoảng 30–90 phút; máy quét 2 luồng, nghỉ ngẫu nhiên dưới
   1,5 giây giữa các lần để không làm chậm hosting). Xong thì xem kết quả trên trang (tiếng Anh, bấm từng loại lỗi để ra
   danh sách trang).
4. Thử tóm tắt tiếng Việt: `python3 scripts/seo_ky_thuat.py xem` (chỉ in, không gửi).
5. Cài lịch tự chạy: `crontab -e`, thêm:

```
0 14 * * 0  cd /home/tuan/DICH-VU-SEO && python3 scripts/seo_ky_thuat.py quet >> /home/tuan/seo-ky-thuat.log 2>&1
30 7 * * 1  cd /home/tuan/DICH-VU-SEO && python3 scripts/seo_ky_thuat.py bao  >> /home/tuan/seo-ky-thuat.log 2>&1
```

Quét 14:00 Chủ nhật (tránh 0–5 giờ sáng là lúc hosting thanhduc.vn hay chậm/lỗi database). Báo 7:30 Thứ 2: tin vào
hộp thư ra của app, n8n nhắn Zalo trong 10 phút, cùng buổi sáng Đội AI xếp việc tuần.

Tin Zalo mẫu:

```
Dịch vụ SEO: kết quả quét SEO kỹ thuật tuần này
- thanhduc.vn, quét 29/11 14:00: 1.240 trang. lỗi nặng 7 · cảnh báo 96 · nên xem 31
  ! Link trỏ vào trang đã chuyển hướng (301/302): 5 (tuần trước 12)
  ! Trang không tồn tại (404, link hỏng): 2 (mới)
  · Tiêu đề trùng nhau: 18
  · Ảnh thiếu alt: 9 (tuần trước 40)
  Xem từng trang: http://192.168.10.200:8026 (Wi-Fi cửa hàng)
```

Cách dùng kết quả: lỗi nặng (404, link vào trang 301, chuyển hướng vòng) sửa trong tuần; nhiều bài trùng tiêu đề thì
xem lại ở tab **Bài trùng** của app; ảnh thiếu alt máy alt tự làm mỗi ngày nên số này phải giảm dần.

### Bị chặn

Tin báo "chỉ đọc được 0–2 trang" nghĩa là web hoặc Cloudflare của thanhduc.vn chặn máy quét. Cách xử lý: Cloudflare ›
Security › WAF › thêm quy tắc **Skip** cho IP công cộng của Z2 (xem: `curl -s ifconfig.me`), hoặc trong dự án SEOnaut
đổi User agent sang Chrome thường.

## Cập nhật, tắt, gỡ

- Lên bản mới: sửa tag ảnh trong `deploy/docker-compose.giam-sat.yml` qua PR, rồi chạy lại lệnh `up -d` ở bước 1.
- Tắt tạm (giữ dữ liệu): `docker compose -f deploy/docker-compose.giam-sat.yml --env-file deploy/.env.giam-sat stop`,
  và đặt dấu `#` trước 2 dòng cron.
- Gỡ hẳn, xóa luôn dữ liệu giám sát: `... down -v`, xóa 2 dòng cron, `rm deploy/.env.giam-sat ~/giam-sat -r`.
  App Dịch vụ SEO không bị ảnh hưởng.
- Sao lưu: không cần. Mất dữ liệu thì cài lại theo hướng dẫn này (chỉ mất lịch sử % hoạt động và kết quả quét cũ).

Code: `scripts/seo_ky_thuat.py` (chỉ đọc database SEOnaut, gửi tin qua `scripts/bao_he_thong.py --chu-de SEO_KT`).
