# Marketing (repo DICH-VU-SEO)

App quản lý dịch vụ marketing thuê ngoài: nhiều khách hàng, mỗi khách có hồ sơ thương hiệu, từ khóa, lịch nội dung,
bài viết AI có người duyệt, ảnh/video và báo cáo tháng. Chạy trên máy chủ Z2 tại https://marketing.quanlythanhduc.com.

Bản đề xuất kiến trúc và lộ trình: https://claude.ai/artifact/1MsWuSh2zNyZ9xEyKyjEZy

## Đã có (giai đoạn 0)

- Đăng nhập, ba vai trò: **Chủ** (mọi việc), **Người duyệt** (duyệt việc rủi ro thấp của khách được giao) và **Nhân viên** (soạn, không duyệt). Xem `docs/PHAN-QUYEN.md`.
- Danh sách khách hàng: mã KH tự cấp, gói dịch vụ, phí tháng, hợp đồng, tìm không dấu.
- Hồ sơ thương hiệu từng khách: dịch vụ, khu vực, giọng văn, điểm mạnh, điều không được viết, màu, font, logo;
  tự ghép thành đoạn tóm tắt để dán cho AI khi viết bài.
- Nhật ký thao tác, mã chống giả mạo form, khóa tài khoản là đăng xuất ngay.
- Thành Đức là khách số 1 (`scripts/tao_khach_thanh_duc.py`) để chạy thử quy trình.

- **Thẻ hiển thị** (Cài đặt › Thẻ hiển thị của từng khách): xem lượt người mở từng thẻ trong 30 ngày và bỏ tick để ẩn thẻ
  chưa dùng khỏi menu. Chỉ ẩn lối vào: dữ liệu, việc máy và link cũ giữ nguyên, tick lại là hiện. Chỉ Chủ lưu được.
  Code: `app/tab_views.py`, `app/web/nav.py`.
- **Một hàng chờ ở trang Điều hành**: "Cần anh quyết" chia ba làn theo rủi ro (Duyệt nhanh được có nút **Duyệt cả nhóm**,
  Chỉ Chủ quyết, Cần mở ra xem); các nhóm việc tồn của màn Dọn 15 phút nằm ngay bên dưới. Link `/dieu-hanh/don-15-phut` cũ
  chuyển về Điều hành. Code: `app/ops_center.py` (`lanes`, `bulk_approve`), `app/don_dep.py`.
- **Thẻ gộp**: thẻ cùng một việc hiện thành một thẻ trên menu, mở ra có hàng "phần" để chuyển trang: Lịch (theo tháng, đa
  kênh), Web (bài trên web, điểm SEO, liên kết nội bộ), Sản phẩm (trên web, từ ảnh, giới thiệu), Kênh (Google Business,
  Facebook, YouTube, TikTok, Zalo OA). Trang và đường dẫn cũ giữ nguyên. Khai báo ở `MERGED` trong `app/web/nav.py`.

## Nội dung (giai đoạn 1)

- **Từ khóa**: lấy gợi ý miễn phí từ ô tìm kiếm Google theo từ gốc × khu vực của khách, thêm tay, chọn/bỏ qua,
  tick nhiều dòng để đưa thành bài trong lịch.
- **Lịch nội dung** theo tháng, mỗi bài một kênh (web, Facebook, Zalo OA, Google Business).
- **Viết bài tự động**: bài mới tự vào hàng chờ; máy trên Z2 viết theo hồ sơ thương hiệu rồi gửi về ở dạng Có nháp.
  Chọn máy theo khách (mặc định) hoặc từng bài: **Codex trên Z2** (gói ChatGPT) hoặc **Claude trên Z2** (gói Claude),
  không tốn API. Bài khách yêu cầu sửa thì máy nhận kèm góp ý và bản cũ. Kiểm tra nhanh: độ dài, từ khóa, lỡ ghi giá,
  hứa số phút. Cài: `docs/MAY-VIET-BAI.md`.
