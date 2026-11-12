# Xưởng ảnh và Thư viện

Làm ảnh ngoài bài, theo từng khách. Ảnh duyệt hai lớp (nhóm rồi khách) một lần, xong vào **Thư viện** của khách
và dùng lại ở bài nào cũng được, không phải duyệt riêng ảnh nữa. Ghép bằng Pillow trên Z2, không tốn phí.

## Làm một phiếu ảnh (máy tự làm, anh chỉ duyệt)

Menu **Xưởng ảnh** → **Làm ảnh mới**: chọn khách, nguồn (sản phẩm / bài trên web, bài trong app, chủ đề tự do)
và **chỗ đăng**. Xong là máy tự làm:

1. **Chọn mẫu và cỡ theo chỗ đăng**: ảnh đại diện bài web 1200×630, ảnh sản phẩm web 1080×1080, banner web 1920×600,
   banner giữa trang 1200×400, bài Facebook/Zalo (vuông + dọc), Story/Reels 1080×1920, ảnh bìa Facebook/Zalo OA
   1640×624, Google Business 1200×900, ảnh bìa YouTube 1280×720. Cần cỡ khác thì gõ rộng × cao ở "Mẫu và kích thước"
   (mỗi cạnh 300–4000, cạnh dài không quá 5 lần cạnh ngắn).
2. **Tìm ảnh hợp trong Thư viện** (tư liệu gốc có câu mô tả trùng chủ đề) và **ghép thử ngay**. Sản phẩm thì không
   lấy ảnh món khác.
3. **AI trên Z2 soạn chữ** (mẫu có chữ): chọn mẫu, viết chữ lớn / chữ nhỏ / nhãn, chọn ảnh thật trong Thư viện hoặc
   nhờ Codex vẽ ảnh nền. Máy nào làm theo "Máy viết mặc định" của khách (Claude hoặc Codex, gói tháng, không tốn API).
   Chữ AI lỡ ghi giá / hứa phút mà khách cấm thì bị bỏ, giữ chữ cũ.
4. **Ảnh AI vẽ thì AI soát lại** (chữ lạ, máy móc méo, sai chủ đề). Không đạt thì **tự vẽ lại, tối đa 2 lượt**;
   Codex vẽ hỏng cũng tự thử lại 2 lượt. Vẫn hỏng thì phiếu ghi lỗi để anh quyết.
5. Trang phiếu tự tải lại khi máy đang làm. Tin Zalo n8n lúc 8:00 / 16:00 có thêm mục **Ảnh chờ anh duyệt**.

Trang phiếu: bên trái là ảnh lớn (bấm tên cỡ để xem từng cỡ) và nút duyệt; bên phải chỉ chỉnh khi cần:
**Ảnh** (tải lên, chọn Thư viện, AI vẽ), **Chữ trên ảnh** (chỉ hiện với mẫu có chữ), **Mẫu và kích thước**,
**Đổi chỗ đăng** (bấm là đổi cỡ, mẫu và ghép lại ngay). **AI làm lại** để AI soạn lại chữ hoặc vẽ lại, có ô dặn thêm.

Duyệt:
- **Khách nội bộ** (gói Nội bộ): một nút **Duyệt và đưa lên web** (phiếu thay / thêm ảnh trên web) hoặc
  **Duyệt, đưa vào Thư viện** (ảnh mạng xã hội). Ở danh sách phiếu tick nhiều phiếu rồi bấm cùng nút đó.
- **Khách ngoài**: **Nhóm duyệt** → **Tạo một link gửi khách duyệt** (gộp nhiều phiếu) hoặc **Ghi nhận khách đã duyệt**
  → **Thay ảnh lên web**.

Sửa chữ hay ảnh sau khi nhóm duyệt thì phiếu quay về Đang làm và phải ghép thử lại. Phiếu đã vào thư viện thì khóa;
muốn đổi thì bấm **Làm bản mới từ phiếu này** (ảnh cũ trong thư viện giữ nguyên).

Làm nhiều sản phẩm một lúc: sau khi tạo phiếu, ở trang Xưởng ảnh tick tất cả → **Ghép thử các phiếu đã chọn** →
xem nhanh → **Nhóm duyệt các phiếu đã chọn** → gửi một link.

