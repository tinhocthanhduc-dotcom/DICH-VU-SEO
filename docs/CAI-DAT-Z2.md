# Cài Dịch vụ SEO lên máy chủ Z2

App chạy riêng, không đụng app Thành Đức đang chạy: database, mạng Docker và đường hầm Cloudflare đều riêng.
Địa chỉ: **https://marketing.quanlythanhduc.com**

## 1. Tạo đường hầm Cloudflare (làm 1 lần, trên máy tính)

1. Vào https://one.dash.cloudflare.com → **Networks** → **Tunnels** → **Create a tunnel** → chọn **Cloudflared**.
2. Đặt tên `dich-vu-seo` → **Save tunnel**.
3. Ở bước cài đặt, chọn **Docker**, chép đoạn mã dài sau chữ `--token` (đây là `TUNNEL_TOKEN`). Không cần chạy lệnh Cloudflare đưa.
4. Bấm **Next** sang **Public Hostname**:
   - Subdomain: `marketing`, Domain: `quanlythanhduc.com`
   - Service: Type `HTTP`, URL `web:8000`
5. **Save**. Cloudflare tự tạo bản ghi DNS cho marketing.quanlythanhduc.com.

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
0 2 * * * /home/tuan/DICH-VU-SEO/scripts/sao-luu.sh
```

Bản sao lưu nằm ở `~/sao-luu-dich-vu-seo`, giữ 30 bản gần nhất.

## Cập nhật khi có bản mới

```sh
cd ~/DICH-VU-SEO && git pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

App tự nâng cấp cấu trúc database mỗi lần khởi động.
