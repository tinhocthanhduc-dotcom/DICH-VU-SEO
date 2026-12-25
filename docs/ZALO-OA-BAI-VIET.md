# Bài viết Zalo OA (việc #9, 15/12/2026)

Anh Tuấn chốt 15/12/2026: kênh nội dung Zalo OA (bài viết, video, broadcast) đặt ở app Marketing, dùng chung kết nối OA
của `app/video_zalo.py` (PR #201). App quản lý chỉ giữ ZNS và tin cá nhân. Code: `app/zalo_article.py`.

## Soạn
- Bài kênh **Zalo OA** trong Lịch nội dung (đã có sẵn kênh), hoặc trang **Uy tín › Bài viết OA › Soạn bài Zalo từ bài web**:
  máy trên Z2 viết bản rút gọn 80–150 chữ, cuối bài có link về bài web. Ảnh bìa: xem và đổi ở khung **Ảnh bìa Zalo** trên
  trang bài (nút "Làm ảnh bìa" ở từng ảnh đăng kèm, chọn ảnh Thư viện hoặc tải ảnh lên, "Để app tự chọn"). Thứ tự: ảnh
  người chọn → ảnh đăng kèm đầu tiên → ảnh máy chọn như bài Facebook (ảnh Thư viện, ảnh bài web). Đổi ảnh bìa là sửa bài
  nên bài về chờ duyệt. App tự thu ảnh về ≤1 MB.
- **Không ghi giá** trong bài Zalo OA: bài có giá hoặc chỗ trống `[điền giá]` bị chặn ngay lúc duyệt và lúc đăng.

## Duyệt và đăng
- Mặc định chỉ **người** (Chủ / Người duyệt) bấm duyệt mới cho bài lên OA. Lúc bấm, app ghi dấu `zalo:duyet:<bộ xuất bản>` vào bảng
  actions. Từ 24/12/2026 Đội AI cũng ghi được dấu này khi anh bật ô bài Zalo OA ở trang Tự động (`approve_by_policy`, xem
  `DOI-AI.md`). Đường máy khác (chiến dịch) không có dấu nên bài chỉ Đã duyệt, không lên OA; nút "Đăng lên Zalo OA ngay"
  trên trang bài cũng đòi dấu này.
- Không có ngày dự kiến: lên OA ngay khi duyệt. Có ngày: lên lúc giờ đăng (giờ đăng Facebook ở trang Đội AI) ngày đó, lượt
  mỗi giờ của n8n đăng. Quá 2 ngày thì không tự đăng.
- Các bước: `article/create` type=normal (tiêu đề ≤150, tác giả = tên OA, mô tả ≤300, ảnh bìa link công khai có chữ ký
  `/cong-khai/zalo-bai-bia/<id>/<chữ ký>.jpg`, nội dung HTML) → `article/verify` tới khi có id → `getdetail` lấy
  `link_view` → ghi lượt đăng (publications, kênh ZALO, mức 1) và bảng `zalo_oa_articles`.
- Khóa chống trùng `publish:bundle:<bộ>:ZALO`; lỗi thì lượt mỗi giờ tự thử lại tối đa 3 lần (bấm Đăng ngay thì làm lại từ đầu).
  Sửa bài sau khi duyệt thì phải duyệt lại. Bản thử (staging) không đăng, không ẩn/hiện.

## Danh sách bài viết OA
- Trang `/khach-hang/<id>/zalo-oa/bai-viet`: đọc bài thường + bài video trên OA (`article/getslice`, tối đa 500 mỗi loại),
  lượt xem, chia sẻ. App tự đọc lại 12 giờ một lần, hoặc bấm **Đồng bộ từ OA**.
- **Ẩn / Hiện** (Chủ / Người duyệt): đọc chi tiết bài rồi gửi lại `article/update` nguyên nội dung với trạng thái mới.

## ONE
Dòng `BAI-DANG` gửi ONE (`/ext/v1/results`) có thêm số `oa_posts` = lượt đăng kênh Zalo OA trong tháng + bài video lên OA.

## Quay lại
`alembic downgrade 0083` xóa bảng `zalo_oa_articles` (bài trên OA vẫn còn; link bài app đăng vẫn ở publications và lịch sử
bài), rồi trả code về bản trước. Bài Zalo OA lại chép tay như cũ.