- **Duyệt hai lớp**: Chủ duyệt (Nhóm duyệt), rồi khách duyệt qua link không cần tài khoản, hoặc Chủ ghi nhận khách
  đã duyệt qua Zalo (bắt buộc ghi rõ). Sửa bài sau khi duyệt thì phải đưa về nháp, link cũ hết hiệu lực.
- **Lên web**: chỉ bài Đã duyệt mới lên WordPress của khách. Bấm **Đăng lên web**: tới ngày đăng trong lịch thì đăng
  ngay, chưa tới thì hẹn ngày (WordPress tự đăng lúc 8:00). Bài hẹn ngày đã lên công khai thì lần lấy lại "Bài trên web"
  tự chuyển Đã đăng, không cần bấm. Mật khẩu ứng dụng WordPress lưu mã hóa.
- **Khách nội bộ** (gói Nội bộ, vd. Thành Đức): Chủ vừa là nhóm vừa là khách nên chỉ một nút **Duyệt và đăng** thay cho
  Nhóm duyệt + Khách duyệt + Đăng. Khách ngoài vẫn đủ hai lớp.
- Máy viết xong bài web chưa có ảnh (khách bật Tự viết) thì tự nhờ Codex vẽ ảnh đại diện mẫu Mẹo, cỡ ngang.

## Ảnh (giai đoạn 2)

- **4 mẫu**: Sản phẩm, Trước và sau, Mẹo / bài viết, Ưu đãi / thông báo; **3 cỡ**: vuông 1080×1080, dọc 1080×1350,
  ngang 1200×630. Ghép bằng Pillow trên Z2, font Be Vietnam Pro (đủ dấu tiếng Việt), màu + logo + hotline theo hồ sơ
  từng khách. Chữ dài tự xuống dòng và thu nhỏ.
- Ảnh gắn với bài nên được **duyệt hai lớp cùng bài**; chỉ tải về để đăng khi khách đã duyệt. Chữ trên ảnh ghi giá
  hay hứa số phút mà khách cấm thì không cho tạo.
- Bài web lên WordPress kèm ảnh đại diện. **Nhờ Codex vẽ ảnh nền**: Codex trên Z2 (gói ChatGPT, không tốn API) vẽ ảnh
  không chữ theo nội dung bài, app tự ghép vào mẫu. Hướng dẫn: `docs/LAM-ANH.md`.

## Alt ảnh chuẩn SEO (máy tự làm)

- Ảnh app đưa lên web có **tên file theo chữ mô tả** (`nap-muc-may-in-tai-binh-tan-a12.jpg`), alt và tiêu đề ảnh theo
  tên bài kèm từ khóa chính (ảnh đại diện) hoặc alt người ghi (ảnh trong bài).
- **Ảnh cũ trên web khách**: máy AI trên Z2 mỗi ngày quét thư viện ảnh WordPress của khách đang phục vụ có kết nối web,
  nhìn từng ảnh thiếu alt / alt là tên file rồi viết alt, app ghi thẳng lên web (không chờ duyệt, không có trang
  riêng). Alt đang đạt không đụng. Có lưu alt cũ để hoàn tác. Hướng dẫn: `docs/ALT-ANH.md`.

## Ảnh trong bài và ảnh đại diện

- Trang bài web có mục **Ảnh trong bài và ảnh đại diện**: chọn ảnh trong Thư viện của khách hoặc tải ảnh mới lên
  (tự vào Thư viện dạng tư liệu gốc), ghi chữ mô tả (alt), chọn vị trí rồi bấm **Chèn vào bài** hoặc
  **Làm ảnh đại diện**. Ảnh đăng kèm cũng có nút Làm ảnh đại diện; không chọn thì app tự lấy ảnh cỡ ngang như cũ.
- Máy viết đánh dấu 1–2 chỗ nên có ảnh bằng dòng `[ẢNH: mô tả]`. "Để app gợi ý" ưu tiên các chỗ đó, không có thì
  chọn mục có chữ gần mô tả ảnh (không tốn API). Chỗ gợi ý chưa có ảnh thì khi đăng tự bỏ.