## Sửa ảnh của sản phẩm và bài đang có trên web

**Làm ảnh mới** → nguồn **Sản phẩm trên web** hoặc **Bài viết trên web** → bấm **Xem và sửa ảnh** ở sản phẩm / bài.
Trang mở ra hiện mọi ảnh theo nhóm: **Ảnh đại diện**, **Ảnh album** (sản phẩm), **Ảnh trong mô tả / trong bài**,
kèm phiếu đã làm cho từng ảnh.

1. Bấm **Làm lại ảnh này**: app tải ảnh cũ về làm ảnh gốc, tạo phiếu với mẫu gợi ý (sản phẩm: **Chỉ logo**, vuông;
   ảnh đại diện bài: Mẹo, ngang). Mẫu **Chỉ logo** đặt ảnh lên nền trắng, đóng logo nhỏ ở góc, không có chữ.
2. Ghép thử, nhóm duyệt, khách duyệt như mọi phiếu.
3. Phiếu đã duyệt có nút **Thay ảnh lên web** (chỉ tài khoản Chủ): app tải ảnh mới lên thư viện WordPress rồi thay
   đúng chỗ đó, không đụng ảnh khác. Ảnh cũ vẫn nằm trong thư viện WordPress; bấm **Hoàn tác** để đặt lại.

**Thay bằng ảnh khác** (ở mỗi ảnh) và **Thêm ảnh** (ảnh đại diện khi đang trống; album sản phẩm thì luôn thêm được,
sau khi đã có ảnh đại diện): mở hộp chọn ảnh rộng gần cả màn hình, có 4 thẻ:
- **Chọn từ Thư viện** (tư liệu gốc và thành phẩm đã duyệt): lưới ảnh to, ô tìm (gõ không dấu cũng được), lọc
  **Của sản phẩm này** (ảnh từ phiếu của chính sản phẩm / bài, hoặc mang tên nó; mặc định khi có) / Tất cả / Tư liệu
  gốc / Thành phẩm, mỗi trang 24 ảnh. Ảnh trùng (cùng một file lưu nhiều lần) chỉ hiện 1, ghi "gộp n bản". Bấm ảnh để
  chọn (bấm đúp là tạo phiếu luôn). Lưới dùng ảnh thu nhỏ `/media/<id>/nho` (480px, làm một lần, để cạnh ảnh gốc).
  Bấm "Làm lại ảnh này" nhiều lần không còn lưu thêm bản trùng vào Thư viện.
- **Tải ảnh lên từ máy** (bấm hoặc kéo thả, xem trước ảnh): app ghép thử luôn.
- **Nhờ AI vẽ**: giao Codex trên Z2 vẽ ảnh không chữ (2–5 phút), vẽ xong tự ghép thử.
- **Chọn ảnh sau**: mở phiếu trống, chọn ảnh ở bước 4.

Phiếu dùng mẫu **Giữ nguyên ảnh** (ảnh đặt vừa khung nền trắng, không logo, không chữ; đổi mẫu khác ở bước 2 nếu muốn).
Vẫn duyệt 2 lớp (nhóm rồi khách) rồi mới có nút **Thay / Thêm ảnh lên web**. Hoàn tác phiếu thêm ảnh là gỡ ảnh mới ra
(ảnh vẫn nằm trong thư viện WordPress). Bài viết chỉ thêm được ảnh đại diện; chèn ảnh mới vào giữa bài thì sửa trong
wp-admin.

Cần: tài khoản WordPress trong "Kết nối web" có quyền quản lý cửa hàng (Quản trị viên hoặc Shop manager) để sửa ảnh
sản phẩm. Ai đó sửa sản phẩm / bài trên web giữa chừng thì app báo "ảnh cũ không còn", mở lại trang ảnh rồi làm lại.

## Thư viện

Menu **Thư viện**, chọn khách:

- **Ảnh thành phẩm**: ảnh đã duyệt. Sửa câu mô tả (chữ thay thế, sau này AI dùng để chọn ảnh cho bài), nhãn, ngày hết
  hạn (ảnh ưu đãi theo mùa). Không dùng nữa thì **Ngừng dùng**.
