# Dịch vụ SEO

App quản lý dịch vụ marketing thuê ngoài: nhiều khách hàng, mỗi khách có hồ sơ thương hiệu, từ khóa, lịch nội dung,
bài viết AI có người duyệt, ảnh/video và báo cáo tháng. Chạy trên máy chủ Z2 tại https://marketing.quanlythanhduc.com.

Bản đề xuất kiến trúc và lộ trình: https://claude.ai/artifact/1MsWuSh2zNyZ9xEyKyjEZy

## Đã có (giai đoạn 0)

- Đăng nhập, hai vai trò: **Chủ** (thấy mọi khách, quản lý tài khoản) và **Biên tập** (chỉ thấy khách được giao).
- Danh sách khách hàng: mã KH tự cấp, gói dịch vụ, phí tháng, hợp đồng, tìm không dấu.
- Hồ sơ thương hiệu từng khách: dịch vụ, khu vực, giọng văn, điểm mạnh, điều không được viết, màu, font, logo;
  tự ghép thành đoạn tóm tắt để dán cho AI khi viết bài.
- Nhật ký thao tác, mã chống giả mạo form, khóa tài khoản là đăng xuất ngay.
- Thành Đức là khách số 1 (`scripts/tao_khach_thanh_duc.py`) để chạy thử quy trình.

## Sắp làm

1. Nội dung: từ khóa theo quận, lịch nội dung tháng, viết bài AI, duyệt hai lớp (nhóm rồi khách qua link), đăng nháp WordPress.
2. Báo cáo tháng từ Search Console và GA4, cổng cho khách xem báo cáo.
3. Ảnh theo khung thương hiệu, bài Facebook/Zalo/Google Business.
4. Video ngắn, kiểm tra SEO kỹ thuật.

## Thư mục

| Đường dẫn | Nội dung |
| --- | --- |
| `app/models.py` | Cấu trúc bảng; mọi dữ liệu nghiệp vụ gắn `client_id` |
| `app/clients.py` | Quy tắc khách hàng, hồ sơ thương hiệu, giao việc |
| `app/users.py` | Tài khoản người làm |
| `app/web/` | Giao diện web (Jinja) |
| `migrations/` | Lịch sử cấu trúc database (Alembic) |
| `scripts/` | Tạo tài khoản, tạo khách Thành Đức, sao lưu |
| `deploy/` | Docker Compose cho Z2 |
| `docs/CAI-DAT-Z2.md` | Hướng dẫn cài từng bước |

## Chạy test

```sh
pip install -r requirements-dev.txt
SEO_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/seo_test pytest
```

Test chạy trên PostgreSQL thật, database test bị xóa sạch mỗi lần chạy.
