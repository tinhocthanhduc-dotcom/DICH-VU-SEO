# Làm ảnh theo khung thương hiệu

Ảnh đăng mạng xã hội và ảnh đại diện bài web, ghép ngay trên Z2 bằng Pillow, không tốn phí, không gọi AI vẽ chữ
(AI hay viết sai dấu tiếng Việt). Màu, logo, số điện thoại lấy từ hồ sơ từng khách.

## Chuẩn bị cho mỗi khách (làm một lần)

1. Vào khách → **Thông tin** → **Sửa hồ sơ thương hiệu**.
2. Ô **Màu thương hiệu**: dòng 1 là màu chính (nền, dải màu), dòng 2 là màu nhấn (nút hotline, nhãn). Ví dụ:
   ```
   #0B5CAD
   #F5A524
   ```
   Để trống thì dùng xanh dương và vàng cam mặc định.
3. Mục **Logo đóng lên ảnh**: tải file logo (PNG nền trong suốt là đẹp nhất). Chưa có logo thì ảnh ghi tên khách.
4. Số điện thoại ở **Thông tin khách** là số in trên ảnh ("Gọi 0888.304.668").

## Làm ảnh cho một bài

Mở bài trong **Lịch nội dung** → mục **Ảnh đăng kèm**:

| Mẫu | Dùng khi | Ảnh cần |
| --- | --- | --- |
| Sản phẩm | Giới thiệu máy, mực, linh kiện | 1 ảnh sản phẩm (nên nền trắng) |
| Trước và sau | Khoe việc thợ vừa sửa | 2 ảnh: trước và sau |
| Mẹo / bài viết | Bài mẹo, bài web | 1 ảnh minh họa (không bắt buộc) |
| Ưu đãi / thông báo | Ưu đãi theo mùa, thông báo nghỉ lễ | Không bắt buộc |

Chọn một hoặc nhiều cỡ: **Vuông 1080×1080** (Facebook, Zalo), **Dọc 1080×1350**, **Ngang 1200×630** (ảnh đại diện
bài web, Google Business). Muốn đổi chữ hay thêm cỡ thì chọn **Dùng lại ảnh chụp đã tải**, khỏi tải lại.

## Nhờ Codex vẽ ảnh nền (tự động)

Chưa có ảnh chụp cho mẫu **Mẹo / bài viết** hoặc **Ưu đãi**: điền chữ, chọn cỡ, bấm **Nhờ Codex vẽ ảnh nền rồi ghép**.
Codex trên Z2 vẽ bằng công cụ image_gen của gói ChatGPT (không tốn API), theo tiêu đề và các mục của bài, không có
chữ trong ảnh. Vẽ xong (thường 2–5 phút) app tự ghép chữ, logo, hotline vào mẫu ở mọi cỡ đã chọn. Ô **Dặn Codex khi vẽ**
dùng khi muốn cảnh cụ thể.

- Vẽ ảnh luôn do Codex làm, kể cả khi bài viết bằng Claude: Claude trên Z2 không có công cụ vẽ ảnh.
- Mẫu Sản phẩm và Trước và sau không nhờ vẽ được: phải là ảnh chụp thật.
- Bài đã gửi duyệt trong lúc Codex đang vẽ thì app không ghép nữa, báo lỗi để anh đưa về nháp rồi nhờ lại.
- Ảnh Codex vẽ cũng phải duyệt cùng bài như mọi ảnh khác.
- Ảnh giữa bài dạng **sơ đồ, biểu đồ, bản vẽ, mặt bằng** (chỗ `[ẢNH: Sơ đồ ...]`): Codex không dùng image_gen mà viết
  một file SVG gọn, app tự vẽ ra PNG theo màu thương hiệu, chữ tiếng Việt rõ (23/11/2026).
- image_gen từ chối vẽ ảnh giữa bài: Codex dừng ngay, không thử lại cho tốn token; app tự chuyển chỗ đó sang vẽ sơ đồ
  minh họa một lần. Vẫn lỗi thì thẻ đỏ có nút **Vẽ lại** (hoặc **Bỏ** để chọn ảnh Thư viện tay).
- Việc vẽ chạy chung dòng cron máy Codex `scripts/may_ai.py --may codex` (xem `docs/MAY-VIET-BAI.md`), không cần cài
  thêm gì. Codex trên Z2 phải đang đăng nhập gói ChatGPT có công cụ vẽ ảnh.

