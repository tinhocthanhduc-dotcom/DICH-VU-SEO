# Đội AI (đợt 1)

Trưởng nhóm AI đọc số liệu có sẵn trong app rồi giao việc cho từng vai. Nó **không viết, không vẽ, không duyệt, không đăng**:
mọi việc vẫn do máy Codex/Claude trên Z2 làm như cũ và dừng ở bản nháp chờ anh duyệt.

## Vai và luật giao việc

| Vai | Luật | Dùng lại |
|---|---|---|
| Nghiên cứu | Quét Search Console 28 ngày (nếu lần trước cũ hơn 20 giờ), báo số gợi ý tối ưu | `opportunities.py` |
| SEO | Gợi ý Search Console có bài trên web chiếm suất **sửa bài cũ** của tuần; phần còn lại do bộ lập lịch lấp theo "Bài web mỗi tuần" | `planner.py`, `content_plan.py` |
| Thiết kế | Bài trên web thiếu ảnh đại diện → AI vẽ (mẫu Mẹo); sản phẩm chưa có bộ ảnh, nhiều lượt hiện Google trước → Bộ ảnh sản phẩm | `studio.create_batch_from_web`, `product_sets.create_set` |
| Mạng xã hội | Đợt 3 | |
| Video | Khi có clip thật | |

Mỗi phiếu ghi **vì sao chọn** (số liệu) và **kết quả kỳ vọng**. Trạng thái tự theo bài / phiếu ảnh thật:
Đang làm → Chờ anh duyệt → Xong (bài đã duyệt, ảnh đã vào Thư viện). Máy lỗi thì "Lỗi, cần xem".

## Cách dùng

1. Menu **Đội AI** (hoặc tab Đội AI trong trang khách) → **Bật Đội AI**.
2. Đặt hạn mức tuần: Bài web (gồm bài sửa; từ 2 bài thì 1 bài là sửa), Bài điểm SEO thấp cho AI sửa thêm, Ảnh đại diện,
   Bộ ảnh sản phẩm.
   Đề xuất cho Thành Đức: 4 bài web (3 mới + 1 sửa), 3 ảnh đại diện, 2 bộ ảnh.
3. Sáng Thứ 2, 6:00 workflow n8n **lập lịch tuần** (`deploy/n8n/lap-lich-tuan.json`, không cần sửa) gọi Trưởng nhóm cho
   tuần sau; tin Zalo có thêm dòng "Đội AI KH001: giao N việc". Muốn chạy ngay thì bấm **Giao việc ngay**. Bấm lại
   không tạo việc trùng.
4. Tin Zalo 8:00/16:00 có dòng "Đội AI: N việc chờ duyệt, M việc lỗi, K việc trễ hạn".
5. **Tạm dừng Đội AI**: Trưởng nhóm thôi giao việc mới; việc đang làm vẫn chạy tiếp. **Bỏ phiếu** để bỏ một việc.

Chi phí thêm: 0đ (dùng gói ChatGPT/Claude đang chạy trên Z2). Cập nhật Z2: `git pull` rồi build lại như thường
(có migration 0031).

# Đợt 2: soát chéo, tự đăng có hẹn giờ, giao ban

## Soát chéo
Khách bật Đội AI: máy viết xong một bài web thì **máy kia soát** (Codex viết → Claude soát, và ngược lại) qua cổng
`/ai/soat/viec` (scripts/may_ai.py đã tự hỏi, chỉ cần `git pull` trên Z2). Máy soát chỉ ra lỗi: sai thông tin kỹ thuật,
điều thương hiệu cấm, lời khẳng định tuyệt đối, lặp ý, nhồi từ khóa. App chấm thêm điểm SEO dự kiến.
- Đạt (máy soát đồng ý và đủ điểm tối thiểu): ghi "Đạt soát chéo".
- Chưa đạt lần đầu: tự gửi máy viết **viết lại một lần** kèm góp ý, xong lại soát.
- Vẫn chưa đạt: "Chưa đạt, cần anh xem"; bài này không bao giờ tự đăng.
Cần **cả hai máy** (cron codex và claude) chạy trên Z2. Thiếu máy nào thì bài chờ soát mãi; khi đó đổi máy mặc định
của khách hoặc bật thêm máy.

## Tự đăng có hẹn giờ (anh Tuấn chốt 14/11/2026)
Bật ở trang Đội AI (ô "Cho Đội AI tự đăng", chỉ khách nội bộ). Mặc định tắt.