- Chưa có ảnh hợp thì bấm tạo phiếu Xưởng ảnh từ bài; ảnh duyệt xong vào Thư viện để chèn.
- Chèn/bỏ ảnh, đổi ảnh đại diện là sửa bài: bài phải duyệt lại. Lúc đăng, app tải ảnh lên WordPress (cạnh dài tối đa
  1600 px, mỗi ảnh một lần). Code: `app/inline_images.py`.
- **Trình sửa ảnh** (`/sua-anh/{mã ảnh}`, nút Sửa ảnh ở Thư viện và phiếu Xưởng ảnh): cắt, xoay, lật, chữ, tẩy,
  màu, layer, hoàn tác/làm lại, AI tách nền và làm đẹp trên Z2. Lưu thành bản mới, ảnh cũ giữ nguyên; ảnh sửa tay
  phải qua phiếu duyệt mới tải về đăng. Fabric.js 5.3 để sẵn trong `app/web/static/vendor` (giấy phép MIT).
  Code: `app/editor.py`, `app/web/static/editor.js`. Hướng dẫn: `docs/XUONG-ANH.md`.

## Giới thiệu sản phẩm

Tab **Giới thiệu sản phẩm**: chọn sản phẩm đang có trên web → app kiểm tra nội dung đã có (theo mã web, SKU, model,
đường dẫn; tách model gần giống; chưa lấy dữ liệu web thì báo "Chưa đủ dữ liệu để kiểm tra") → tạo bài Facebook /
Zalo kèm ảnh mẫu Thông số từ cùng dữ liệu sản phẩm, dẫn link về trang sản phẩm cũ, không tạo bài web mới → duyệt
(phải tick "Đã kiểm thông số") → lịch. Hướng dẫn: `docs/GIOI-THIEU-SAN-PHAM.md`.

## Kênh Email (Brevo)

Thẻ **Bán hàng › Email**: nối tài khoản Brevo (gói miễn phí 300 thư/ngày), danh bạ email lấy từ app quản lý + thêm tay,
ghi khách đồng ý / từ chối, soạn thư → Chủ duyệt → gửi, số mở/bấm. Chỉ gửi người đã đồng ý; tiêu đề tự có [QC], cuối thư có
thông tin công ty + link từ chối (NĐ 91/2020). Hướng dẫn: `docs/EMAIL-BREVO.md`.

## Menu và thẻ khách

Menu trên có 5 mục theo việc: **Điều hành · Nội dung · Bán hàng · Ảnh · Cài đặt**. Nội dung mở Lịch nội dung, Bán hàng
mở Chiến dịch của khách; chỉ có 1 khách đang làm thì vào thẳng khách đó, nhiều khách thì chọn khách trước. Ảnh là Xưởng
ảnh và Thư viện. Cài đặt gom Tự động, Đội AI, danh sách khách, tài khoản, hướng dẫn (Chủ thấy thêm chi phí AI, khóa AI,
cài đặt Google). Trang khách chia nhóm: Tổng quan, Nội dung, Bán hàng, Uy tín, Số liệu, Cài đặt; hàng dưới là các thẻ
trong nhóm đang mở (định nghĩa ở `app/web/nav.py`). Tổng quan khách đưa việc đang chờ và số tháng lên đầu, thông tin và
hồ sơ thương hiệu gập lại. Tạo chiến dịch có một lối vào hỏi Từ đề xuất / Từ mẫu / Tự làm; trang chiến dịch có thanh
bước Kế hoạch → Landing → Bài và ảnh → Chạy → Kết quả.

## Tự động

Trang **Tự động** (`/tu-dong`, menu Cài đặt › Tự động) gom mọi việc máy tự làm ở một chỗ. Mỗi khách một thẻ, mỗi công tắc một
dòng: máy làm gì khi bật, đang bật/tắt, giới hạn, lần chạy gần nhất, lỗi gần nhất. Gồm: tự đăng khi anh chưa duyệt
kịp (chỉ khách nội bộ, cài số giờ chờ và điểm tối thiểu ngay tại đây), tự tạo nháp chiến dịch, tự trả lời bình luận
Facebook, tự viết bài mới trong lịch, Đội AI giao việc hằng tuần. Đầu trang có công tắc chung tự đăng, trạng thái Zalo
và nút **Dừng tất cả** (tick "Tôi chắc chắn"): tắt mọi việc máy tự đưa ra ngoài, máy vẫn viết/vẽ/soạn nháp. Chỉ tài
khoản Chủ bật/tắt. Trang Đội AI giờ chỉ còn hạn mức việc tuần; Cơ hội bán, Facebook, Điều hành có link sang đây.

