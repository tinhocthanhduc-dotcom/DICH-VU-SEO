# Cài Dịch vụ SEO lên máy chủ Z2

App chạy riêng, không đụng app Thành Đức đang chạy: database, mạng Docker và đường hầm Cloudflare đều riêng.
Địa chỉ: **https://marketing.quanlythanhduc.com**

## 1. Tạo đường hầm Cloudflare (làm 1 lần, trên máy tính)

1. Vào https://one.dash.cloudflare.com → **Networks** → **Tunnels** → **Create a tunnel** → chọn **Cloudflared**.
2. Đặt tên `dich-vu-seo` → **Save tunnel**.
3. Ở bước cài đặt, chọn **Docker**, bấm nút copy ở dòng `docker run ...`, dán ra Notepad, lấy đoạn mã dài sau chữ `--token` (đây là `TUNNEL_TOKEN`). Không cần chạy lệnh Cloudflare đưa.
4. Để nguyên tab này. Nút **Continue** chỉ sáng sau khi app chạy trên Z2 (làm phần 2 và 3 trước).
5. Khi đã kết nối, bấm **Continue** (hoặc vào đường hầm → **Routes** → **Add route**), điền:
   - Subdomain: `marketing`, Domain: `quanlythanhduc.com`
   - Path: **để trống**
   - Service URL: `http://web:8000`
6. Bấm **Add route**. Cloudflare tự tạo bản ghi DNS cho marketing.quanlythanhduc.com.

## 2. Lấy code và điền cấu hình (trên Z2)

```sh
cd ~
git clone https://github.com/tinhocthanhduc-dotcom/DICH-VU-SEO.git
cd DICH-VU-SEO
cp deploy/env.example deploy/.env
openssl rand -hex 32   # chép kết quả vào DB_PASSWORD
openssl rand -hex 32   # chạy lần nữa, chép vào SECRET_KEY
nano deploy/.env       # dán TUNNEL_TOKEN ở bước 1
```

## 3. Chạy app

Dán **từng dòng một**, mỗi dòng bấm Enter.

```sh
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
curl -s http://127.0.0.1:8020/health    # thấy {"ok":true} là chạy
```

## 4. Tạo tài khoản Chủ và khách số 1

```sh
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web \
  python -m scripts.tao_tai_khoan tuan "Bùi Minh Tuấn" --chu
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web python -m scripts.tao_khach_thanh_duc
```

Mở https://marketing.quanlythanhduc.com, đăng nhập bằng tài khoản vừa tạo.

## 5. Sao lưu mỗi đêm

```sh
crontab -e
# thêm dòng:
0 2 * * * /home/tuan/DICH-VU-SEO/scripts/sao-luu.sh >> /home/tuan/sao-luu.log 2>&1
```

Bản sao lưu nằm ở `~/sao-luu-dich-vu-seo`, giữ 30 bản gần nhất. Chép ra Google Drive, cất khóa giải mã và diễn tập khôi phục: docs/SAO-LUU-KHOI-PHUC.md.

## Cập nhật khi có bản mới

Từ Đợt 1 Growth OS (11/2026): triển khai theo commit, thử ở bản thử trước, xem docs/BAN-THU-VA-TRIEN-KHAI.md.

```sh
cd ~/DICH-VU-SEO && git checkout main && git pull   # chỉ lần đầu, để có scripts/len-z2.sh
scripts/len-z2.sh <commit> that
```

App tự nâng cấp cấu trúc database mỗi lần khởi động.