| Việc | Tự đăng sau | Điều kiện |
|---|---|---|
| Bài sửa bài cũ | 24 giờ chờ duyệt | Không bị "chưa đạt soát chéo" |
| Ảnh đại diện bài | 24 giờ | Ảnh đã ghép xong |
| Link nội bộ (phiếu tuần) | 24 giờ | |
| Bài web mới | 48 giờ | Đạt soát chéo **và** điểm SEO ≥ mức tối thiểu (mặc định 70) |
| Bộ ảnh có thông số, tin gửi khách, trả lời đánh giá | Không bao giờ | Luôn chờ anh duyệt tay |

Giờ chờ và điểm tối thiểu chỉnh ở trang Đội AI. Tự đăng chạy cùng tin Zalo 8:00 và 16:00 (workflow n8n
"nhắn việc chờ duyệt" có sẵn): mỗi lần nhắn, app **báo trước** các việc sẽ đến hạn trước lần nhắn sau, kèm link
về đúng phiếu để bấm **Hoãn**; việc chỉ được tự đăng ở lần nhắn sau đó (đã báo ít nhất 1 giờ). Hoãn thì việc chờ
anh duyệt tay; bỏ hoãn thì phải báo lại từ đầu. Tự đăng dùng đúng nút "Duyệt và đăng" (bài) / "Duyệt một lần" (ảnh)
/ "Chèn link" như anh bấm, nên vẫn hoàn tác được như cũ; lịch sử bài ghi "Tự đăng có hẹn giờ".

## Giao ban tuần
Đầu trang Đội AI: tuần trước xong bao nhiêu việc (tự đăng / anh duyệt), soát chéo đạt bao nhiêu, tuần này giao gì.
Bản này app tự tổng hợp từ số liệu (không dùng AI).

## Đợt 3: vai Mạng xã hội
Hạn mức "Bài mạng xã hội" (mặc định 3 bài/tuần, chỉnh ở trang Đội AI). Trưởng nhóm xếp vào Thứ 3, Thứ 5, Thứ 7:

1. **Chia sẻ bài web lên Facebook/Zalo**: bài trên web mới đăng hoặc mới cập nhật trong 30 ngày, chưa có bài mạng xã
   hội nào dẫn về (mới nhất trước). Bài Facebook dùng chung cho Zalo.
2. **Giới thiệu sản phẩm (Facebook/Zalo)**: dùng luồng Giới thiệu sản phẩm có sẵn (kèm ảnh mẫu Thông số, dẫn link về
   trang sản phẩm). Ưu tiên sản phẩm vừa đưa bộ ảnh lên web, rồi sản phẩm nhiều lượt hiện Google; một sản phẩm không
   quảng bá lại trong 60 ngày.
3. **Chia sẻ bài web lên Google Business**.

Hết nguồn này thì lấy nguồn kia. Bài được giao máy trên Z2 viết (gói có sẵn, không tốn API) rồi chờ anh duyệt, chép
lên Facebook/Zalo/Google và bấm Đã đăng. Bật ô tự đăng của kênh thì máy tự đăng: Facebook (Đợt 2), Zalo OA và Google (24/12/2026).

**Trả lời đánh giá Google**: mỗi đánh giá anh dán vào app (14 ngày gần nhất, chưa đăng trả lời) có một phiếu để theo
dõi: máy đang soạn → chờ anh duyệt → xong khi anh bấm Đã đăng. Đánh giá 1–3 sao ghi rõ để trả lời sớm. Không tính
vào hạn mức.

## Tự đăng hoàn toàn: rào chắn Đợt 1 (17/11/2026)

Anh Tuấn chốt: bài web mới, bài sửa, ảnh đại diện, link nội bộ tự đăng không cần bấm duyệt, chỉ Zalo báo trước kèm
link Hoãn. Giá / bảo hành / thông số và tin gửi khách hàng loạt vẫn duyệt tay.

- **Chỉ tính "đã báo" khi app tự nhắn Zalo được cho Chủ.** Chưa cài token bot hoặc mã chat của Chủ (Tài khoản → Zalo
  nhắc việc) thì không báo, không đăng gì; tin nhắc việc ghi "Tự đăng đang chờ". Zalo gửi lỗi thì xóa mốc đã báo.
  Migration 0058 xóa mốc đã báo cũ, mọi việc được báo lại.
