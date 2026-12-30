# Cổng tải lên trong cửa hàng (Wi-Fi nội bộ, cổng 8025)

Điện thoại đang bắt Wi-Fi cửa hàng tải ảnh, video thẳng vào Z2, không đi vòng Cloudflare: nhanh hơn nhiều với video
lớn, không tốn 4G. Ở ngoài cửa hàng vẫn dùng app như bình thường (marketing.quanlythanhduc.com › Thư viện › Tải ảnh,
video chụp thật).

## Cách hoạt động

- Dịch vụ `tai-len` trong `deploy/docker-compose.yml` chạy `app/upload_gate.py` (app riêng), mở cổng **8025** trên Z2.
- Chỉ có trang tải ảnh/video. Mọi trang khác của app không tồn tại ở cổng này.
- Chỉ nhận máy có địa chỉ mạng nội bộ (192.168.x.x, 10.x.x.x, 172.16–31.x.x). Yêu cầu đi qua Cloudflare hay proxy bị từ chối.
- Vì là `http` (không có HTTPS), điện thoại đăng nhập bằng **mã tải lên 8 số**, không bao giờ dùng mật khẩu app.
  Ai nghe lén Wi-Fi lấy được mã thì cũng chỉ tải được ảnh vào Thư viện khi đang ở trong mạng cửa hàng.
- Nhập sai mã 8 lần trong 15 phút thì máy đó bị khóa 15 phút (cả cổng: 40 lần).
- Điện thoại nhớ mã 30 ngày. Thu hồi mã thì điện thoại đó bị đẩy ra ngay.
- Tải từng phần 8 MB, giống hệt trang "Tải ảnh, video chụp thật" của app (ảnh vào Tư liệu gốc, video vào Video chụp thật,
  Z2 nén video bằng ffmpeg).

## Cài lần đầu trên Z2

1. Xem IP của Z2 trong mạng cửa hàng: `hostname -I` (lấy số dạng `192.168.x.x`).
   Nên đặt IP cố định cho Z2 trong modem (DHCP reservation) để địa chỉ không đổi.
2. Thêm vào `deploy/.env` (thay bằng IP thật):

   ```
   LAN_UPLOAD_URL=http://192.168.1.10:8025
   LAN_UPLOAD_BIND=192.168.1.10
   ```

   `LAN_UPLOAD_BIND` để cổng 8025 chỉ mở trên card mạng cửa hàng. Bỏ trống thì mở trên mọi card mạng (app vẫn tự chặn máy ngoài).
3. Cập nhật Z2 như mọi lần: `cd ~/DICH-VU-SEO && git fetch && scripts/len-z2.sh <commit> that`.
4. Kiểm tra trên Z2: `curl -s http://192.168.1.10:8025/health` phải ra `{"ok":true}`.

### Tường lửa

- Docker tự mở cổng đã khai báo, thường **không cần** thêm luật `ufw`.
- **Không** mở/chuyển tiếp (port forward) cổng 8025 trên modem ra Internet.
- Nếu điện thoại không vào được dù cùng Wi-Fi: kiểm tra modem có bật "AP isolation / cách ly máy khách" cho mạng Wi-Fi
  khách không (phải tắt cho mạng Wi-Fi nhân viên dùng), và Z2 với Wi-Fi có cùng dải `192.168.x.x` không.

## Dùng hằng ngày

1. Chủ vào app › menu tài khoản › **Cổng tải lên cửa hàng** › Tạo mã: đặt tên (vd "Điện thoại thợ Hùng"), chọn người
   đứng tên và khách (Thành Đức). Mã 8 số chỉ hiện một lần.
2. Trên điện thoại (đang bắt Wi-Fi cửa hàng) mở `http://<IP Z2>:8025`, nhập mã, rồi lưu trang ra màn hình chính cho tiện.
3. Chọn ảnh/video, bấm thẻ, ghi mô tả, bấm Tải lên.
4. Video thành phẩm (CapCut, Google Flow) cho mục Video ngắn: mở ô **🎬 Tải video thành phẩm** ở cuối trang, chọn
   đúng mục "#N · tên video", chọn file MP4/MOV. Z2 nhận từng phần 2 MB (mất mạng thì chọn lại đúng file, tải tiếp),
   rồi kiểm + nén như tải trong app; xem và duyệt ở app › Video ngắn › #N. Chỉ hiện mục của khách gắn với mã, còn sửa
   được (chưa đăng, chưa bỏ). Dùng khi tải qua Cloudflare hay đứt "Mất kết nối" (19/12/2026).
5. Mất điện thoại, nghỉ việc: Thu hồi mã đó.

## Script đẩy video từ máy dựng (D:\video-kit, 30/12/2026)

Máy Windows dựng video xong, chạy **một lệnh** là file MP4 vào đúng mục VID-<id>, không cần mở trình duyệt. Chỉ chạy
trong mạng cửa hàng (anh Tuấn chốt "chỉ LAN"): đường này chỉ có ở cổng 8025, đi qua Cloudflare là bị chặn.

Cài một lần:

1. Trên Z2 tạo khóa: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`, dán vào `deploy/.env`:
   `VIDEO_PUSH_TOKEN=<khóa>` (khách nhận video: `VIDEO_PUSH_CLIENT=KH001`, mặc định đã là KH001). Rồi chạy lại
   `docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d tai-len`.
2. Chép `tools/day-video.ps1` vào `D:\video-kit\`. Cạnh nó tạo file `day-video.env`:
   ```
   VIDEO_PUSH_TOKEN=<khóa ở bước 1>
   VIDEO_PUSH_URL=http://192.168.10.200:8025
   ```

Dùng: đặt tên file có mã mục, ví dụ `out\VID-12_l6370.mp4`, rồi trong `D:\video-kit` chạy
`powershell -ExecutionPolicy Bypass -File day-video.ps1` (đẩy mọi file mới trong `out\`) hoặc thêm tên một file.

- Script hỏi Z2 mục còn nhận file không, gửi từng phần 2 MB, đứt mạng thì tự thử lại; chạy lại script là tải tiếp
  chỗ đã dừng. Chờ Z2 kiểm + nén xong mới báo "xong".
- Video chỉ về **Chờ duyệt**, không bao giờ tự duyệt, tự đăng. Mục đã đăng hoặc đã bỏ thì không nhận.
- File gốc giữ nguyên ở `out\`; file đã đẩy ghi vào `out\da-day.txt` (xóa dòng đó nếu muốn đẩy lại).
- Sai khóa 8 lần trong 15 phút thì khóa 15 phút (chung bộ đếm với mã 8 số). Lộ khóa: đổi `VIDEO_PUSH_TOKEN` trên Z2
  rồi chạy lại lệnh ở bước 1. Để trống là tắt hẳn.
