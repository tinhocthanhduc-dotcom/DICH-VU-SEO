# Đánh giá Google

Tab **Đánh giá Google** trong trang khách (`/khach-hang/{id}/danh-gia`):

1. **Link xin đánh giá**: lấy ở hồ sơ doanh nghiệp Google → Xin đánh giá (Tăng số lượng bài đánh giá) → chép link dạng `https://g.page/r/.../review`. App chỉ nhận link Google.
2. **Mã QR + thẻ in**: nút "In thẻ cảm ơn" mở trang 4 thẻ/A4 (màu đầu tiên trong hồ sơ thương hiệu, hotline lấy từ số điện thoại của khách). "Tải ảnh QR" cho file PNG nét để chèn vào ấn phẩm khác.
3. **Tin Zalo mẫu**: 3 tình huống (sau sửa máy, sau giao hàng/nạp mực, khách quen), bấm chép rồi gửi tay. Tin mời mọi khách, không lọc khách hài lòng, không hứa quà (đúng chính sách Google).
4. **Theo dõi số đánh giá**: ghi tay số sao + tổng số đánh giá theo ngày (ghi lại cùng ngày là sửa). Báo cáo tháng lấy dòng cuối tháng so với dòng cuối tháng trước, hiện khối "Đánh giá trên Google" và câu tóm tắt.

Số sao và tổng số đánh giá vẫn ghi tay. Migration `0023` (clients.review_link, bảng review_snapshots). Thư viện mới: `segno` (tạo QR, thuần Python).

## Trả lời đánh giá (mục 5)

Dán đánh giá mới (tên, số sao, nội dung) → máy AI trên Z2 của khách (Codex/Claude theo "máy viết mặc định") soạn câu trả lời qua cổng `/ai/danh-gia/viec` (script `scripts/may_ai.py`, hàm `viec_danh_gia`, chạy chung cron máy viết, không cần cài thêm). Đánh giá 1–3 sao được soạn trước, lời dặn bắt xin lỗi, không cãi, mời liên hệ số điện thoại của khách. Người đọc, sửa, chép lên Google rồi bấm "Đã đăng lên Google". Migration `0024` (bảng review_replies).

## App tự lấy đánh giá, duyệt là đăng (30/12/2026)

Khách đã nối Google Business ("Sẵn sàng") thì không cần dán tay, không cần ONE:

- Mỗi giờ (hoặc nút **Lấy đánh giá mới ngay**) app đọc Google, đánh giá chưa trả lời trong 30 ngày thành một dòng ở mục 5, máy trên Z2 soạn câu trả lời,
  soạn xong nhắn Zalo một lần. Đánh giá anh đã dán tay thì gắn vào dòng cũ, không nhân đôi.
- Chủ hoặc Người duyệt đọc, sửa rồi bấm **Duyệt và đăng lên Google**: app đăng đúng chữ đó. Không có chỗ nào tự đăng.
- Đã có câu trả lời khác trên Google thì không ghi đè. Trả lời ở nơi khác (Google, ONE) thì lượt sau dòng tự thành "Đã đăng".
- Khách sửa đánh giá khi chưa trả lời: máy soạn lại theo chữ mới. **Bỏ qua, không trả lời**: không hiện lại nữa.
- Không lưu tên, ảnh người đánh giá; số điện thoại, email trong nội dung được che.
- Google lỗi quá 1 ngày thì nhắn Zalo mỗi ngày một lần, lỗi hiện trên trang. Code: `app/google_reviews.py`, migration `0091`.

## Đánh giá qua API và trả lời duyệt ở ONE (15/12/2026, ONE-160)

Google đã duyệt Business Profile API (dự án 893784205595). Anh chọn: app giữ kết nối Google duy nhất, ONE là nơi duyệt.

- **Đọc**: mỗi giờ (lượt đồng bộ ERP / nút Đồng bộ), app đọc tối đa 200 đánh giá mới cập nhật của địa điểm đã chọn ở trang Kết nối Google Business (API v4 `accounts/*/locations/*/reviews`) và gửi ONE (`POST /ext/v1/reviews`). Không gửi tên/ảnh người đánh giá.
- **Trả lời**: anh sửa nháp của agent CSKH ở ONE › Chăm sóc khách hàng, bấm "Duyệt và đăng lên Google". Mỗi 10 phút app nhận câu đã duyệt (`POST /ext/v1/review-replies/take`), đăng đúng chữ đó (`PUT .../reviews/{id}/reply`), báo ONE `posted` hoặc `failed` (quota, not_found, auth, api_disabled, location_changed, not_connected, already_replied). Đánh giá đã có câu trả lời khác trên Google thì không ghi đè (already_replied); muốn sửa câu cũ thì sửa thẳng trên Google. Mạng lỗi thì không báo, ONE giao lại sau 15 phút; gửi lại cùng chữ chỉ ghi đè.
- Cần ở ONE › Thiết lập › App kết nối › Đổi quyền: bật "Gửi đánh giá Google" và "Đăng lên Google câu trả lời đánh giá anh/chị đã duyệt" (khóa `ONE_FEED_KEY` giữ nguyên).
- Phần dán tay (mục 5) luôn dùng được, có nối ONE hay không (29/12/2026). Code: `app/one_reviews.py`, `app/google_business.py` (list_reviews, put_reply).

