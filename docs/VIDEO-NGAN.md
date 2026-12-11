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

## Luật
- Máy không tự đoán giá: "Ý chính" không có giá mà máy ghi giá thì app bỏ câu trả lời (tối đa 3 lượt rồi báo lỗi).
- Vùng chữ tránh đáy ~350px và cột phải (nút của TikTok / Reels).
- Nhạc nền: Chủ tải file nhạc miễn phí bản quyền lên (`media/_nhac/`). Đăng TikTok nên chọn "Không nhạc" rồi thêm nhạc trong app.
- File video ngắn chỉ trên Z2 (`media/kh*/video-ngan/`), không sao lưu Drive (dựng lại được). Nhạc nền có sao lưu.

## Quay lại bản cũ
`alembic downgrade 0076` xóa bảng `short_videos`. Xóa tay thư mục `media/kh*/video-ngan` nếu cần.