**Bộ luật an toàn dùng chung** (`app/safety_rules.py`, Marketing 2.0 Đợt 2): một chỗ duy nhất cho các luật chữ giá,
chỗ trống [điền giá], bảo hành, thông số, giá riêng của Zalo OA. Luật tự đăng, kiểm tra trước duyệt, máy tự sửa bài kẹt,
bài Zalo OA và bài Google đều gọi module này. Thẻ việc ở Điều hành ghi **"Câu bị chặn"** là đúng câu dính luật; lời dặn
máy tự sửa cũng chỉ đúng câu đó. Thêm hay sửa luật thì thêm câu mẫu vào `tests/test_luat_an_toan.py`.

**Một đường đăng chung** (`app/publish_flow.py`, bước 1): lượt mỗi giờ chạy lượt đăng của mọi kênh (bài Facebook, video
4 kênh, bài Zalo OA, bài Google Maps, lượt xem) qua `publish_flow.run()`. Kênh nào lỗi không chặn kênh khác; mỗi kênh ghi
lượt gần nhất và số lượt lỗi liên tiếp (`sync_state` khóa `publish_flow`, chỉ lưu tên loại lỗi). Lỗi 3 lượt liên tiếp thì
Điều hành báo đỏ; trang Tự động có bảng "Lượt đăng theo kênh". Thêm kênh mới thì đăng ký một dòng ở `STEPS`.

**Bài nào ra khách** (`app/post_results.py`, Marketing 2.0 Đợt 3): thẻ Báo cáo có thêm phần "Bài nào ra khách"
(`/khach-hang/<id>/bai-ra-khach`). Mỗi trang trên web một dòng, số 28 ngày: lượt hiện, lượt bấm, vị trí (Search Console,
`web_items.gsc`), lượt vào web và lượt bấm gọi / Zalo / báo giá theo trang (GA4, chụp vào `sync_state` khóa
`post_results:<mã khách>`, bấm "Lấy số liệu" hoặc lượt mỗi giờ tự lấy mỗi ngày một lần), đơn đã chốt có mã sản phẩm của
trang (chỉ trang sản phẩm). Kết luận từng trang: Ra khách, Có người đọc chưa ra khách, Hiện nhiều ít người bấm, Chưa ai
thấy. Báo cáo tháng mở đầu bằng **5 con số** (`reports.five`): lượt bấm từ Google, khách liên hệ từ web, khách hỏi đã ghi
nhận, đơn đã chốt, tỷ lệ đơn biết nguồn, mỗi số so với cùng kỳ tháng trước.

**Hẹn giờ trong app và trang Sức khỏe** (Marketing 2.0 Đợt 4): bốn lượt định kỳ (hộp thư ra 10 phút, lượt mỗi giờ,
nhắc việc 8:00/16:00, lập lịch sáng Thứ 2) vẫn do n8n gọi vào `/n8n/...`, nhưng đều chạy qua `app/scheduler.py` và ghi sổ
vào `sync_state` khóa `sched:<việc>`. Luồng nền trong app mỗi phút xem lịch: lượt nào quá giờ 3 phút mà n8n chưa gọi thì
app tự chạy bù (khóa `pg_advisory` để 2 tiến trình web không chạy trùng; n8n gọi sau đó được trả "đã chạy"). App chỉ tự
chạy khi đã cài Zalo nhắc việc trong app; bản thử không chạy. Trang **Sức khỏe** (`/suc-khoe`, `app/health.py`) gom lượt
định kỳ, lượt đăng theo kênh, kết nối hệ thống và kết nối từng khách; Chủ bật / tắt hẹn giờ ở đây. Lượt trễ hoặc lỗi thì
Điều hành báo đỏ. `tests/test_migration_khong_trung.py` chặn migration trùng số hoặc chia nhánh ngay ở PR.