- **Báo trước ít nhất 4 giờ** (`team.NOTICE_MIN_HOURS`): báo lúc 8:00 thì sớm nhất đăng ở lượt 16:00.
- **Trần mỗi ngày mỗi khách** (`team.DAILY_CAP`): 1 bài mới, 3 bài sửa, 5 ảnh đại diện, 5 phiếu link. Quá trần để ngày sau.
- **Tự dừng** khi tự đăng lỗi 2 lần liên tiếp (`app/autopublish_switch.py`, bảng `app_flags`).
- **Dừng khẩn**: nút Dừng tự đăng / Bật lại ở /dieu-hanh (Chủ); link "Dừng hết tự đăng" trong tin Zalo.
- **Link Hoãn từng việc** trong tin Zalo: `/hoan/{id}?k=…` ký bằng SECRET_KEY, không cần đăng nhập, mở ra hỏi lại một
  lần rồi mới hoãn (để Zalo xem trước link không tự bấm). Link chỉ hoãn / dừng được, không bao giờ đăng.

## Tự đăng hoàn toàn: Đợt 2 (17/11/2026)

- **Bài Facebook tự lên Page**: ô "Bài Facebook cũng tự lên Page" ở Đội AI → Cài đặt (cột `autopublish_policies.social`,
  mặc định tắt). Phiếu `BAI_MXH` kênh FACEBOOK, Page đã nối, chờ theo "cho_moi"; đến hạn thì duyệt + hẹn giờ đăng (mặc định 19:30) ngày đăng.
  Trần 1 bài/ngày. Bài có giá / bảo hành / thông số vẫn chờ duyệt tay.
- **Bài web mới** (`team.block_reason`): đạt soát chéo và từ 75 điểm (`autopublish_policy.MIN_SCORE`, dù chính sách ghi
  thấp hơn), có ảnh (ảnh đại diện chọn sẵn, ảnh đăng kèm hoặc ảnh trong bài), không có cảnh báo trùng, không trùng từ
  khóa với bài web đã duyệt/đăng. Mặc định chờ 24 giờ.
- Migration 0059 thêm phiên bản chính sách mới cho khách đang chờ bài mới hơn 24 giờ hoặc điểm dưới 75.
- **Gỡ bài** (`team.undo_auto`, nút trên phiếu ở Đội AI, chỉ Chủ, trong 7 ngày): bài web mới về nháp trên WordPress,
  bài sửa trả lại bản cũ, bài Facebook bị xóa khỏi Page. Bài trong app về Nháp, phiếu ghi Đã gỡ, không tự đăng lại.

## Zalo OA và Google tự duyệt, tự đăng như Facebook (24/12/2026)

Anh Tuấn 24/12/2026: "app tự duyệt và tự đăng giống facebook". Hai ô riêng ở trang Tự động (cột `autopublish_policies.social_oa`,
`social_google`, migration 0087), mặc định tắt.

- **Bài nào**: bài Zalo OA / Google ONE giao (`one_plan_id`), và bài Google thứ Bảy Đội AI tự soạn. Bài Zalo OA / Google anh tạo tay
  vẫn chờ duyệt tay. Bài Facebook ONE giao cũng vẫn chờ duyệt tay (chỉ bài Facebook Đội AI soạn tự lên Page).
- **Vào Đội AI**: ONE giao cả tháng một lúc nên chỉ nhận bài khi còn (giờ chờ + 2 ngày) tới ngày đăng (`team.adopt_ahead`). Bài đã qua
  ngày thì để người xem.
- **Rào giống Facebook**: chờ đủ giờ `cho_moi`, Zalo báo trước ít nhất 4 giờ kèm link Hoãn, giá / bảo hành / thông số luôn chờ anh,
  phải có ảnh (thiếu thì nhờ vẽ), kênh đang kết nối. Bài ONE giao không tính trần (anh chốt 19/12), số bài do ONE đặt; bài Google
  thứ Bảy tối đa 1 bài/ngày, đếm riêng với Facebook.
- **Đăng**: hết giờ chờ thì máy duyệt và ghi dấu cho đúng bộ xuất bản (`approve_by_policy`, dấu có `auto`). Lượt mỗi giờ của kênh đăng
  đúng ngày, giờ đăng Facebook của khách. Trễ quá 2 ngày thì không đăng.
- **Dừng tự đăng, tắt tự đăng của khách, tắt ô của kênh hoặc tạm dừng Đội AI** đều giữ lại cả bài máy đã duyệt mà chưa tới giờ
  (`autopublish_switch.held`, xét ngay lúc đăng); bài anh tự bấm duyệt vẫn lên. Bài Google bị giữ hiện lại ở Điều hành. Bài máy duyệt đăng lỗi hết 3 lượt thử
  tính là một lần lỗi, 2 lần liên tiếp thì tự Dừng.
