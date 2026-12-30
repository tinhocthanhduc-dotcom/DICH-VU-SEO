# Nối app Marketing với ONE (khách hỏi, việc chờ, việc ONE giao, kết quả)

**29/12/2026 anh Tuấn đổi: app chạy độc lập đủ chức năng, tắt ONE vẫn làm việc bình thường.** Nối ONE chỉ để ONE đọc số liệu và giao
thêm việc, đi làn riêng có nhãn **ONE giao**; việc của app luôn được ưu tiên khi trùng.

Khách hỏi ghi ở app hoặc ở ONE (Office AI ONE) đều được. ONE có SĐT/MST nên tự tìm được đơn đầu
của khách trong app quản lý. App Marketing đọc lại khách hỏi từ ONE qua cổng chỉ đọc `GET /feeds/inquiries` rồi gắn chiến dịch
và đơn. Code: `app/one_sync.py`.

## ONE gửi gì

Chỉ: lúc hỏi, nguồn, mã khách đọc (mã chiến dịch), giai đoạn, id đơn đầu bên app quản lý. **Không** có tên, SĐT, MST, nhu cầu,
số tiền. App Marketing vẫn không lưu thông tin cá nhân của khách.

| Bên ONE | Vào app Marketing |
|---|---|
| Khách hỏi (id) | tab Khách hỏi, người ghi "ONE", mã L-… tự cấp |
| Nguồn (Gọi điện, Zalo, Facebook, Website, Google Maps, Quảng cáo Google, Người quen giới thiệu, khác) | kênh tương ứng (Đến cửa hàng, Đi gặp tận nơi → Khác) |
| Mã khách đọc (VD TD136X) | khớp chiến dịch thì gắn, bằng chứng "Khách đọc mã" (mức A) |
| Giai đoạn: mới/đã trả lời, đã báo giá, đã chốt, không mua | Mới, Đã báo giá, Đã mua, Không mua |
| Đơn đầu ONE tìm được (nguồn app quản lý) | số đơn ghi vào khách hỏi → đơn quy về chiến dịch của khách hỏi |

- Đơn đầu chưa đồng bộ về app Marketing thì giữ tạm, lượt sau tự gắn.
- App chạy độc lập với ONE (29/12/2026): form **Ghi khách hỏi** và nút **Ghi cuộc gọi** luôn mở. Lỡ ghi cả hai nơi: cùng kênh, cách nhau
  không quá 15 phút và **cùng mã chiến dịch khách đọc** thì app tự gộp, bên nào về trước cũng vậy. Không có mã thì giữ hai dòng, màn
  Khách hỏi ghi "Có thể trùng KH-…" trong 7 ngày, người xem bấm **Cùng một khách, gộp lại**. App không đoán để khỏi mất khách.
  Gộp tay chỉ nhận dòng ONE với dòng app cùng kênh (Messenger bên ONE là Facebook), cách nhau không quá 15 phút; mã của dòng đã gộp
  nằm trong nhật ký và không cấp lại cho khách khác. ONE báo khách đã mua thì thay cả trạng thái "Không mua" người đã ghi.
- Đọc mỗi giờ cùng lượt n8n `dong-bo-erp`, hoặc bấm **Đồng bộ app quản lý ngay** ở tab Đơn hàng. Lỗi đọc ONE không làm hỏng
  lượt đọc app quản lý, n8n nhắn Zalo một dòng.

## Việc chờ thành Việc trong ONE (code `app/one_tasks.py`)

Anh chốt 11/12/2026: ONE là bộ não (mục tiêu, Việc, KPI, tiền), app phòng ban thực thi. Mỗi 10 phút (đi nhờ lượt n8n
`hop-thu`), mỗi giờ (lượt `dong-bo-erp`, lỗi thì nhắn Zalo) và khi bấm **Đồng bộ app quản lý ngay**, app gửi sang ONE
**toàn bộ** hàng "Cần anh quyết" của khách nối ONE (trừ khách hỏi).

- Mỗi việc gửi: mã (`BAI:12`, `PHIEU:5`…), loại, tiêu đề, đường dẫn trong app, hạn, có cần chủ không. **Không** gửi nội dung
  bài, bình luận, đánh giá.
- Hạn: lúc việc sẽ tự đăng; bài có ngày trong lịch thì 17:00 hôm đó; còn lại ONE đặt 24 giờ.
- Cần chủ: kế hoạch/nháp chiến dịch, Cơ hội bán, việc "phải chờ Chủ" (VD chuyển hướng 301). ONE giao chủ; việc khác ONE giao
  nhân viên marketing ít việc nhất.