**Trần bài Facebook mỗi tuần** (Marketing 2.0 Đợt 2, 29/12/2026): mỗi tuần tối đa 3 bài Facebook (`team.FB_WEEK`, Chủ
chỉnh 0 đến 7 ở trang Đội AI), tính cả bài ONE giao. Bài app xếp trước, bài ONE giao lấy suất còn dư (`app/one_lane.py`);
tuần đã đủ thì Đội AI không soạn thêm bài Facebook và bài app soạn sẵn không tự lên Trang (lý do "tuần này đã đủ N bài Facebook"), anh duyệt tay vẫn đăng
được. Trang Đội AI có nút "Bỏ N bài Facebook dư" cho các bài app tự soạn vượt mức (không xóa, Lấy lại được ở Lịch).

## Điều hành (trang chủ)

Mở app là vào **Điều hành** (trang "Việc hôm nay" cũ đã gộp vào đây, link `/` tự chuyển sang). Thứ tự trên trang:
dải số tuần (cần anh quyết, khách hỏi 7 ngày, đơn 7 ngày, bài web tuần này / mục tiêu) → **sức khỏe hệ thống** (một
dòng xanh khi ổn; máy Z2 không hỏi việc, máy viết/vẽ lỗi, Zalo kẹt, ERP chưa đồng bộ thì mở ra) → **Cần anh quyết**:
một hàng chờ gom bài nháp, phiếu Đội AI, kế hoạch và nháp chiến dịch tự tạo (nút Chạy), trả lời đánh giá, bình luận
Facebook máy không tự trả lời (hỏi giá, khiếu nại), khách hỏi chưa báo giá (quá 24 giờ thì đỏ), đề xuất Cơ hội bán;
mỗi việc một thẻ, việc quá hạn lên đầu. Thẻ bài web hiện điểm SEO; dưới 50 điểm thì không có nút duyệt nhanh, phải mở
bài sửa → **Máy tự làm**: việc sẽ tự đăng trong 24 giờ (nút Hoãn) và việc máy đã tự làm 24 giờ qua → **Việc khác đang
chờ**: gửi khách, chờ khách duyệt (quá 3 ngày có tin nhắc Zalo soạn sẵn), chờ lên web, ảnh trong Xưởng, báo cáo tháng
chưa gửi, nên tối ưu, hợp đồng sắp hết → trợ lý phân tích, chiến dịch, chi phí AI. Code: `app/ops_center.py`
(gom việc của `app/dashboard.py`).

## n8n nhắn Zalo việc chờ

n8n trên Z2 hỏi cổng chỉ đọc `/n8n/viec-cho` (khóa `N8N_KEY`) lúc 8:00 và 16:00, có việc chờ thì nhắn Zalo một tin gom
hết kèm link mở từng bài. n8n không duyệt, không đăng. Workflow: `deploy/n8n/nhan-viec-cho-duyet.json`, cài theo
`docs/N8N-NHAN-VIEC.md`. Code: `app/n8n_api.py`.

**Tự lập lịch tuần**: mỗi khách đặt số bài web mỗi tuần (Sửa thông tin khách). Sáng Thứ 2 n8n gọi `/n8n/lap-lich`,
app lấp tuần sau từ bài chưa có ngày rồi từ khóa "Đã chọn" (khu vực đầu ưu tiên), rải đều Thứ 2 – Thứ 7, nhắn Zalo
danh sách. Trang Lịch có nút lập ngay. Code: `app/planner.py`, workflow `deploy/n8n/lap-lich-tuan.json`.

## Liên kết nội bộ

- Bài web mới: máy viết nhận danh sách tới 8 bài/trang/sản phẩm trên web gần chủ đề, được dặn chèn 2–4 link Markdown
  và chỉ dùng đúng các link đó. Kiểm tra nhanh trước khi duyệt báo số link nội bộ (dưới 2 thì nhắc) và link trỏ tới
  trang không có trên web.
