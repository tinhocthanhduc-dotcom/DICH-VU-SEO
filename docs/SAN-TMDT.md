# Sàn TMĐT chỉ đọc: Shopee, TikTok Shop (11/12/2026)

Mục đích: biết đơn nào đến từ sàn để báo cáo nguồn khách đủ kênh. **Chỉ đọc**, app không ghi gì lên sàn.

Trang: Bán hàng → khách → **Shopee · TikTok** (`/khach-hang/{id}/san`). Code: `app/marketplace.py`,
`app/web/marketplace_views.py`, migration `0078` (bảng `marketplace_connections`, `marketplace_products`).

## Hai đường vào
1. **Tải file đơn** xuất từ Kênh Người Bán Shopee (`.xlsx`) / TikTok Seller Center (`.csv`/`.xlsx`). Dùng ngay, không cần
   sàn duyệt. Đọc cột theo tên (Việt/Anh), gom nhiều dòng sản phẩm về một đơn, tiền đơn lấy theo cột tổng (không cộng lặp).
2. **API mỗi giờ** (đi nhờ `/n8n/dong-bo-erp`), khi sàn đã duyệt app nhà bán tự làm:
   - Shopee Open Platform v2, app *Seller In House System*. Ký HMAC-SHA256 `partner_id+path+timestamp(+access_token+shop_id)`.
     Mã sống 4 giờ (làm mới một lần dùng), ủy quyền 365 ngày. Đọc `order/get_order_list` (15 ngày/lần) + `get_order_detail`,
     `product/get_item_list` + `get_item_base_info`.
   - TikTok Shop API 202309, app *Custom service* của *Seller in-house developer*. Link ủy quyền
     `services.tiktokshop.com/open/authorize?service_id=`. Đọc `order/202309/orders/search`, `product/202309/products/search`.
   - Redirect: `https://marketing.quanlythanhduc.com/ket-noi/<shopee|tiktok>/callback`.
   - Bản thử (staging) không chạy đọc mỗi giờ: mã làm mới Shopee dùng một lần, chạy hai nơi sẽ hỏng.

## Ghi đơn
- Vào `erp_orders`: `ext_id` = `SP-<mã>` / `TT-<mã>`, `source_system` = `SHOPEE`/`TIKTOK`, `source` cùng tên, `web_order_ref` = mã
  đơn sàn. Quy thuộc mức C (chỉ biết kênh).
- Trạng thái: hủy → `HUY`; chưa thanh toán → `CHUA_CHOT` (không tính); trả hàng → `HOAN` (hoàn toàn bộ); còn lại `XAC_NHAN`.
- Không đếm đôi: đơn ERP / nhập tay mang cùng mã đơn sàn (`web_order_ref`, không phân biệt hoa thường, bỏ dấu cách) thì
  đơn ERP thắng, bản sao sàn bị xóa (`orders.drop_market_twin`) hoặc không được tạo.
- Không lưu tên/SĐT/địa chỉ người mua; mã người mua chỉ băm (`customer_hash`).

## Sản phẩm sàn
Ghép với sản phẩm app quản lý theo SKU sàn = mã hàng (`TD-0045`, so không dấu gạch). Báo lệch giá (giá ERP gồm VAT) và tồn
sàn > tồn kho. Sản phẩm không còn trên sàn thì bỏ khỏi danh sách (bản sao).

## Rollback
`alembic downgrade 0077`. Đơn sàn đã vào `erp_orders` vẫn còn; muốn bỏ: xóa dòng `source_system in ('SHOPEE','TIKTOK')`.