- **Tư liệu gốc**: ảnh chụp thật chưa chỉnh (tải lên nhiều ảnh một lần), chỉ dùng để làm ảnh trong Xưởng.

**Chọn nhiều ảnh**: tick ô vuông góc trên ảnh (giữ Shift để chọn cả dãy, hoặc "Chọn cả trang", mỗi lần tối đa 200 ảnh)
rồi bấm trên thanh thao tác: **Tải về (.zip)** (chỉ ảnh tải về được), **Ngừng dùng**, **Dùng lại** (khi đang hiện cả
ảnh ngừng dùng), **Xóa hẳn** (chỉ tài khoản Chủ, có hỏi lại, không hoàn tác). Xóa hẳn chỉ xóa ảnh không dùng ở đâu;
ảnh đang nằm trong bài, đã lên web, là ảnh gốc của phiếu hoặc đang chờ thay lên web thì chỉ chuyển Ngừng dùng và báo lý do.

Ảnh đăng kèm của bài (mục "Ảnh đăng kèm" trong bài) vẫn làm như cũ; bài được khách duyệt thì ảnh của bài cũng tự vào
Thư viện. Lúc cập nhật, các bài đã duyệt từ trước được chép ảnh sang Thư viện luôn.

## Làm ảnh đại diện hàng loạt

Ở tab **Bài trên web** của khách:

1. Tick các bài viết / sản phẩm cần ảnh (mỗi lô tối đa 20), hoặc bấm **Chọn tất cả bài thiếu ảnh đại diện**
   (lọc nhanh bằng nút "Chỉ bài thiếu ảnh đại diện").
2. Chọn nguồn ảnh:
   - **AI vẽ ảnh mới trên Z2**: bài chưa có ảnh đại diện thì phiếu Thêm, có rồi thì phiếu Thay. Codex trên Z2 vẽ lần
     lượt (mỗi lượt hỏi việc 2 ảnh), vẽ xong tự ghép thử. Hàng chờ AI chung tối đa 40 việc, đầy thì đợi bớt rồi làm lô sau.
   - **Làm lại ảnh đại diện đang có**: tải ảnh cũ về, ghép theo mẫu và ghép thử ngay (bài chưa có ảnh thì bỏ qua).
3. Chọn mẫu (để trống là tự chọn), dặn AI thêm nếu cần, bấm **Làm ảnh cho các bài đã tick**.

Bài đang có phiếu ảnh đại diện dở dang thì bỏ qua để không làm trùng. App chuyển sang trang Xưởng ảnh lọc theo lô,
có thanh tiến độ (chờ AI vẽ, đang vẽ, lỗi, chờ duyệt, đã lên web), tự tải lại mỗi 30 giây khi AI còn đang vẽ.

Dưới danh sách phiếu, tick nhiều phiếu rồi bấm lần lượt: **Nhóm duyệt** → **Tạo một link gửi khách duyệt** (hoặc
**Ghi nhận khách đã duyệt**, ghi rõ khách duyệt bằng cách nào) → **Thay ảnh lên web**. Lỡ tay thì **Hoàn tác ảnh trên
web**. Phiếu AI vẽ lỗi thì **Nhờ AI vẽ lại**. Phiếu nào không hợp bước đó thì app bỏ qua và ghi lý do, không dừng cả lô.
Các bước duyệt và thay lên web chỉ tài khoản Chủ làm được.

## Ảnh sản phẩm giữ đúng hàng thật (khóa sản phẩm)

AI không bao giờ vẽ lại sản phẩm. Phiếu làm từ sản phẩm luôn dùng ảnh chụp thật:

- **Tách nền ngay trên Z2**, miễn phí (rembg, mô hình isnet-general-use chạy CPU). Máy cắt sát sản phẩm, làm nét nhẹ
  và đặt bóng mềm để sản phẩm "đứng" trên nền. Bản tách lưu cạnh ảnh gốc (`<tên>-tach.png`), lần sau dùng lại.
- Lần tách nền đầu tiên máy tải mô hình (~180 MB) vào `/data/media/.mo-hinh`, mất thêm một lúc. Mỗi ảnh tách mất vài
  giây và chạy nền sau: phiếu hiện "Máy đang tách nền ảnh sản phẩm", xong tự ghép lại.
