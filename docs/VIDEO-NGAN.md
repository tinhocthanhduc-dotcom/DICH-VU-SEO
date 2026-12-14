# Video ngắn Reels, TikTok, Shorts (11/12/2026)

Trang: menu **Ảnh › Video ngắn** (`/video-ngan?khach=`), hoặc nút "Làm video ngắn" ở Thư viện › Video chụp thật.
Code: `app/short_video.py`, `app/web/short_video_views.py`, bảng `short_videos` (migration 0077).

## Luồng
1. Chọn 1–6 clip quay thật đã nén xong trong Thư viện, theo thứ tự muốn phát. Ghi "Ý chính" nếu muốn (có giá thì ghi ở đây).
2. Máy AI trên Z2 (việc `VIDEO_NGAN`, cổng `/ai/video-ngan/viec`, `may_ai.viec_video_ngan`) xem 1 khung hình mỗi clip, soạn:
   tiêu đề 3 giây đầu, chữ trên từng clip, câu kêu gọi khung cuối, caption, hashtag. Chỉ điền ô còn trống.
3. Xong là Z2 tự dựng bằng ffmpeg (luồng nền trong web, như nén video): 1080×1920, 30 khung/giây, H.264 + AAC.
   Clip quay ngang đặt giữa trên nền chính nó phóng to làm mờ. Chữ vẽ bằng Pillow (Be Vietnam Pro) rồi đè lên.
   Khung cuối 2,5 giây: nền màu 2 của thương hiệu, logo, tên, câu kêu gọi (màu 1), số điện thoại khách, website.
4. Dựng xong → Chờ duyệt. Chủ hoặc Người duyệt bấm Duyệt (video có giá: chỉ Chủ). Sửa chữ / đoạn cắt sau khi duyệt thì phải
   dựng lại và duyệt lại; sửa caption chỉ phải duyệt lại.
5. Tải về, đăng tay. Bấm "Đã đăng" dán link (TikTok, Facebook Reels, Instagram, YouTube Shorts, Zalo), ghi lượt xem sau 3 và 7 ngày.

## Tự đăng Facebook (14/12/2026, `app/video_facebook.py`)
- Dùng kết nối Facebook Page sẵn có, không cần quyền Meta mới (Reels Publishing API cần pages_show_list,
  pages_read_engagement, pages_manage_posts).
- Tick kênh "Facebook Reels" hoặc "Facebook (video)" ở trang video. Duyệt xong: có "Ngày dự kiến đăng" thì đăng lúc giờ
  đăng Facebook của khách (mặc định 19:30, trang Đội AI) ngày đó, lượt mỗi giờ `/n8n/dong-bo-erp` đăng nên lệch tối đa
  1 giờ; không có ngày thì đăng ngay khi duyệt. Ngày dự kiến qua quá 2 ngày thì không tự đăng.
- Reels: video dọc 9:16, 3–90 giây → `/{page}/video_reels` start → `rupload.facebook.com` → finish PUBLISHED. Video ngang
  hoặc dài hơn 90 giây → video thường `graph-video.facebook.com/{page}/videos`.
- App tự ghi link vào "Đã đăng ở đâu" (người đăng "Tự đăng (app)"), trạng thái Đã đăng, lượt xem tự lấy như trước.
  Lượt giờ sau kiểm `/{video}?fields=status`: Facebook báo lỗi xử lý thì gỡ link, về Đã duyệt, ghi lý do.
- Khóa chống trùng `video:{id}:FACEBOOK` (bảng actions). Lỗi tự thử tối đa 3 lần; nút "Đăng lên Facebook ngay"
  (Chủ / Người duyệt) đăng bất kỳ video đã duyệt chưa có link Facebook. Bản thử (staging) không ghi lên Facebook.

## Luật
- Máy không tự đoán giá: "Ý chính" không có giá mà máy ghi giá thì app bỏ câu trả lời (tối đa 3 lượt rồi báo lỗi).
- Vùng chữ tránh đáy ~350px và cột phải (nút của TikTok / Reels).
- Nhạc nền: Chủ tải file nhạc miễn phí bản quyền lên (`media/_nhac/`). Đăng TikTok nên chọn "Không nhạc" rồi thêm nhạc trong app.
- File video ngắn chỉ trên Z2 (`media/kh*/video-ngan/`), không sao lưu Drive (dựng lại được). Nhạc nền có sao lưu.

