# Bản thử (staging) và triển khai theo commit

Đợt 1 Growth OS (D1-3, D1-7). Mục đích: thử bản mới trên Z2 mà **không thể** đăng nhầm lên web khách hay gửi Zalo, và luôn biết Z2 đang chạy đúng commit nào.

## Bản thử khác bản thật ở đâu

| | Bản thật | Bản thử |
|---|---|---|
| File chạy | `deploy/docker-compose.yml` | `deploy/docker-compose.staging.yml` |
| Khóa | `deploy/.env` | `deploy/.env.staging` (khóa **riêng**) |
| Địa chỉ | marketing.quanlythanhduc.com | chỉ trong Z2: http://127.0.0.1:8021 |
| Database, ảnh | riêng | riêng (dự án Docker `dichvuseo-staging`) |
| Ghi lên web khách | được | **bị chặn trong code** (`SEO_ENV=staging`) |
| n8n / Zalo | bật | **tắt trong code** |
| Thanh đỏ "BẢN THỬ" | không | có trên mọi trang |

Chặn trong code nghĩa là: dù database bản thử khôi phục từ bản thật và giải mã được mật khẩu web, mọi lệnh đăng/sửa/xóa lên WordPress vẫn bị từ chối trước khi gửi đi (test `tests/test_ban_thu.py`).

## Cài bản thử lần đầu (anh làm trên Z2, khoảng 10 phút)

```sh
cd ~/DICH-VU-SEO
cp deploy/env.staging.example deploy/.env.staging
nano deploy/.env.staging        # điền DB_PASSWORD và SECRET_KEY mới: openssl rand -hex 32
chmod 600 deploy/.env.staging
scripts/len-z2.sh <commit> thu
```

Mở bản thử từ máy tính khác: `ssh -L 8021:127.0.0.1:8021 tuan@<Z2>` rồi vào http://127.0.0.1:8021.
Tạo tài khoản đăng nhập bản thử: `docker compose -f deploy/docker-compose.staging.yml --env-file deploy/.env.staging exec web python -m scripts.tao_tai_khoan tuan "Bùi Minh Tuấn" --chu`.

## Triển khai theo commit (thay cho git pull)

```sh
scripts/len-z2.sh 1a2b3c4 thu     # thử trước
scripts/len-z2.sh 1a2b3c4 that    # ổn thì lên bản thật
```

- Bản thật chỉ nhận commit **đã merge vào main**.
- Script dừng nếu thư mục có file sửa tay, không đọc và không in file `.env`.
- Xong việc script đọc `/health` và chỉ báo "Xong" khi app trả đúng commit: `{"ok":true,"commit":"1a2b3c4","env":"production"}`.
- Mỗi lần chạy ghi một dòng vào `~/len-z2.log` (ngày giờ, nơi, commit).
- Quay về bản trước: chạy lại script với commit cũ (xem `~/len-z2.log`). Lưu ý: commit cũ hơn mà database đã nâng cấp cấu trúc thì có thể không chạy được; khi đó khôi phục theo docs/SAO-LUU-KHOI-PHUC.md.

Mã commit lấy ở trang PR trên GitHub (dòng "merged commit") hoặc `git log --oneline -5 origin/main`.
