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

## Nội dung (giai đoạn 1)

- **Từ khóa**: lấy gợi ý miễn phí từ ô tìm kiếm Google theo từ gốc × khu vực của khách, thêm tay, chọn/bỏ qua,
  tick nhiều dòng để đưa thành bài trong lịch.
- **Lịch nội dung** theo tháng, mỗi bài một kênh (web, Facebook, Zalo OA, Google Business).
- **Soạn bằng AI**: app tạo sẵn yêu cầu kèm hồ sơ thương hiệu để dán vào ChatGPT/Claude (gói đang dùng, không tốn API),
  dán kết quả về là tự tách tiêu đề, mô tả Google, nội dung. Kiểm tra nhanh: độ dài, từ khóa, lỡ ghi giá, hứa số phút.
- **Nhờ Codex viết**: bấm nút là bài vào hàng chờ; Codex trên Z2 (gói ChatGPT, không tốn API) tự viết và gửi về
  ở dạng Có nháp. Bài khách yêu cầu sửa thì Codex nhận kèm góp ý và bản cũ. Cài: `docs/CODEX-VIET-BAI.md`.
- **Duyệt hai lớp**: Chủ duyệt (Nhóm duyệt), rồi khách duyệt qua link không cần tài khoản, hoặc Chủ ghi nhận khách
  đã duyệt qua Zalo (bắt buộc ghi rõ). Sửa bài sau khi duyệt thì phải đưa về nháp, link cũ hết hiệu lực.
- **Lên web**: chỉ bài Đã duyệt mới đưa lên WordPress của khách, luôn ở dạng **bản nháp**; người bấm Đăng trong
  wp-admin. Mật khẩu ứng dụng WordPress lưu mã hóa.

## Sắp làm

1. Báo cáo tháng từ Search Console và GA4, cổng cho khách xem báo cáo.
3. Ảnh theo khung thương hiệu, bài Facebook/Zalo/Google Business.
4. Video ngắn, kiểm tra SEO kỹ thuật.

## Thư mục

| Đường dẫn | Nội dung |
| --- | --- |
| `app/models.py` | Cấu trúc bảng; mọi dữ liệu nghiệp vụ gắn `client_id` |
| `app/clients.py` | Quy tắc khách hàng, hồ sơ thương hiệu, giao việc |
| `app/users.py` | Tài khoản người làm |
| `app/keywords.py` | Từ khóa, gợi ý Google |
| `app/content.py` | Bài viết: lịch, soạn AI, duyệt, lên web |
| `app/web_publish.py` | Gọi WordPress REST, mã hóa mật khẩu |
| `app/web/` | Giao diện web (Jinja) |
| `migrations/` | Lịch sử cấu trúc database (Alembic) |
| `scripts/` | Tạo tài khoản, tạo khách Thành Đức, sao lưu |
| `deploy/` | Docker Compose cho Z2 |
| `docs/CAI-DAT-Z2.md` | Hướng dẫn cài từng bước |
| `docs/CODEX-VIET-BAI.md` | Cho Codex trên Z2 tự viết bài |

## Chạy test

```sh
pip install -r requirements-dev.txt
SEO_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/seo_test pytest
```

Test chạy trên PostgreSQL thật, database test bị xóa sạch mỗi lần chạy.