- **Gỡ** trên phiếu: chưa tới giờ thì gỡ hẹn, bài về Nháp. Đã lên Zalo OA / Google thì ẩn hoặc xóa trên kênh đó.
- **Số bài** Zalo OA và Google mỗi tuần app tự soạn: chỉnh ở trang Đội AI. Bài ONE giao thêm: chỉnh ở ONE › Lịch nội dung.

## Tự vẽ ảnh giữa bài (17/11/2026)

Máy viết xong bài web (khách bật tự viết): chỗ `[ẢNH: mô tả]` nào Thư viện không có ảnh khớp thì app nhờ Codex vẽ
ảnh minh họa (mẫu Giữ nguyên ảnh, khổ ngang, không chữ / số / logo), tối đa 2 chỗ mỗi bài (`image_jobs.MAX_SLOT_DRAWS`).
Vẽ xong ảnh vào Thư viện (thẻ "Ảnh giữa bài AI vẽ") và thay đúng dòng đó (`image_jobs.slot`, migration 0060).
Bài giới thiệu sản phẩm không vẽ (cần ảnh chụp thật). Việc vẽ ảnh giữa bài không chặn nút nhờ vẽ ảnh tay.

## AI tự duyệt thông số có kiểm chứng (17/11/2026)

App quản lý không có trường thông số, nên nguồn kiểm chứng là trang sản phẩm trên web (thuộc tính WooCommerce ở
`web_items.specs`). Bài giới thiệu sản phẩm (`product_ref`) qua luật tự đăng khi `app/spec_verify.problems` rỗng:
sản phẩm còn trên web, có từ 3 thông số, thông số web không đổi từ lúc tạo bài (`product_data.fp`), mọi thông số dùng
cho ảnh có đúng trên web, mọi số + đơn vị trong tiêu đề / mô tả / bài / chữ trên ảnh có trong thông số web, không có
model lạ. Lúc tự đăng app đánh dấu "Đã kiểm thông số (AI đối chiếu trang sản phẩm trên web)". Lệch thì Zalo báo một
lần số nào lệch, bài chờ anh. Giá và bảo hành vẫn luôn duyệt tay. Tối đa 1 bài sản phẩm tự đăng mỗi ngày.

## Lịch đăng Facebook (18/11/2026)

Trang Đội AI → "Lịch đăng Facebook": anh tick các thứ trong tuần và chọn giờ đăng (05:00–23:30). Lưu trong
`clients.team_quota` (`fb_days` 0 = Thứ 2 … 6 = Chủ nhật, `fb_time` "HH:MM"). Mỗi vòng suất mạng xã hội: 1 bài
Facebook cho từng thứ đã chọn (chia sẻ bài web / giới thiệu sản phẩm xen kẽ), rồi 1 bài Google Thứ 7; tổng vẫn theo
hạn mức "Bài mạng xã hội". Mặc định Thứ 3, Thứ 5, 19:30. Migration 0067 cài sẵn cho khách nội bộ mỗi ngày 1 bài
19:30 và nâng hạn mức mạng xã hội lên ít nhất 8 (7 Facebook + 1 Google). Lịch mới áp từ tuần giao việc kế tiếp.


## Sửa thêm bài điểm SEO thấp (22/11/2026)

Hạn mức "Bài điểm SEO thấp cho AI sửa thêm" (mặc định 7 bài/tuần, tối đa 21) nằm **ngoài** số bài web mỗi tuần, không
chiếm suất bài mới. Mỗi lần giao việc tuần, Trưởng nhóm chọn bài viết trên web điểm dưới 80 theo thứ tự: dưới 50 có
lượt hiện Google (nhiều trước), dưới 50 còn lại, rồi 50–79 nhiều lượt hiện. Bài đang có bài cập nhật hoặc vừa sửa trong
90 ngày không lấy lại; trang chủ, trang có giá/thông số bị chặn như cũ. Bài rải đều Thứ 2–Thứ 7, máy trên Z2 viết lại,
rồi đi đường tự đăng bài sửa sau 24h có Zalo báo + Hoãn (trần 3 bài sửa tự đăng mỗi ngày). Đặt 0 để tắt.

Số liệu Search Console tự quét lại mỗi ngày khi n8n hỏi `/n8n/viec-cho` (8:00/16:00) nếu lần quét trước quá 20 giờ,
nên điểm SEO và thứ tự bài cần sửa luôn theo số liệu Google mới (Google chậm khoảng 2 ngày). Trang Điểm SEO hiện lỗi
quét nếu có.