- Ảnh nền trắng (ảnh sản phẩm web thường vậy) vẫn tách được kể cả khi tắt mô hình (`SEO_CUTOUT=off` trong `.env`).
- Mẫu **Sản phẩm trên nền AI** (mặc định cho banner, ảnh bìa, story, YouTube từ sản phẩm): Codex chỉ vẽ phông nền
  trống, máy đặt sản phẩm thật lên trên rồi ghi chữ. Ảnh vuông từ sản phẩm dùng mẫu Chỉ logo trên nền trắng.
- AI soạn chữ không được đổi ảnh sản phẩm sang ảnh khác trong Thư viện. Khi soát, AI kiểm tra thêm sản phẩm có bị cắt
  cụt, méo hay sai màu không.

## Sửa ảnh trực tiếp (trình sửa ảnh)

Nút **Sửa ảnh** ở mỗi thẻ trong Thư viện, link **Sửa tay** dưới ảnh ghép của phiếu và **Sửa ảnh này** ở khung Ảnh của
phiếu mở trình sửa ảnh ngay trên trình duyệt (Fabric.js, miễn phí, để sẵn trong app, không gọi mạng ngoài):

- Thanh trên: chọn, kéo khung nhìn (hoặc giữ phím cách), phóng to, thu nhỏ, vừa màn hình, cắt, xoay 90°, lật ngang,
  căn giữa, hoàn tác (Ctrl+Z), làm lại (Ctrl+Y). Chọn một lớp thì xoay/lật lớp đó, không chọn gì thì cả ảnh.
- Cột trái: **Cắt ảnh** (tự do hoặc theo tỷ lệ chỗ đăng), **Văn bản** (font Be Vietnam Pro, màu thương hiệu, viền,
  nền chữ; chữ dài tự thu cho vừa khung), **Tẩy** (tô màu nền lên vết bẩn, chữ cũ), **Màu sắc** (sáng, tương phản,
  độ rực, trắng đen), **Layer** (ẩn/hiện, lên/xuống, xóa, thêm ảnh từ máy, thêm logo khách), **AI sửa ảnh**
  (tách nền và tự làm đẹp, chạy trên Z2, không tốn phí).
- Cột phải **Thuộc tính**: cỡ khung (gõ số hoặc chọn cỡ theo chỗ đăng), màu nền; khi chọn một lớp: rộng, cao, góc
  xoay, độ rõ, căn giữa, vừa khung, phủ kín.
- Thanh dưới: giữ **Ảnh gốc** để so, **Layer**, **Lịch sử** (bấm một bước để quay về bước đó, xem các bản đã lưu),
  **QC** (máy kiểm: khung nhỏ dưới 800 px, chữ tràn khung, chữ quá nhỏ, ảnh phóng to quá mức).

Lưu luôn thành **bản mới**, ảnh cũ giữ nguyên (bản mới nhớ sửa từ ảnh nào, sửa gì):

| Mở từ | Lưu xong |
|---|---|
| Ảnh gốc của phiếu đang làm | Phiếu dùng bản mới và ghép lại ngay |
| Ảnh ghép của phiếu đang làm | Phiếu chuyển sang mẫu Giữ nguyên ảnh đúng cỡ đó, dùng bản đã sửa |
| Ảnh thành phẩm trong Thư viện | Tạo phiếu mới (Giữ nguyên ảnh) để duyệt |
| Tư liệu gốc | Thêm bản mới vào Tư liệu gốc, hoặc bấm "Lưu và làm phiếu duyệt" |

Ảnh sửa tay có thể đã thêm chữ nên **không tải thẳng về đăng**: phải qua phiếu và được duyệt như mọi ảnh khác.
Muốn vẽ nền AI phía sau sản phẩm thì lưu ảnh rồi dùng mẫu "Sản phẩm trên nền AI" trong phiếu (Codex vẽ trên Z2).

## Cập nhật trên Z2

Dán **từng dòng một**:

```sh
cd ~/DICH-VU-SEO
git pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
curl -s http://127.0.0.1:8020/health
```