- **Bài trên web → Liên kết nội bộ**: mỗi bài/trang/sản phẩm có bao nhiêu link ra, bao nhiêu bài trỏ tới; lọc bài
  **mồ côi** (chưa ai trỏ tới) và bài chưa dẫn link nào, kèm gợi ý nên nối với bài nào. Code: `app/internal_links.py`.

## Báo cáo tháng (Search Console + GA4)

- Một khóa **tài khoản dịch vụ Google** (miễn phí, chỉ đọc) dùng chung mọi khách, tải lên ở **Cài đặt Google**.
  Mỗi web khách thêm email tài khoản dịch vụ vào quyền xem Search Console và GA4. Hướng dẫn: `docs/BAO-CAO.md`.
- Tab **Báo cáo** của khách: bấm Lấy số liệu là app gọi Google một lần rồi lưu lại. Có: lượt bấm, lượt hiện, số từ
  khóa ở trang 1 / top 3, từ khóa mới lên trang 1, vị trí các từ khóa "Đã chọn", trang được bấm nhiều; lượt truy cập,
  lượt từ Google, lượt liên hệ (sự kiện chính GA4); bài đã duyệt / đã đăng, ảnh làm trong tháng. So với cùng kỳ tháng
  trước, có câu tóm tắt tự động (không dùng AI).
- Chủ ghi nhận xét, xem kỹ rồi bấm **tạo link cho khách** (không cần đăng nhập), có tin Zalo soạn sẵn; thu hồi được.
- Từ ngày 3 hằng tháng, trang Điều hành nhắc khách nào chưa được gửi báo cáo tháng trước.

## Giám sát (Uptime Kuma + SEOnaut)

Hai phần mềm mã nguồn mở chạy riêng trên Z2, chỉ mở trong Wi-Fi cửa hàng: **Uptime Kuma** canh thanhduc.vn, app, n8n,
cổng tải ảnh và hạn SSL, sập là nhắn Zalo; **SEOnaut** quét SEO kỹ thuật thanhduc.vn chiều Chủ nhật, sáng Thứ 2 nhắn
Zalo tóm tắt tiếng Việt so với tuần trước. Cài và gỡ: `docs/GIAM-SAT.md`.

## Sắp làm

1. Video ngắn.

## Thư mục

| Đường dẫn | Nội dung |
| --- | --- |
| `app/models/` | Cấu trúc bảng, mỗi phần một tệp (core, content, media, seo, team, growth, campaign, channels, sales, extra); gọi `from app.models import ...` như cũ; mọi dữ liệu nghiệp vụ gắn `client_id` |
| `app/clients.py` | Quy tắc khách hàng, hồ sơ thương hiệu, giao việc |
| `app/users.py` | Tài khoản người làm |
| `app/keywords.py` | Từ khóa, gợi ý Google |
| `app/content.py` | Bài viết: lịch, soạn AI, duyệt, lên web |
| `app/web_publish.py` | Gọi WordPress REST, mã hóa mật khẩu |
| `app/images.py`, `app/image_render.py` | Ảnh của bài: tải ảnh, logo, ghép theo mẫu |
| `app/fonts/` | Font Be Vietnam Pro (giấy phép OFL, miễn phí) |
| `app/web/` | Giao diện web (Jinja) |
| `migrations/` | Lịch sử cấu trúc database (Alembic) |
| `scripts/` | Tạo tài khoản, tạo khách Thành Đức, sao lưu |
| `deploy/` | Docker Compose cho Z2 |
| `docs/CAI-DAT-Z2.md` | Hướng dẫn cài từng bước |
| `docs/MAY-VIET-BAI.md` | Máy viết bài trên Z2: Codex hoặc Claude |
| `docs/LAM-ANH.md` | Làm ảnh theo khung thương hiệu |
| `docs/N8N-NHAN-VIEC.md` | n8n nhắn Zalo việc chờ duyệt |
| `docs/ALT-ANH.md` | Alt ảnh chuẩn SEO, máy trên Z2 tự sửa |

## Chạy test

```sh
pip install -r requirements-dev.txt
SEO_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/seo_test pytest
```

Test chạy trên PostgreSQL thật, database test bị xóa sạch mỗi lần chạy.