## Quay lại bản cũ
`alembic downgrade 0076` xóa bảng `short_videos`. Xóa tay thư mục `media/kh*/video-ngan` nếu cần.

## Tự đăng YouTube Shorts (14/12/2026)

Code: `app/video_youtube.py`, trang `/khach-hang/{id}/youtube` (nhóm Uy tín › YouTube), bảng `youtube_connections` (migration 0081).

1. Cloud Console (dự án của khách, dùng chung được dự án Google Business): bật **YouTube Data API v3**; OAuth consent screen
   External + **Publish app**; OAuth client loại Web application, thêm redirect `https://<miền>/ket-noi/youtube/callback`.
2. Trang YouTube: dán Client ID + Secret (hoặc bấm "Dùng chung Client ID của Google Business") → Kết nối YouTube → đăng
   nhập tài khoản quản lý kênh (kênh thương hiệu thì chọn đúng kênh) → tick đủ quyền.
3. Video đã duyệt có tick kênh **YouTube Shorts** tự tải lên: có ngày dự kiến thì đăng lúc giờ đăng của khách (giờ đăng
   Facebook, mặc định 19:30), không ngày thì ngay khi duyệt; quá 2 ngày không tự đăng. Nút "Đăng lên YouTube ngay".
4. Video dọc 9:16 ≤ 3 phút: tiêu đề thêm `#Shorts`, link `youtube.com/shorts/{id}`. Chế độ mặc định Công khai, đổi được
   (Không công khai / Riêng tư) ở trang YouTube.
5. Lượt mỗi giờ: đăng tối đa 3 video/lượt, kiểm video đang xử lý; YouTube từ chối thì gỡ link, không tự tải lại.
   Lỗi (hết lượt…) tự thử 3 lần. Bản thử không tải lên YouTube.
6. Lượt xem: có `YOUTUBE_API_KEY` thì dùng khóa, không thì đọc bằng chính kết nối kênh.

Hạn mức mặc định: 100 video tải lên/ngày/dự án, miễn phí.

## Gửi vào hộp thư TikTok (14/12/2026)

Code: `app/video_tiktok.py`, trang `/khach-hang/{id}/tiktok` (nhóm Uy tín › TikTok), bảng `tiktok_connections` (migration 0082).

TikTok chỉ cho đăng thẳng công khai khi app qua audit và không duyệt app nội bộ đăng lên tài khoản của mình, nên app
dùng **Upload** (quyền `video.upload`): đẩy video vào hộp thư TikTok, chủ tài khoản mở TikTok › Hộp thư › Thông báo hệ
thống, thêm nhạc rồi bấm Đăng.

1. developers.tiktok.com: app (loại Other), tab **Sandbox**: thêm Login Kit + Content Posting API (không bật Direct Post),
   quyền `user.info.basic` + `video.upload`, Redirect URI `https://<miền>/ket-noi/tiktok/callback`, Target users = tài
   khoản TikTok đăng video. Không cần gửi xét.
2. Trang TikTok: dán Client key + Client secret (bộ của Sandbox) → Kết nối TikTok → Đồng ý. Nhập Tên TikTok (sau @) để
   app tự ghi link khi đã đăng.
3. Video đã duyệt có tick kênh **TikTok**: có ngày dự kiến thì gửi lúc giờ đăng của khách, không ngày thì ngay khi duyệt;
   quá 2 ngày không tự gửi; nút "Gửi vào TikTok ngay". Zalo nhắc Chủ mở TikTok đăng.
4. Lượt mỗi giờ: gửi tối đa 3 video/lượt và 3 video/24 giờ mỗi khách (TikTok cho 5 video chờ), hỏi tình trạng
   (`status/fetch`) 7 ngày; đã đăng công khai thì ghi link `tiktok.com/@<tên>/video/<id>`. Lỗi tự thử 3 lần; TikTok
   báo FAILED thì không tự gửi lại. Bản thử không gửi.
5. Link trả về dùng chung với TikTok Shop: state bắt đầu bằng `v` là của kết nối video.

Quay lại: `alembic downgrade 0081` xóa bảng `tiktok_connections`.
