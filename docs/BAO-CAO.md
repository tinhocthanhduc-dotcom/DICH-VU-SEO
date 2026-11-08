# Báo cáo tháng: kết nối Search Console và GA4

Miễn phí. Làm phần A một lần, phần B cho mỗi khách.

## A. Tạo khóa tài khoản dịch vụ Google (một lần)

1. Vào https://console.cloud.google.com/ (đăng nhập Gmail của mình), tạo dự án mới tên `dich-vu-seo`.
2. **API và dịch vụ → Thư viện**: tìm và bấm **Bật** cho hai API:
   - Google Search Console API
   - Google Analytics Data API
3. **IAM và quản trị → Tài khoản dịch vụ → Tạo tài khoản dịch vụ**: tên `bao-cao`, bấm Xong (không cần cấp vai trò).
4. Bấm vào tài khoản vừa tạo → tab **Khóa** → **Thêm khóa → Tạo khóa mới → JSON**. Máy tải về một tệp `.json`.
5. Trong app: menu **Cài đặt Google** → chọn tệp `.json` → **Lưu khóa**. App hiện email dạng
   `bao-cao@dich-vu-seo.iam.gserviceaccount.com`, chép email này để dùng ở phần B. Xóa tệp `.json` trên máy sau khi tải lên.

## B. Mỗi web khách

1. **Search Console** (https://search.google.com/search-console) → chọn web → **Cài đặt → Người dùng và quyền →
   Thêm người dùng**: dán email ở trên, quyền **Bị hạn chế**.
2. **GA4** (https://analytics.google.com) → **Quản trị → Quản lý quyền truy cập thuộc tính → +  Thêm người dùng**:
   dán email, vai trò **Người xem**, bỏ tick gửi email thông báo.
   Mã thuộc tính (dãy số) xem ở **Quản trị → Chi tiết thuộc tính**.
3. Trong app: khách → tab **Báo cáo** → mở **Nguồn số liệu của khách**:
   - Search Console: web xác minh theo tên miền thì ghi `sc-domain:tenmien.vn`, theo đường dẫn thì ghi `https://tenmien.vn/`
     (trang Cài đặt Google → **Thử kết nối** liệt kê đúng tên).
   - Mã thuộc tính GA4.
4. Bấm **Lấy số liệu tháng này**. Báo lỗi "chưa được cấp quyền" thì kiểm tra lại bước 1, 2 (quyền có thể mất vài phút).

## Lượt liên hệ (cuộc gọi, Zalo, form)

Ô "lượt liên hệ" là tổng **sự kiện chính** (key event) trong GA4. Web chưa đo bấm gọi / bấm Zalo thì ô này bằng 0.
Cách đo: tạo sự kiện trong GA4 (Quản trị → Sự kiện → Tạo sự kiện) từ `click` có `link_url` chứa `tel:` hoặc `zalo.me`,
rồi đánh dấu là sự kiện chính. Cần nhờ thì báo nhóm làm giúp.

## Ghi chú

- Search Console chậm khoảng 2 ngày. Tháng đang chạy tính tới 2 ngày trước và so với cùng số ngày tháng trước.
- Từ ngày 1–5 mở tab Báo cáo sẽ mặc định xem tháng trước.
- Từ khóa theo dõi là từ khóa có trạng thái **Đã chọn** trong tab Từ khóa.
- Bấm Lấy lại số liệu ghi đè số cũ, giữ nhận xét và link khách.