Thấy `{"ok":true}` là xong (lệnh `up` tự nâng database lên bản mới). Không cần sửa cron: máy Codex và Claude trên Z2
(scripts/may_ai.py) tự nhận thêm việc soạn chữ và soát ảnh của Xưởng ảnh, chỉ cần `git pull` là chạy bản mới ở lượt cron sau.

## Mẫu "Thông số sản phẩm" (09/11/2026)

Làm theo ảnh mẫu HP Laser 108w anh Tuấn gửi. Code: `app/image_specs.py`, icon Tabler (MIT) vẽ sẵn ở `app/icons`.

- Bố cục: logo khách | huy hiệu hãng + tên máy (chữ lớn) / dòng mô tả (chữ nhỏ); khẩu hiệu trên dải màu chính xiên
  (ô "Nhãn"); ảnh sản phẩm thật tự tách nền; tối đa 8 ô thông số có icon; chân trang màu 2 có tên web, 3 dịch vụ
  ngắn đầu trong hồ sơ thương hiệu, hotline và nút "Liên hệ tư vấn".
- Ô "Thông số" trong phiếu: mỗi dòng `giá trị | nhãn`, ví dụ `20 trang/phút | Tốc độ in A4`. Icon tự chọn theo nhãn.
  Lấy sản phẩm từ web thì máy tự điền từ thuộc tính WooCommerce và các dòng "Nhãn: giá trị" (hoặc bảng 2 cột) trong
  mô tả. Ô thông số cũng bị chặn ghi giá nếu khách cấm.
- Hãng: trống thì tự nhận từ tên sản phẩm (HP, Canon, Brother, Epson…).
- Cỡ: vuông và dọc (cột ô bên phải, phần dư một hàng dưới), story (sản phẩm trên, lưới 2 cột dưới), ngang / banner
  (sản phẩm trái, lưới ô phải). Phiếu đã có nền AI (từ mẫu Sản phẩm trên nền AI) thì dùng nền đó, làm nhạt đi.
- Cột mới `media_projects.specs`, `media_projects.maker` (migration 0019; tiếp theo down_revision "0019").
- Khối logo ngang (09/11/2026, migration 0020; tiếp theo down_revision "0020"): hồ sơ thương hiệu có "Tên in to cạnh
  logo" (`short_name`) và "Khẩu hiệu ngắn dưới tên" (`tagline`). Có tên thì máy tách biểu tượng khỏi logo (logo ngang
  hoặc đứng) rồi in tên to màu chính + //// khẩu hiệu ////; không có thì in nguyên logo. Logo JPG nền trắng tự thành
  nền trong suốt khi tải lên. "Logo hãng" (`maker_logos`): tải logo HP, Canon… một lần, in cạnh tên máy thay hình tròn.
- Máy trắng: quầng nền xám xanh sau sản phẩm + tăng tương phản nhẹ cho đỡ lóa.

## Bộ ảnh sản phẩm (đợt 1, 12/11/2026)

Xưởng ảnh → **Bộ ảnh sản phẩm** (`/xuong-anh/bo`): tìm sản phẩm trên web khách → **Làm bộ ảnh**.

- Mỗi sản phẩm có một **hồ sơ thông số** (`product_sets.py`, bảng `product_sheets`): nhãn, giá trị, nguồn (Web / Hãng / Nhập tay) và ô **Đã xác nhận**. Ảnh 03 in tối đa 8 dòng (như mẫu Thông số cũ) đã xác nhận đầu tiên; chưa xác nhận dòng nào thì chưa ghép ảnh 03.
- Bộ = các phiếu Xưởng ảnh cùng mã lô `BO-…`, mỗi phiếu một ô `set_slot`: 01 sản phẩm nền trắng (mẫu `ANH_SP`), 03 thông số (mẫu `THONG_SO`, nút liên hệ "Liên hệ tư vấn" hoặc "Yêu cầu báo giá"). Ô 02, 04, 05: xem mục đợt 2 dưới.
- Cỡ 1080 × 1080, ảnh ghép của bộ lưu PNG. Duyệt cả bộ rồi **Tải cả bộ**: zip gồm `png/` và `webp/` tên `<tên-file>-01-san-pham` … `-05-muc-tuong-thich`, ảnh tổng hợp `-tong-hop.jpg`, file nguồn `-nguon.json`.
- Chữ "Phí giao hàng…" trong khẩu hiệu thương hiệu không in lên ảnh thông số.

