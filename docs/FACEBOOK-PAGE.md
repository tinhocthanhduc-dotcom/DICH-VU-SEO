# Nối Facebook Page (Đợt A API kênh)

Bài kênh **Facebook** đã duyệt có nút **Đăng lên Facebook**: app đăng ngay lên Page (kèm tối đa 10 ảnh của bài),
lưu link bài vào mục Lượt đăng, và mỗi ngày đọc số tương tác (cảm xúc, bình luận, chia sẻ, người thấy nếu Meta cho)
trong 30 ngày đầu. Miễn phí, không cần Meta xét duyệt app.

## Tự đăng sau khi duyệt (anh chọn 17/11/2026)

- Page đã nối: bấm **Duyệt** (hoặc Duyệt và đăng, Ghi nhận khách duyệt) là xong, không phải bấm thêm.
  Ngày đăng còn tới thì **hẹn Facebook tự đăng lúc giờ đăng** ngày đó (mặc định 19:30, đổi ở trang Đội AI → Lịch đăng Facebook); không có ngày hoặc đã qua giờ đăng thì đăng ngay.
- Lượt mỗi giờ (`/n8n/dong-bo-erp`): hẹn bài đã duyệt mà chưa lên (duyệt lúc chưa nối Page, ngày đăng xa hơn 25 ngày,
  khách duyệt qua link), và chuyển bài đã hẹn sang **Đã đăng** khi Facebook đăng xong.
- Máy tự duyệt (Đội AI tự đăng 24h) **không** đưa bài Facebook lên Page: bài chỉ sang Đã duyệt.

## Luật

- Chỉ bài **Đã duyệt** mới có nút. Người bấm là Chủ, hoặc Người duyệt với bài không có giá / bảo hành / thông số. App không tự đăng bài Facebook.
- Đăng đúng **bộ xuất bản đã duyệt**: sửa bài sau khi duyệt thì phải duyệt lại.
- Mỗi bộ đã duyệt chỉ lên Facebook **một lần** (bấm lại bị chặn). Lỗi thì cho bấm lại.
- **Bản thử** (cổng 8021) không bao giờ đăng lên Facebook.
- App Secret và mã Page lưu mã hóa bằng `SEO_SECRET_KEY`; đổi khóa này thì phải nhập lại App Secret và Kết nối lại.

## Cài đặt (anh làm một lần)

1. App Meta (developers.facebook.com) → **Trường hợp sử dụng** → **Quản lý mọi thứ trên Trang** → **Tùy chỉnh**:
   thêm quyền `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `read_insights`, `business_management` (cần khi Page nằm trong Meta Business Suite).
2. **Đăng nhập bằng Facebook** → **Cài đặt**: bật *Đăng nhập OAuth trên web*, thêm URI chuyển hướng
   `https://marketing.quanlythanhduc.com/ket-noi/facebook/callback`.
3. **Cài đặt ứng dụng** → **Thông tin cơ bản**: Miền ứng dụng `marketing.quanlythanhduc.com`; bấm Hiện để chép App Secret.
4. Giữ app ở chế độ **Chưa đăng** (Development).
5. Trong app Marketing: khách → tab **Facebook** → nhập App ID + App Secret → **Kết nối Facebook** → đăng nhập nick
   quản trị Page → chọn Page → Lưu. Có nhiều Page thì chọn Page ở màn hình sau.

## Số liệu

Không cần n8n mới: lượt đồng bộ mỗi giờ (`/n8n/dong-bo-erp`) đọc luôn số Facebook, mỗi bài tối đa ~1 lần/ngày.
Mã Page bị Facebook từ chối (đổi mật khẩu, gỡ quyền) thì tab Facebook hiện lỗi đỏ, bấm **Kết nối lại**.

Code: `app/facebook.py`, `app/web/facebook_views.py`, test `tests/test_facebook.py`, migration 0057.
Phiên bản Graph API: `SEO_FACEBOOK_GRAPH_VERSION` (mặc định v24.0).

## Tự trả lời bình luận (17/11/2026)

