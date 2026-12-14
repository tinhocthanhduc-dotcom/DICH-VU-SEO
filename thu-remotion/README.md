# Bản thử Remotion (việc #8) — KHÔNG gộp vào app chính

Mẫu video bán hàng dọc 9:16: ghép clip, mờ chéo 0,3 giây, nền mờ khi quay ngang, câu móc 3 giây đầu,
phụ đề hiện dần từng chữ, logo, thẻ tên máy + giá, cảnh cuối Zalo + web. Đổi dữ liệu = sửa file `props/*.json`.

```bash
npm ci
# đặt clip vào public/clips/1.mp4 ... 5.mp4
node render.mjs props/hp108w.json ra/video.mp4      # CHROME=... nếu không muốn Remotion tự tải trình duyệt
npx remotion studio                                  # xem và chỉnh trực tiếp trên trình duyệt
```

Giấy phép: Thành Đức >3 người nên dùng thật (dựng tự động trên Z2) cần gói "Remotion for Automators"
(tối thiểu 100 USD/tháng). Bản thử này nằm trong điều khoản "đánh giá trước khi dùng thương mại".
