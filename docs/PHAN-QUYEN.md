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
