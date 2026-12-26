# Video ngắn Reels, TikTok, Shorts (11/12/2026)

Trang: menu **Ảnh › Video ngắn** (`/video-ngan?khach=`).
Code: `app/short_video.py`, `app/web/short_video_views.py`, bảng `short_videos` (migration 0077).

## Gọn lại 19/12/2026 (anh Tuấn chốt)
- **Bỏ hẳn "Dựng từ clip quay thật"**: không tạo mới, không sửa chữ / đoạn cắt, không dựng lại, không nhạc nền
  (đã gỡ `/video-ngan/tao`, `/nhac`, `/{id}/luu`, `/{id}/dung`, `/{id}/them-clip`). Mục cũ (kind `DUNG`) giữ nguyên dữ liệu:
  còn xem, duyệt, tải, đăng, đo lượt xem, hoặc Bỏ. Mục cũ còn đang chờ máy AI thì máy vẫn soạn + Z2 dựng nốt.
- **File video thành phẩm chỉ tải qua cổng tải lên cửa hàng 8025** (Wi-Fi cửa hàng, `docs/CONG-TAI-LEN-NOI-BO.md`), ô
  "🎬 Tải video thành phẩm" chọn mục #N. Trang app bỏ ô tải file và đường `/video-ngan/{id}/tai-len`; chỉ còn hướng dẫn
  kèm địa chỉ `LAN_UPLOAD_URL`. Bộ kịch bản cho Codex vẫn tải trên trang app.
- **Giao diện mới**: danh sách dạng lưới ảnh bìa dọc, 4 ô đếm theo bước (bấm để lọc), chip lọc; trang một video theo
  kiểu trang bài (tiến độ 5 bước, cột phải "Bước tiếp theo" chỉ một việc chính, điện thoại có thanh nút dính đáy).
- Quay lại: revert PR (không migration).

## Luồng cũ dựng từ clip (đã bỏ 19/12/2026, giữ để hiểu dữ liệu cũ)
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
   quá 2 ngày không tự gửi; nút "Gửi vào TikTok ngay". Bot Zalo nhắc Chủ mở TikTok đăng, rồi nhắn riêng **một tin chỉ có
   chữ mô tả TikTok** (bản riêng kênh TikTok, chưa có thì caption + hashtag) để nhấn giữ › Sao chép › dán. Nút
   "💬 Gửi caption TikTok qua Zalo" trên trang video nhắn lại chữ đó cho người bấm (cần mã chat Zalo ở Cài đặt › Tài khoản),
   dùng cả khi tải video về đăng tay. Chữ dài quá ~1.900 ký tự thì chia vài tin (26/12/2026).
4. Lượt mỗi giờ: gửi tối đa 3 video/lượt và 3 video/24 giờ mỗi khách (TikTok cho 5 video chờ), hỏi tình trạng
   (`status/fetch`) 7 ngày; đã đăng công khai thì ghi link `tiktok.com/@<tên>/video/<id>`. Lỗi tự thử 3 lần; TikTok
   báo FAILED thì không tự gửi lại. Bản thử không gửi.
5. Link trả về dùng chung với TikTok Shop: state bắt đầu bằng `v` là của kết nối video.

Quay lại: `alembic downgrade 0081` xóa bảng `tiktok_connections`.

## Tự đăng lên Zalo OA (14/12/2026)

Code: `app/video_zalo.py`, trang `/khach-hang/{id}/zalo-oa` (nhóm Uy tín › Zalo OA), bảng `zalo_oa_connections`
(migration 0083). Video thành **bài viết dạng video** trên trang OA (không lên mục Zalo Video).

Cần: OA đã xác thực + gói có OpenAPI (gói Tăng trưởng trở lên), ứng dụng developers.zalo.me RIÊNG cho app Marketing
(không dùng chung ứng dụng của app quản lý: refresh token OA dùng 1 lần, hai app sẽ giành nhau).

1. developers.zalo.me: xác thực tên miền app Marketing bằng **tệp HTML** (tên miền con chạy Cloudflare Tunnel không thêm
   TXT được): dán tên tệp + nội dung ở mục 2 trang Zalo OA, app tự phục vụ `/<tên tệp>.html`, rồi bấm Xác thực.
2. Official Account: Callback URL `https://<miền>/ket-noi/zalo/callback`, quyền Quản lý bài viết, liên kết OA.
3. Trang Zalo OA: ID ứng dụng + Khóa bí mật → Kết nối Zalo OA (OAuth v4 + PKCE) → chọn OA → Cho phép.
4. Video đã duyệt có tick kênh **Zalo OA**: lịch giống Facebook/YouTube; nút "Đăng lên Zalo OA ngay" chờ tối đa ~30
   giây. Các bước: tải video (≤50 MB, lớn hơn thì nén 720p) → Zalo xử lý → tạo bài (tiêu đề ≤150, mô tả ≤300, ảnh bìa
   là link công khai có chữ ký `/cong-khai/video-bia/{id}/{chữ ký}.jpg`) → lấy id + link bài ghi vào "Đã đăng".
   Chưa xong thì lượt mỗi giờ đi tiếp (theo dõi 3 ngày). Zalo từ chối video thì không tự đăng lại. Bản thử không đăng.

Quay lại: `alembic downgrade 0082` xóa bảng `zalo_oa_connections`.

## Tự lấy lượt xem TikTok + Zalo OA (14/12/2026)