## Bài Google Business đăng qua API (15/12/2026)

- Thẻ "Bài Google Maps" ở Điều hành: khi khách đã kết nối Google Business ("Sẵn sàng"), có thêm nút **Duyệt & đăng lên Google**: app duyệt bài (nếu còn nháp), đăng đúng bộ đã duyệt bằng localPosts (bài "Thông tin cập nhật", nút Gọi ngay; bài có link thì Tìm hiểu thêm), ghi Đã đăng (level 1). Bấm lại sau khi đã đăng bị từ chối (chống trùng theo bộ đã duyệt). Google từ chối thì bài vẫn "đã duyệt", sửa rồi bấm lại. Mất mạng, hết giờ chờ hoặc Google lỗi 5xx khi gửi bài: chưa rõ Google đã tạo bài chưa (localPosts không chống trùng) nên app KHÔNG cho bấm đăng qua API lại; anh mở Google Maps kiểm tra, có bài hoặc chép tay xong thì bấm "Đã đăng lên Google". Chỉ Chủ hoặc Người duyệt bấm được (server kiểm).
- Bài còn "[điền giá]" hoặc dài quá 1.500 ký tự: không đăng, mở bài sửa. Chưa kết nối Google: vẫn chép tay + "Đã đăng lên Google".
- Máy chỉ tự duyệt khi anh bật ô bài Google ở trang Tự động (24/12/2026, xem `DOI-AI.md`). Ảnh vẫn thêm tay trên Google nếu muốn. Code: `app/google_posts.py`, `google_business.create_post`.
- 15/12/2026 (anh Tuấn: bài lên Google không có hình): bài Google đăng qua API luôn kèm 1 ảnh (localPosts media PHOTO, sourceUrl = link công khai có chữ ký /cong-khai/zalo-bai-bia/…, ảnh ≤1 MB). Chọn ảnh giống ảnh bìa Zalo OA: ảnh anh chọn ở khung "Ảnh bài Google" trên trang bài → ảnh đăng kèm đầu tiên → ảnh máy tự chọn như Facebook. Không có ảnh nào thì chặn trước khi duyệt (NO_IMAGE).

## Duyệt trước, tự đăng đúng ngày (24/12/2026)

- Zalo OA và Google Business mỗi ngày phải có bài: ONE giao mỗi kênh một mục một ngày trong kế hoạch nội dung (`google_business`, xem `NOI-ONE.md`), app viết sẵn.
- Bài Google có ngày đăng chưa tới: nút **Duyệt, tự đăng <giờ ngày>** (thẻ Điều hành, trang bài) hoặc "Duyệt ngay trên ONE". App kiểm như khi đăng ngay (quyền, kết nối, ảnh, `[điền giá]`, độ dài), khóa bộ xuất bản, ghi dấu người duyệt `google:duyet:<bộ>`. Lượt mỗi giờ (`google_posts.run_due`) đăng khi tới ngày và giờ đăng của khách.
- Không có dấu duyệt (người bấm, hoặc máy theo ô bài Google ở trang Tự động) cho đúng bộ đang hiệu lực thì không bao giờ tự đăng: bài nháp, bài sửa lại sau khi duyệt, bài đã duyệt từ trước bản này.
- Lỗi rõ ràng thử lại tối đa 3 lần rồi thẻ hiện lại kèm lý do. Không rõ Google đã nhận chưa: không tự đăng lại. Trễ quá 2 ngày hoặc mất kết nối Google: chờ người.
- Vẫn còn nút "Duyệt & đăng lên Google" (lên ngay). Bài ONE giao cho ngày xa hơn 7 ngày chưa hiện ở Điều hành để không ngập hàng chờ; mở trong Lịch nội dung vẫn duyệt được.
- Thứ Bảy Đội AI vẫn soạn bài Google của mình; bài ONE giao cùng ngày chưa duyệt thì nhường ngày, đã duyệt thì Đội AI thôi (29/12/2026).