## Gemini vẽ ảnh đại diện + ảnh Facebook (tùy chọn, trả phí)

Từ 29/11/2026 (anh Tuấn chốt): ảnh đại diện bài web và ảnh bài Facebook của khách **Nội bộ** do Gemini vẽ bằng khóa API
của công ty; ảnh giữa bài, sơ đồ, phiếu Xưởng ảnh vẫn do Codex vẽ (miễn phí). Chữ, logo, hotline vẫn do app tự ghép.

Bật trên Z2:
1. Tạo khóa ở aistudio.google.com/apikey, bật thanh toán (nạp tối thiểu 5 USD).
2. Ghi vào `deploy/.env`: `GEMINI_API_KEY=...` và (tùy chọn) `GEMINI_MONTH_VND=200000`.
3. `cd ~/DICH-VU-SEO && scripts/dc.sh up -d ai-api` (hoặc lên bản như thường lệ).

Cách chạy: máy `ai-api` hỏi việc mỗi 30 giây, nhận ảnh đại diện / ảnh FB đang chờ, gọi Gemini, gửi ảnh về app ghép.
Quay về Codex khi: chưa có khóa; tiền tháng này (ước tính `SEO_GEMINI_IMAGE_VND`, mặc định 1.800đ/ảnh) chạm trần;
Gemini lỗi hoặc từ chối việc đó (không thử lại); việc nằm chờ quá 15 phút. Xem tiền đã dùng ở trang **Chi phí AI**.
Khóa phải ở gói trả phí (bật Billing cho project của khóa trong AI Studio); gói miễn phí báo lỗi 429 quota `limit: 0`.
Đổi model: `GEMINI_IMAGE_MODEL=` trong `deploy/.env` (mặc định `gemini-3.1-flash-image`).
Tắt: xóa `GEMINI_API_KEY` rồi khởi động lại `ai-api`.

### Ảnh thật trước, bớt "kiểu AI" (10/12/2026)

- Máy viết xong bài web chưa có ảnh: nếu Thư viện có **ảnh chụp thật** hợp bài (khớp tiêu đề + từ khóa, đúng hãng/model,
  không thẻ "Không đăng") thì dùng ảnh thật làm ảnh đại diện. Gemini đang bật thì Gemini **chỉnh từ ảnh thật** (giữ nguyên
  thiết bị, chỉ cắt khung, cân sáng, dọn nền); Gemini tắt / hết tiền / lỗi thì app ghép thẳng ảnh thật, không nhờ Codex vẽ.
- Bài Facebook chưa có ảnh: ảnh chụp thật khớp tiêu đề đứng trước ảnh trên web.
- Ảnh do Codex/Gemini vẽ, ảnh từ chat ChatGPT không tính là ảnh thật.
- Đề bài vẽ (Codex và Gemini) tả ảnh chụp nhanh bằng điện thoại, ánh sáng sẵn có, bối cảnh văn phòng/cửa hàng TP.HCM đời
  thường; tránh kiểu studio, bóng loáng, 3D. Sơ đồ SVG giữ nguyên.

## Quy tắc

- Chữ trên ảnh ghi giá hoặc hứa "… phút" mà hồ sơ khách cấm thì app **không cho tạo ảnh**.
- Ảnh duyệt cùng bài: Nhóm duyệt → khách duyệt (link duyệt có hiện ảnh). Thêm hay xóa ảnh sau khi nhóm duyệt thì bài
  quay về **Có nháp**. Bài đang chờ khách hoặc đã duyệt thì khóa ảnh, muốn sửa bấm **Đưa về nháp**.
- Nút **Tải về để đăng** chỉ hiện khi bài đã được khách duyệt.
- Bài web đã duyệt: bấm **Đưa lên web dạng nháp** là ảnh (ưu tiên cỡ Ngang) tự lên làm ảnh đại diện bài WordPress.

## Cập nhật trên Z2

Dán **từng dòng một**, mỗi dòng bấm Enter:

```sh
cd ~/DICH-VU-SEO
git fetch && scripts/len-z2.sh "$(git rev-parse --short=7 origin/main)" that
curl -s http://127.0.0.1:8020/health
```

Thấy `{"ok":true}` là xong. App tự thêm bảng ảnh vào database. Ảnh lưu trong ổ dữ liệu Docker `dichvuseo_media`,
không mất khi cập nhật. Script sao lưu đêm (`scripts/sao-luu.sh`) chép thêm ảnh thành `anh-*.tar.gz`, giữ 7 bản.