`app/video_views.py` (lượt mỗi giờ, mỗi link ~1 lần/ngày, 60 ngày; nút "Lấy lượt xem ngay"):
- TikTok: link `tiktok.com/@tên/video/<id>` đọc `view_count` qua `POST /v2/video/query/` bằng kết nối TikTok (quyền
  `video.list`, thêm ở tab Sandbox rồi Kết nối TikTok lại). Thiếu quyền thì ghi lý do, không làm hỏng kết nối gửi video.
- Zalo OA: bài app tự đăng (có `zl_id`) đọc `total_view` ở `article/getdetail`. Link Zalo dán tay vẫn nhập tay.
Số lượt xem đi chung đường gửi ONE (dòng VID-<id>, video_views) như cũ.

## Dựng theo kịch bản bằng Codex trên Z2 (19/12/2026)

Code: `app/video_codex.py` (app), `scripts/dung_video_z2.py` (máy Codex, gọi từ `scripts/may_ai.py --may codex`),
cổng máy `/ai/video-dung/*`. Không migration: trạng thái nằm trong `short_videos.plan["kb"]`.

Thêm vào video thành phẩm. Cách còn lại để có video là tải file qua cổng tải lên cửa hàng 8025.

1. Trang video thành phẩm › khung **"🤖 Codex dựng theo kịch bản"**: tải file kịch bản (JSON / TXT / MD,
   ví dụ file JSON skill video-thanh-duc hoặc ChatGPT xuất ra) + ảnh, clip từng cảnh (Google Flow, quay thật) + nhạc.
   Tối đa 30 file, 300 MB/file, 800 MB cả bộ. Tên file được làm sạch (bỏ dấu, khoảng trắng).
   File lưu ở `media/kh*/video-ngan/kb-<id>/`.
2. Ghi chú cho Codex (không bắt buộc) → **Gửi Codex dựng**. Chỉ khách nội bộ (gói đăng nhập trên Z2).
3. Máy Codex hỏi việc 5 phút/lần, tải bộ file vào thư mục riêng `~/.dichvuseo-dung-video/dung-<id>-*/vao/`, chép font
   Be Vietnam Pro, chạy `codex exec --sandbox workspace-write` (chỉ ghi trong thư mục việc, không mạng), tối đa 30 phút
   (`SEO_CODEX_DUNG_TIMEOUT`). Codex viết lệnh ffmpeg / Python, ra `ra/video.mp4` + `ra/ghi-chu.txt`.
4. MP4 gửi về app → kiểm 9:16 / 16:9, ≤ ~3 phút, nén, ảnh bìa (như tải tay) → **Chờ duyệt** → máy AI soạn caption →
   duyệt → tự đăng các kênh đã tick.
5. Lỗi: thử lại 1 lần, lần 2 vẫn lỗi thì hiện lý do ở trang video; sửa bộ file rồi bấm **Gửi Codex dựng lại**.

### Thông số đầu ra (đúng theo code 19/12/2026)
| Mục | Giá trị |
|---|---|
| Khung hình | Dọc 1080×1920 (9:16); ngang 1920×1080 (16:9) chỉ khi kịch bản ghi rõ. App nhận nếu lệch tỉ lệ ≤ 6% |
| Hình | H.264 (libx264), yuv420p, 30 khung/giây, `+faststart` |
| Tiếng | AAC; app nén lại 128 kbps stereo. Giữ tiếng gốc clip, nhạc nền nhỏ dưới lời thoại |
| Độ dài | Nên 10–90 giây theo kịch bản; app nhận 3 giây – 190 giây |
| Chuyển cảnh | Mờ chéo ~0,3 giây; cảnh chỉ có ảnh thì zoom/pan chậm |
| Chữ | Be Vietnam Pro, chữ to có nền/viền; tránh đáy ~350 px và cột phải ~150 px (nút TikTok/Reels) |
| Logo | Chỉ file logo thật trong hồ sơ thương hiệu (`vao/_logo.*`), không vẽ lại |
| Khung cuối | 2–3 giây: tên cửa hàng, SĐT/Zalo + web lấy từ hồ sơ khách, câu kêu gọi |
| Giá | Không lên hình, trừ khi mục video tick "có giá" (khi đó chỉ Chủ duyệt) |
| File Codex gửi | `ra/video.mp4` 20 KB – 600 MB + `ra/ghi-chu.txt` 3–6 dòng; dựng tối đa 30 phút |
| App nén lại | libx264 CRF 22 (preset veryfast), cạnh dài ≤ 1920, ảnh bìa JPG ở giây 1 (rộng ≤ 720) |
| Lỗi | Thử lại 1 lần; quá 45 phút không báo thì giao lại |

Luật trong lệnh cho Codex: không tạo người / cảnh / giọng bằng AI, không tải gì từ Internet; logo CHỈ lấy file logo
thật trong hồ sơ thương hiệu (`vao/_logo.*`); SĐT / web khung cuối lấy từ hồ sơ khách (bỏ số khác trong kịch bản);
không đưa giá nếu video không đánh dấu "có giá".

Cài trên Z2 (máy thật, ngoài Docker), một lần: `sudo apt install -y ffmpeg python3-pil python3-opencv`.
Thiếu ffmpeg thì việc báo lỗi "Z2 (máy thật) chưa cài ffmpeg".

Lưu ý: trong lúc Codex dựng (đến 30 phút), máy Codex không nhận việc khác (viết bài, vẽ ảnh) cho tới khi xong.

Quay lại bản cũ: bỏ dòng `dung_video_z2.mot_luot(...)` trong `scripts/may_ai.py` (máy thôi nhận việc) hoặc revert PR;
không có migration. Xóa tay `media/kh*/video-ngan/kb-*` nếu cần.