### Đợt 2: ảnh 02, 04, 05 (12/11/2026)

Cùng khung với ảnh 03 (đầu logo + tên máy, chân web + hotline + nút liên hệ), vẽ ở `app/image_set.py`. Nội dung nhập ở trang bộ ảnh, lưu trong `product_sheets.extra`, chép sang `media_projects.layout` (migration 0030). Ô chưa đủ tư liệu thật thì chưa tạo phiếu.

- **02 Ảnh giới thiệu** (`KHUNG_SP`, từ 12/11/2026 thay ô mặt sau): ảnh sản phẩm thật trong khung như mẫu Thông số (logo, logo hãng, tên máy, chân trang web/hotline/nút liên hệ), không có ô thông số. Tự làm ngay khi tạo bộ. Mẫu Kết nối (`KET_NOI`) đã bỏ, phiếu cũ vẫn mở được.
- **04 Chọn mua** (`CHON_MUA`): 3 khối Phù hợp với / Đặc điểm khi dùng / Lưu ý trước khi mua, mỗi khối tối đa 4 dòng. Lần đầu hiện gợi ý theo luật từ thông số đã xác nhận. Chặn "rẻ nhất", "tốt nhất", "tiết kiệm nhất", "số 1"…
- **05 Hộp mực** (`MUC`, bản gọn từ 13/11/2026): ảnh hộp mực thật lớn + tên mực + ghi chú ngắn; không so sánh chính hãng / tương thích, không bảng.
- Phiếu đã duyệt mà sửa nội dung: hồ sơ vẫn lưu, báo phải đưa phiếu về "Đang làm" rồi lưu lại để ghép bản mới.

### Đợt 3: đưa lên web, làm nhiều sản phẩm, tải cho Zalo (12/11/2026)

- **Đưa bộ ảnh lên trang sản phẩm** (chỉ tài khoản Chủ, sau khi duyệt cả bộ): tải từng ảnh lên thư viện WordPress dạng WebP, tên file chuẩn, alt "Tên máy - tên ảnh"; đặt ảnh 01 làm ảnh đại diện, 02–05 đầu album, ảnh cũ để sau (hoặc tick gỡ khỏi album). Lưu danh sách ảnh cũ trong `product_sheets.extra.web`; **Hoàn tác** đặt lại đúng danh sách cũ, nếu ai đó đã sửa ảnh trên web sau đó thì không đụng.
- **Làm nhiều sản phẩm một lượt**: ở trang Bộ ảnh sản phẩm tìm rồi tick nhiều sản phẩm (tối đa 20). Danh sách bộ có cột ảnh đã duyệt / đã ghép và nhãn "Đã lên web".
- **Tải bộ gửi Zalo**: zip ảnh JPG 1080 nhẹ, đúng tên, chỉ khi cả bộ đã duyệt.

### Bộ ảnh sản phẩm: mẫu cố định theo ô, Codex soạn ảnh 04

- Mỗi ô trong bộ giữ đúng mẫu (01 Ảnh sản phẩm, 02 Kết nối, 03 Thông số, 04 Chọn mua, 05 Mực). Phiếu lẻ không đổi được mẫu hay chỗ đăng; phiếu nào lỡ lệch mẫu thì lần lưu hồ sơ sau tự về đúng mẫu.
- Ảnh 03 chỉ in các dòng thông số đã tick "Đã xác nhận" (tối đa 8, như mẫu cũ).
- Ảnh 04: khi có thông số đã xác nhận mà ảnh 04 chưa có chữ, app tự giao **Codex trên Z2** soạn (việc `CHON_MUA` qua `/ai/anh/chu?may=codex`, luôn là Codex). Lệnh chỉ chứa thông số đã xác nhận; câu trả lời có "rẻ nhất/tốt nhất…" bị trả lại. Chữ vào hồ sơ, ảnh ghép lại nhưng vẫn chờ người duyệt. Nút "Nhờ Codex soạn lại" ở trang bộ ảnh.
