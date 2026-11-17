# Khóa AI riêng của khách (BYOK)

Khách ngoài không được dùng gói đăng nhập Codex/Claude của Thành Đức (điều khoản nhà cung cấp). Họ chạy AI bằng khóa
API của chính họ. Thành Đức (KH001) vẫn chạy gói đăng nhập như cũ.

## Cách bật cho một khách

1. Trang **Chi phí AI** › cột Chính sách AI của khách: chọn **Khóa API riêng của khách** (khách ngoài mặc định đã là chính sách này).
2. Trang **Khóa AI** › khách đó › **Thêm khóa**: chọn nhà cung cấp, dán khóa, giữ hoặc đổi model cho 3 mức:
   - Rẻ: alt ảnh, chữ trên ảnh
   - Vừa: bài viết, trả lời đánh giá
   - Mạnh: kế hoạch chiến dịch, soát chéo
3. Bấm **Kiểm tra**. Khóa chỉ được dùng khi kiểm tra thành công. Bước này hỏi thông tin model, không tốn token.
4. Nhập **đơn giá model** (đồng / 1 triệu token) ở cuối trang Khóa AI.
   - Có đơn giá thì app giữ chỗ ngân sách và ghi chi phí ước tính.
   - Khách có trần tiền mà model chưa có đơn giá thì việc AI nằm chờ.

Vẽ ảnh nền chưa có bộ nối API ảnh nên chưa chạy bằng khóa riêng.

## An toàn

- **Lưu khóa:** khóa mã hóa bằng khóa suy ra từ `SECRET_KEY` (nằm trong `deploy/.env`, ngoài database). Trang chỉ hiện 4 ký tự cuối. Không có trang hay API nào trả lại khóa gốc.
- **Xóa khóa:** xóa luôn bản mã hóa và không khôi phục được. Lượt AI cũ vẫn giữ mã khóa để đối soát chi phí.
- **Ai giải mã:** chỉ dịch vụ `ai-api` giải mã, ngay lúc gọi. Khóa không bao giờ ghi vào log. Máy gói trên Z2 không bao giờ nhận khóa.
- **Khóa lỗi:** khóa sai hoặc hết tiền thì khóa chuyển sang trạng thái Lỗi / Hết hạn mức và app nhắn Zalo. Việc AI của khách nằm chờ, **không** tự chuyển sang khóa khác hay gói đăng nhập. Sửa xong thì bấm Kiểm tra lại.
- **Bản thử:** bản thử (cổng 8021) không bao giờ gọi nhà cung cấp thật.
- **Sao lưu:** khôi phục database mà không có đúng `SECRET_KEY` thì khóa không giải mã được, phải nhập lại.

## Chạy trên Z2

`scripts/len-z2.sh <commit> that` tự dựng thêm dịch vụ `ai-api` (`python -m app.api_worker`, 30 giây hỏi việc một lần).
Xem log: `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs ai-api --tail 50`.