- Lúc máy AI trên Z2 hỏi việc, app đọc bình luận mới trên các bài 14 ngày của Page (mỗi Page tối đa 5 phút/lần).
- Máy AI phân loại: **thường** (hỏi dịch vụ, địa chỉ, khen) → app tự trả lời ngay, mời nhắn tin / gọi, không ghi giá;
  **hỏi giá**, **khiếu nại / chê** → không trả lời, Zalo báo anh (tin không có tên khách); **spam** → bỏ qua.
- Từ khóa giá / khiếu nại bị chặn ngay khi đọc, trước cả máy AI. Câu máy soạn có dáng số tiền thì không tự gửi.
- Giới hạn 10 câu/giờ, 60 câu/ngày mỗi Page; quá thì để Chờ duyệt. Nút **Tắt tự trả lời** ở tab Facebook.
- Cần thêm quyền Meta: `pages_read_user_content` (đọc bình luận), `pages_manage_engagement` (trả lời), rồi bấm Kết nối lại.
- Code: `app/facebook_comments.py`, cổng máy `/ai/facebook/viec`, `scripts/may_ai.py: viec_facebook`, migration 0061.

## Tự trả lời tin nhắn Messenger (12/12/2026)

- App đọc cuộc trò chuyện Messenger có tin trong 2 ngày (mỗi Page tối đa 5 phút/lần, `GET {page}/conversations?platform=messenger`).
  Các tin liền nhau của khách sau câu trả lời cuối của Page gộp thành **một lượt**; khách nhắn thêm khi lượt đang chờ thì gộp vào.
- Máy AI phân loại: **thường** → app tự gửi (`POST {page}/messages`, `messaging_type=RESPONSE`), tối đa 10 câu/giờ, 60 câu/ngày;
  **hỏi giá / đặt hàng / khiếu nại** → máy soạn câu gợi ý, KHÔNG gửi, Zalo báo anh (chủ đề `FB_TIN_NHAN`), anh sửa rồi bấm Gửi;
  **spam** → bỏ qua. Từ khóa giá / đặt hàng / khiếu nại chặn trước máy AI; câu có dáng số tiền không tự gửi.
- **Cửa sổ 24 giờ**: chỉ gửi khi tin cuối của khách chưa quá 24 giờ; quá thì trạng thái "Quá 24 giờ", trả lời trong Meta Business
  Suite. App không dùng thẻ tin nhắn (HUMAN_AGENT...) để lách.
- **Khách hỏi**: mỗi cuộc trò chuyện mới (30 ngày chưa có) ghi một Lead kênh `MESSENGER` "Facebook Messenger", `ext_id=fbm:<mã cuộc>`,
  không tên, số điện thoại bị che. Có nối ONE hay không app vẫn ghi (29/12/2026); ONE bật nguồn Messenger cũng gửi cuộc đó về,
  `one_sync` gộp hai bên theo giờ khách nhắn (cách nhau không quá 5 phút).
- Nút **Tắt tự trả lời tin nhắn** riêng (cột `auto_reply_messages`).
- Cần quyền `pages_messaging` (đã thêm vào SCOPES): app Meta → Trường hợp sử dụng → Quản lý mọi thứ trên Trang → Tùy chỉnh →
  Thêm `pages_messaging`, rồi bấm **Kết nối lại**. App để chế độ Development (anh là quản trị app + Page) nên không cần xét duyệt.
  Tắt tin nhắn tự động của Facebook trên Page để khách không nhận hai câu.
- Code: `app/facebook_messages.py`, cổng máy `/ai/facebook/tin-nhan/viec`, `scripts/may_ai.py: viec_tin_nhan`, loại việc AI
  `TRA_LOI_TIN`, migration 0079. Rollback: `alembic downgrade 0078` (xóa bảng facebook_messages; Lead đã ghi vẫn giữ).

## Chia sẻ tay + gợi ý quảng cáo (12/12/2026)

- Bảng "Bài trên Facebook gần đây" có nút **Chép nội dung + link** để dán tay vào nhóm / trang cá nhân (Facebook khóa API nhóm,
  cá nhân; app không tự đăng giả lập).
- Mục **Quảng cáo Facebook (chỉ gợi ý)**: nút Gợi ý bài nên chạy quảng cáo (3 bài 30 ngày nhiều tương tác nhất) + kế hoạch gợi ý.
  App không gọi API quảng cáo, không chi tiền. Code: `app/facebook_share.py`.
