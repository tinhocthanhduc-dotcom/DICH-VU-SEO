# Phân quyền: ai được duyệt gì

Mục đích: việc lặp lại hằng ngày không phải chờ một mình Chủ. Quy tắc dự án vẫn giữ: mọi bài đăng đều có **người** duyệt.

| Vai | Làm được | Không làm được |
|---|---|---|
| **Chủ** | Mọi việc | |
| **Người duyệt** | Duyệt và đăng bài viết, bài sửa, ảnh thường (Xưởng ảnh), thay ảnh trên web, chèn link nội bộ, hoàn tác các việc đó, quét cơ hội; chỉ với khách mình được giao | Việc có giá, bảo hành, thông số sản phẩm, bài giới thiệu sản phẩm, ảnh Thông số; kế hoạch và ngân sách chiến dịch; tin sàn; kết nối web; khóa AI, chi phí AI, lãi; cài đặt Đội AI; tài khoản; xóa hẳn ảnh |
| **Nhân viên** | Soạn và sửa nháp, ghi khách hỏi, hoãn / bỏ phiếu, ghi đã đăng tay | Duyệt |

Ranh giới "rủi ro thấp" dùng chung một luật với tự đăng (`app/autopublish_policy.py: never_reason`): việc nào máy không
bao giờ được tự đăng thì Người duyệt cũng không duyệt được, màn hình ghi "Chờ Chủ duyệt" kèm lý do.

## Cách giao quyền (Chủ làm)

1. **Tài khoản** → tạo tài khoản, chọn vai; hoặc bấm **Cho quyền duyệt** / **Thu quyền duyệt** ở dòng người đó.
2. Trang khách hàng → **Người phụ trách** → giao khách cho người đó. Chưa giao thì người đó không thấy khách.

Mỗi lần duyệt ghi tên người bấm vào lịch sử bài / phiếu; đổi vai ghi vào nhật ký (`user.role`).
Code: `app/permissions.py`, test `tests/test_phan_quyen.py`, migration 0055.

## Zalo nhắc việc đúng người (cài một lần trong app)

Trước: token bot và mã chat dán trong từng workflow n8n, tin chỉ về một mình Chủ.
Giờ: **Tài khoản → Zalo nhắc việc** nhập token bot một lần (lưu mã hóa, chỉ hiện 4 ký tự cuối); bảng Người làm có ô
**Mã chat Zalo** cho từng người (người đó nhắn bot một lần, rồi xem mã chat ở quanlythanhduc.com/zalo/tin-nhan).

- 8:00 và 16:00: Người duyệt nhận các bài mình tự duyệt được; Chủ nhận phần còn lại, cảnh báo, và một dòng
  "N bài đã nhắn Người duyệt lo".
- Tin lập lịch Thứ 2, lỗi đồng bộ app quản lý, cảnh báo máy AI, tin hệ thống (hộp thư ra): app nhắn Chủ. Hộp thư ra được gửi đi nhờ lượt đồng bộ mỗi giờ và lượt nhắc 8:00/16:00, nên **không cần nhập workflow n8n "hộp thư ra"**.
- n8n vẫn hẹn giờ như cũ. Khi app đã nhắn được thì cổng trả `co_tin: false` nên workflow cũ không nhắn trùng,
  **không cần nhập lại workflow**. App nhắn lỗi (hoặc gỡ token) thì tự quay về để n8n nhắn như trước.
- Bản thử không bao giờ nhắn. Code: `app/zalo.py`, migration 0056.

Hướng dẫn việc mỗi ngày / mỗi tuần cho từng vai: trang **Hướng dẫn** trong app (`/huong-dan`). Thẻ trong trang khách bày theo vai, phần ít dùng nằm trong "Thêm".