- Làm trong app như cũ. Việc không còn chờ trong app thì lượt sau ONE tự đóng Việc.
- Hàng chờ quá 300 việc (tính cả khách hỏi trước khi bỏ): gửi tối đa 300 việc kèm `complete: false`, ONE không đóng Việc nào lượt đó (cần ONE từ ONE-117, PR #252).
- App lỗi khi lập danh sách: lượt 10 phút bỏ qua, lượt mỗi giờ nhắn Zalo một dòng.

## Việc ONE giao và kết quả về ONE (code `app/one_work.py`, 12/12/2026)

- ONE › Marketing › **Giao việc cho app**: anh (hoặc admin) tạo yêu cầu chiến dịch (chủ đề, sản phẩm, mục tiêu khách hỏi / đơn,
  ngân sách, ngày) rồi bấm Gửi. Mỗi giờ (cùng lượt `/n8n/dong-bo-erp`) và khi bấm nút Đồng bộ, app đọc yêu cầu đã gửi, tạo
  **chiến dịch nháp** (sản phẩm trùng tên thì gắn sẵn, chỉ tiêu ghi vào chiến dịch, Giám đốc AI soạn kế hoạch) và báo ONE mã
  chiến dịch. Nháp này **không tự chạy**: anh duyệt kế hoạch trong app như mọi chiến dịch.
- ONE **hủy** một yêu cầu đã gửi: lượt đồng bộ kế tiếp app đánh dấu chiến dịch của yêu cầu đó (trang chiến dịch ghi "ONE đã
  hủy…"), đang chạy thì **tạm dừng** (máy không nhận việc mới), nháp thì **không duyệt được** và rời hàng "Cần anh quyết".
  Không xóa gì: bài, ảnh, số liệu giữ nguyên. Anh bấm Kết thúc nếu không cần nữa; cần chạy lại thì giao yêu cầu mới từ ONE.
  Cần ONE bản có ONE-134 (ONE trả yêu cầu đã hủy cho app).
- Cùng lượt, app gửi ONE số liệu tháng trước và tháng này: mỗi chiến dịch (khách hỏi gắn chiến dịch, đơn mức A/B, doanh thu
  thuần) và một dòng "Bài đã đăng" theo kênh. ONE dùng cho KPI phòng Marketing (trang Mục tiêu & KPI).
- Cần 2 quyền mới của khóa: "Nhận việc ONE giao" và "Gửi kết quả theo tháng". Bật ở ONE › Thiết lập › App kết nối ›
  **Đổi quyền** (khóa giữ nguyên, không phải sửa `.env`).

## Khách hỏi mới ở kênh app nối gửi sang ONE (code `app/one_inquiries.py`, 12/12/2026)

- Bình luận Facebook máy xếp loại **Hỏi giá** (7 ngày gần nhất) gửi sang ONE `POST /ext/v1/inquiries` mỗi 10 phút
  (lượt hộp thư), mỗi giờ và khi bấm Đồng bộ. ONE mở khách hỏi nguồn Facebook + Việc trả lời 5 phút cho nhân viên
  bán hàng; app đọc lại về bảng Khách hỏi qua cổng `/feeds/inquiries` như mọi khách hỏi khác (không đếm đôi).
- Gửi: mã `FB_BL:<id>`, lúc khách bình luận, nội dung bình luận (ONE che SĐT/email), lúc đã trả lời trong app. Không gửi
  tên người bình luận. ONE chỉ nhận khách hỏi mới trong 48 giờ, tối đa 30/giờ.
- Trả lời bình luận trong app → lượt sau ONE chuyển khách hỏi sang "đã trả lời". Trả lời thẳng trên Facebook thì nhân
  viên bấm "Đã trả lời" trong Việc bên ONE.
- Bình luận ONE đã nhận thành khách hỏi không gửi thêm thành việc chờ (một người hỏi, một Việc).
- Không gửi: bình luận thường (máy tự trả lời), khiếu nại (việc của anh), cuộc gọi và form web/landing (đã ghi thẳng ở
  ONE), đơn Shopee/TikTok (là đơn, không phải khách hỏi).
- Cần quyền **Gửi khách hỏi mới của kênh app nối** cho khóa app (ONE › Thiết lập › App kết nối › Đổi quyền).

## Bài Zalo OA và Google Business mỗi ngày (24/12/2026, ONE-214)

- App đọc thêm `GET /ext/v1/content-plan?channel=google_business`. Mỗi mục thành một bài kênh Google đúng ngày; ONE cũ chưa có
  kênh này trả 422 thì app bỏ qua. Bài Zalo OA / Google trùng chủ đề với bài web vẫn cho AI viết (bài ngắn, không phải bài SEO).
- Bài Google ONE giao: AI không ghi giá, không để `[điền giá]`. Anh duyệt trước nhiều bài, hoặc bật ô tự đăng của kênh ở trang Tự động, tới ngày app tự đăng: xem
  `DANH-GIA-GOOGLE.md` (Google) và `ZALO-OA-BAI-VIET.md` (Zalo OA).
- Anh bấm Bỏ qua mục trên ONE: bài Zalo OA / Google / Facebook đã duyệt mà chưa tới ngày cũng về "Đã bỏ" ở lượt đồng bộ sau
  (mỗi giờ), không tự đăng nữa. Giảm "Số bài mỗi tuần" trên ONE cũng đi đường này. Bài Facebook đã hẹn sẵn trên Facebook thì gỡ ở Facebook.

## Bài ONE giao xếp sau bài app (code `app/one_lane.py`, 29/12/2026)

- Chỉ xét Facebook, Zalo OA, Google. Ngày đó app đã có bài cùng kênh: bài ONE dời sang ngày trống gần nhất cùng tuần; hết ngày trống
  thì "Đã bỏ" kèm lý do, báo ONE. Facebook còn theo trần tuần: hết suất sau khi trừ bài app (kể cả bài Đội AI sắp soạn) thì bỏ.
- App soạn bài Google thứ Bảy mà ngày đó có bài ONE chưa duyệt: bài ONE nhường. Bài ONE anh đã duyệt thì giữ nguyên, app không soạn thêm.
- Bài ONE đã nhận từ trước bản này không bị xét lại. Bài đã bỏ bấm Lấy lại được ở Lịch nội dung.

## Đánh giá Google về ONE, trả lời anh duyệt ở ONE (code `app/one_reviews.py`, 15/12/2026, ONE-160)

- Mỗi giờ: đọc đánh giá của địa điểm đã chọn ở Kết nối Google Business, gửi ONE `POST /ext/v1/reviews` (không tên
  người đánh giá). Mỗi 10 phút + mỗi giờ: nhận câu trả lời anh duyệt ở ONE › Chăm sóc khách hàng, đăng lên Google,
  báo ONE. App không tự viết, không tự đăng câu nào ONE không giao. Chi tiết: docs/DANH-GIA-GOOGLE.md.
- Cần 2 quyền cho khóa app: **Gửi đánh giá Google** và **Đăng lên Google câu trả lời đánh giá anh/chị đã duyệt**.

## ONE tắt hoặc treo (30/12/2026)

- Đánh giá Google: app tự lấy và tự đăng câu anh duyệt (`app/google_reviews.py`), không chờ ONE. Đường qua ONE vẫn chạy song song; đã trả lời
  ở một nơi thì nơi kia không ghi đè.
- Lỗi nối ONE nhắn Zalo **tối đa một lần mỗi ngày**, chỉ khi hỏng liên tục từ 2 giờ và trong 8:00–20:59 (`app/one_notice.py`).
- ONE treo: hết giờ chờ một lần thì app nghỉ gọi 5 phút (`app/one_http.py`), lượt mỗi giờ không bị kéo dài.

## Cài một lần (anh làm trên Z2)

1. **ONE**: cập nhật ONE (`git pull`, `docker compose up -d --build`): compose tạo mạng riêng `one_inquiry_feed` chỉ có api của
   ONE. Vào ONE › Thiết lập › **App kết nối**, kết nối "App marketing" (phòng Marketing, địa chỉ `https://marketing.quanlythanhduc.com`,
   chọn cả 2 quyền). ONE hiện khóa `one_app_…` **một lần** (anh tự chép, không gửi qua chat).
   (Cách cũ vẫn chạy cho riêng khách hỏi: `INQUIRY_FEED_ORG_ID` + `INQUIRY_FEED_KEY` trong `.env` của ONE.)
2. **App Marketing**: `~/DICH-VU-SEO/deploy/.env` đặt `ONE_FEED_KEY=<khóa one_app_…>`.
3. **Cập nhật**: `cd ~/DICH-VU-SEO && git fetch && scripts/len-z2.sh <commit> that`. Script thấy mạng `one_inquiry_feed` thì tự nối
   (file `deploy/docker-compose.one.yml`). Mạng này không có database hay dịch vụ nào khác của ONE.
4. **Thử**: tab Đơn hàng › **Đồng bộ app quản lý ngay**. Dòng thông báo có "Khách hỏi từ ONE: mới …".

## Lỗi thường gặp

| Thông báo | Làm gì |
|---|---|
| Khóa ONE sai, đã ngắt hoặc thiếu quyền | Tạo lại khóa ở ONE › App kết nối (đủ 2 quyền), dán vào `ONE_FEED_KEY`, chạy lại `len-z2.sh` |
| Chưa gửi được việc chờ sang ONE | Khóa cũ trong `.env` chỉ đọc được khách hỏi: tạo khóa app ở ONE › App kết nối |
| Cổng khách hỏi bên ONE đang tắt | Thiếu `INQUIRY_FEED_ORG_ID` / `INQUIRY_FEED_KEY` trong `.env` của ONE, hoặc ONE chưa cập nhật |
| Khóa ONE chưa có quyền này (việc giao / kết quả) | ONE › Thiết lập › App kết nối › Đổi quyền: bật "Nhận việc ONE giao" và "Gửi kết quả theo tháng" |
| Khóa ONE chưa có quyền gửi khách hỏi | ONE › Thiết lập › App kết nối › Đổi quyền: bật "Gửi khách hỏi mới của kênh app nối" |
| Không gọi được ONE | ONE đang tắt hoặc app chưa nối mạng `one_inquiry_feed`: chạy lại `len-z2.sh` sau khi ONE đã chạy |

- Việc #9 (15/12/2026): dòng `BAI-DANG` có thêm `oa_posts` = số bài lên Zalo OA trong tháng (bài viết + bài video), xem `docs/ZALO-OA-BAI-VIET.md`.

## Kế hoạch video ONE (cập nhật 19/12/2026)
- App đọc `GET /ext/v1/content-plan?month=YYYY-MM&channel=video` mỗi giờ. Mỗi mục thành một video "Chờ kịch bản".
- Mã đo đơn của ONE nằm ở trường `campaign` (vd `ONE-PQL8RYC5`, khách đọc mã khi đặt hàng). App lưu vào `plan.code`,
  lưu bản giao gốc `script_brief` vào `plan.one_brief`. Mục nhận trước 19/12 được bổ sung ở lượt đồng bộ sau (nếu chưa làm xong).
- "Bản giao kịch bản" của app: lấy mã ONE làm "Mã nội dung", thêm "3 giây đầu nói ngay vấn đề của khách", người xem,
  luật giá, chỗ tải file. Mã app `VID-<id>` vẫn dùng để báo nhận và gửi số liệu.
- Bấm "Bỏ video" / "Khôi phục" với mục từ ONE: app gọi `POST /ext/v1/content-plan/{id}/skip` / `/unskip` body
  `{"app_ref": "VID-<id>"}`, khi bỏ kèm `reason` (cần quyền content.read hoặc content.write bên ONE). **ONE chưa có hai đường này (19/12)**:
  khi ONE trả lỗi, app báo anh vào Lịch nội dung bên ONE bấm Bỏ qua. ONE thêm đường thì app tự dùng, không cần sửa app.
- Bỏ qua bên ONE (status "skipped") thì lượt đồng bộ sau app tự bỏ video (chỉ khi còn Chờ kịch bản / Chờ làm).

## Màn Việc ONE giao (29/12/2026)
Trang khách › Nội dung › **Việc ONE giao** (chỉ hiện với khách nối ONE). App tự lên lịch, viết, đăng như thường kể cả khi ONE tắt;
việc ONE giao là làn riêng, code ở `app/one_giao.py` và `app/one_lane.py`.
- **Công tắc nhận** từng loại: chiến dịch, bài web, Facebook, Zalo OA, Google, video. Tắt thì mục mới nằm chờ bên ONE, việc đã nhận làm
  tiếp. Bật lại thì chỉ nhận mục có ngày từ hôm bật.
- **Trần riêng mỗi tuần** từng kênh (mặc định web 7, Facebook 3, Zalo OA 7, Google 7, video 7). Vượt thì app bỏ mục và báo ONE. Bài
  Facebook còn phải nằm trong mức chung ở trang Đội AI.
- **So hai nguồn** 30 ngày, danh sách việc kèm lý do bỏ. Lịch nội dung, Điều hành, Đội AI có bộ lọc "App tự làm / ONE giao".

App báo ONE:
- `POST /ext/v1/content-plan/{id}/skip` `{"app_ref", "reason"}`: `app_taken` (trùng bài app hoặc hết suất Facebook), `over_cap` (quá trần
  riêng), `app_user` (người bỏ trong app). ONE bản cũ trả 422 thì app gửi lại không kèm `reason`.
- `POST /ext/v1/schedule` `{"from", "days": 14, "items": [{"day", "channel", "topic"}], "off": [...]}`: bài app tự xếp trong 14 ngày (chỉ ngày,
  kênh, chủ đề) và loại đang tắt nhận, gửi lại cả danh sách mỗi giờ. ONE bản cũ (404) thì bỏ qua.
