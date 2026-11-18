# Sao lưu ra ngoài Z2 và diễn tập khôi phục

Đợt 1 Growth OS (D1-4, D1-5). Mục tiêu: Z2 hỏng ổ cứng hoặc bị xóa nhầm vẫn dựng lại được app, **gồm database, ảnh và khóa giải mã**.

## Ba thứ cần có để khôi phục

| Thứ | Ở đâu | Ghi chú |
|---|---|---|
| Database (`seo-....dump`) | Z2 `~/sao-luu-dich-vu-seo` + Google Drive | Mỗi đêm 2h |
| Ảnh (`anh-....tar.gz`): logo, ảnh đã ghép, ảnh đã sửa | Z2 + Google Drive | Mỗi đêm 2h |
| Tư liệu gốc chụp thật (`kh*/goc`) và video (`kh*/video`) | **Chỉ Z2**, không sao lưu (anh chốt 18/11/2026) | — |
| **Khóa giải mã** `SECRET_KEY` (trong `deploy/.env`) | **Anh cất riêng, không để trên Drive sao lưu** | Mật khẩu web khách và khóa Google trong database được mã hóa bằng khóa này. Mất khóa thì phải nhập lại mọi kết nối |

Cất `SECRET_KEY` ở một chỗ khác Drive sao lưu: trình quản lý mật khẩu (Google Password Manager, Bitwarden) hoặc giấy cất kỹ. Anh tự mở `deploy/.env` trên Z2 để chép, không gửi khóa qua chat hay Zalo. `TUNNEL_TOKEN` và `DB_PASSWORD` lấy lại được (tạo mới) nên không bắt buộc cất.

## Cài chép lên Google Drive (anh làm một lần, khoảng 15 phút)

1. Trên Z2: `sudo apt install rclone` (hoặc `curl https://rclone.org/install.sh | sudo bash`).
2. `rclone config` → `n` (mới) → tên **`saoluu`** → loại `drive` → để trống client id/secret → scope `1` (toàn quyền) hoặc `3` (chỉ file rclone tạo, an toàn hơn) → không cấu hình nâng cao → khi hỏi "Use web browser" chọn `n` và làm theo hướng dẫn mở link trên máy tính để đăng nhập Google.
3. Thử: `scripts/sao-luu.sh` → cuối cùng in "đã chép lên saoluu:DichVuSEO-sao-luu". Trên Drive có thư mục `DichVuSEO-sao-luu/database` và `/anh`.
4. Cron (thay dòng cũ): `0 2 * * * /home/tuan/DICH-VU-SEO/scripts/sao-luu.sh >> /home/tuan/sao-luu.log 2>&1`

Chưa cài rclone thì script vẫn sao lưu trên Z2 nhưng báo lỗi "CHƯA chép ra ngoài Z2" trong log.
Drive giữ 60 ngày database, 14 ngày ảnh. Script kiểm bản database đọc được trước khi chép.

## Diễn tập khôi phục (mỗi quý một lần, lần đầu trong Đợt 1)

Làm trên **bản thử**, không đụng bản thật.

1. Cài bản thử nếu chưa có (docs/BAN-THU-VA-TRIEN-KHAI.md).
2. Tải bản sao lưu **từ Drive** (để chắc bản trên Drive dùng được):
   `rclone copy saoluu:DichVuSEO-sao-luu/database/seo-<ngày>.dump ~/khoi-phuc/` và tương tự file ảnh.
3. Mở `deploy/.env.staging`, tạm dán `SECRET_KEY` **lấy từ chỗ cất khóa** (không chép từ `deploy/.env`, để thử đúng chỗ cất).
4. `scripts/khoi-phuc-thu.sh ~/khoi-phuc/seo-<ngày>.dump ~/khoi-phuc/anh-<ngày>.tar.gz`
5. Mở http://127.0.0.1:8021 (qua `ssh -L 8021:127.0.0.1:8021`), kiểm:
   - Đăng nhập được, thấy khách và bài như bản thật.
   - Mở Thư viện, ảnh hiện được.
   - Vào Kết nối web của KH001, bấm **Kiểm tra kết nối**: báo kết nối được nghĩa là giải mã đúng (chỉ đọc, bản thử không ghi được lên web).
   - Thử bấm đăng một bài: phải báo "Đây là BẢN THỬ…".
6. Xong: đổi `SECRET_KEY` trong `deploy/.env.staging` về chuỗi ngẫu nhiên riêng, rồi `scripts/len-z2.sh <commit> thu`.
7. Ghi biên bản: ngày, file sao lưu dùng, thời gian khôi phục, kết quả 4 ô kiểm ở bước 5. Gửi em để ghi vào nghiệm thu (cổng S6).
