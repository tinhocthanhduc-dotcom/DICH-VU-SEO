"""Mẫu chiến dịch: tạo nhanh chiến dịch 4 tuần có sẵn mục tiêu, kênh, kế hoạch nháp và landing nháp.

Kế hoạch và landing tạo từ mẫu đều là bản NHÁP: Chủ vẫn sửa và duyệt như bản người soạn. Chữ trong mẫu theo luật cứng
(không hứa số phút/giờ, không "rẻ nhất"; mẫu không ghi giá vì giá theo từng sản phẩm); test kiểm lại mọi mẫu bằng campaign_landing.blocked.
Chỗ {sp} thay bằng tên sản phẩm đầu tiên đã chọn (không chọn thì chữ thay thế của mẫu); {kv} thay bằng khu vực.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from . import audit, campaign_landing, campaigns
from .errors import BusinessError
from .models import Product, User

WEEKS = 4
DEFAULT_AREA = "Bình Tân và các quận lân cận"

TEMPLATES: dict[str, dict] = {
    "NAP_MUC_DINH_KY": {
        "ten": "Nạp mực định kỳ cho văn phòng",
        "tom_tat": "Tìm văn phòng in nhiều, đăng ký nạp mực theo lịch, không phải nhớ gọi.",
        "name": "Nạp mực định kỳ {kv}", "goal": "DOANH_SO", "sp_thay": "máy in văn phòng",
        "channels": ["WEB", "FACEBOOK", "ZALO", "GBP"],
        "message": "Văn phòng ở {kv} đăng ký nạp mực định kỳ: thợ có mặt trong ngày, mực đều, không gián đoạn in ấn.",
        "kpi_note": "Đếm khách hỏi đọc mã giới thiệu và báo giá có mã chiến dịch; số văn phòng đăng ký lịch nạp.",
        "schedule": ["Tuần 1 | WEB | Đăng landing nạp mực định kỳ, gắn link vào trang dịch vụ nạp mực",
                     "Tuần 1 | ZALO | Nhắn khách văn phòng cũ giới thiệu lịch nạp định kỳ (người duyệt tin)",
                     "Tuần 2 | FACEBOOK | Bài: vì sao văn phòng nên nạp mực theo lịch + link landing",
                     "Tuần 2 | GBP | Bài cập nhật Google Maps về nạp mực định kỳ",
                     "Tuần 3 | FACEBOOK | Ảnh thật thợ nạp mực tại văn phòng khách + link landing",
                     "Tuần 4 | ZALO | Nhắc lại khách đã hỏi chưa chốt (người duyệt tin)"],
        "landing": {
            "tieu_de": "Nạp mực định kỳ cho văn phòng tại {kv}",
            "mo_ta": "Đăng ký một lần, Thành Đức nhắc lịch và cử thợ tới nạp mực, văn phòng không lo hết mực giữa chừng.",
            "loi_ich": ["Thợ có mặt trong ngày khi văn phòng cần", "Nhắc lịch nạp theo số trang in thực tế",
                        "Mực đúng loại cho từng dòng máy, in rõ nét", "Xuất hóa đơn VAT cho công ty"],
            "hoi_dap": [{"hoi": "Văn phòng nhiều máy khác hãng có nạp được không?",
                         "dap": "Được. Bạn gửi model các máy qua Zalo, Thành Đức tư vấn loại mực cho từng máy."},
                        {"hoi": "Giá nạp mực thế nào?",
                         "dap": "Giá báo theo model máy và số lượng. Bấm Yêu cầu báo giá hoặc nhắn Zalo để được báo."},
                        {"hoi": "Có xuất hóa đơn không?", "dap": "Có, Thành Đức xuất hóa đơn VAT."}],
            "noi_dung": ["## Nạp mực theo lịch, không chờ hết mực mới gọi",
                         "Mỗi văn phòng in một lượng khác nhau. Thành Đức ghi lại số trang và nhắc trước khi mực cạn, "
                         "để công việc không bị gián đoạn."],
        },
    },
    "SUA_MAY_THEO_QUAN": {
        "ten": "Sửa máy in tận nơi theo quận",
        "tom_tat": "Nhắm khách một khu vực cần sửa máy in gấp, thợ tới trong ngày.",
        "name": "Sửa máy in tận nơi {kv}", "goal": "DOANH_SO", "sp_thay": "máy in",
        "channels": ["WEB", "FACEBOOK", "GBP", "ZALO"],
        "message": "Máy in hỏng ở {kv}: gọi Thành Đức, thợ có mặt trong ngày, báo giá trước khi sửa.",
        "kpi_note": "Đếm cuộc gọi và Zalo từ landing (GA4 có mã chiến dịch), khách đọc mã giới thiệu.",
        "schedule": ["Tuần 1 | WEB | Đăng landing sửa máy in tận nơi {kv}",
                     "Tuần 1 | GBP | Bài Google Maps: sửa máy in tận nơi {kv} + link landing",
                     "Tuần 2 | FACEBOOK | Bài lỗi máy in hay gặp và cách xử lý tạm + link landing",
                     "Tuần 3 | FACEBOOK | Ảnh thật ca sửa gần đây ở {kv} (che thông tin khách)",
                     "Tuần 4 | GBP | Xin đánh giá Google từ khách vừa sửa xong"],
        "landing": {
            "tieu_de": "Sửa máy in tận nơi tại {kv}",
            "mo_ta": "Máy in kẹt giấy, in mờ, báo lỗi? Thợ Thành Đức có mặt trong ngày, kiểm tra và báo giá trước khi sửa.",
            "loi_ich": ["Thợ có mặt trong ngày", "Kiểm tra và báo giá trước khi sửa, đồng ý mới làm",
                        "Sửa được nhiều hãng: HP, Canon, Brother, Epson", "Linh kiện có sẵn tại cửa hàng Bình Tân"],
            "hoi_dap": [{"hoi": "Thợ tới khi nào?", "dap": "Thợ có mặt trong ngày tại khu vực của bạn."},
                        {"hoi": "Không sửa thì có mất phí không?",
                         "dap": "Thợ báo giá trước. Bạn gọi hoặc nhắn Zalo để được tư vấn cụ thể."},
                        {"hoi": "Sửa xong có bảo hành không?", "dap": "Có, thợ ghi rõ phần bảo hành khi sửa xong."}],
            "noi_dung": ["## Lỗi máy in hay gặp", "Kẹt giấy, in mờ, in sọc, báo lỗi mực, không nhận lệnh in. "
                         "Bạn chụp màn hình lỗi gửi qua Zalo để thợ chuẩn bị linh kiện trước khi tới."],
        },
    },
    "DAY_MA_HOP_MUC": {
        "ten": "Đẩy một mã hộp mực",
        "tom_tat": "Tập trung bán một mã hộp mực (tồn nhiều hoặc biên tốt) trên web, mạng xã hội và sàn.",
        "name": "Hộp mực {sp}", "goal": "DOANH_SO", "sp_thay": "hộp mực", "can_san_pham": True,
        "channels": ["WEB", "FACEBOOK", "ZALO", "SHOPEE", "TIKTOK"],
        "message": "{sp}: mực in rõ, đúng máy, bán cho khách toàn quốc; tại TP.HCM giao tận nơi trong ngày.",
        "kpi_note": "Đơn và báo giá có mã chiến dịch, khách đọc mã giới thiệu; so số bán 30 ngày trước.",
        "schedule": ["Tuần 1 | WEB | Đăng landing {sp}",
                     "Tuần 1 | FACEBOOK | Bài giới thiệu {sp} + bộ 5 ảnh sản phẩm + link landing",
                     "Tuần 2 | SHOPEE | Cập nhật tin đăng {sp} (ảnh, mô tả)",
                     "Tuần 2 | ZALO | Nhắn khách đang dùng máy hợp {sp} (người duyệt tin)",
                     "Tuần 3 | TIKTOK | Clip ngắn thay hộp mực {sp}",
                     "Tuần 4 | FACEBOOK | Bài nhắc + đánh giá khách đã dùng"],
        "landing": {
            "tieu_de": "{sp}: bán toàn quốc, giao tận nơi TP.HCM",
            "mo_ta": "Mực in rõ, đúng máy. Gọi hoặc nhắn Zalo để được tư vấn và báo giá theo số lượng.",
            "loi_ich": ["Tại TP.HCM giao tận nơi, thợ có mặt trong ngày", "Tư vấn đúng mã mực cho máy của bạn",
                        "Tại TP.HCM hỗ trợ lắp đặt và kiểm tra bản in", "Xuất hóa đơn VAT cho công ty"],
            "hoi_dap": [{"hoi": "Ở tỉnh có mua được không?",
                         "dap": "Được, Thành Đức bán cho khách toàn quốc. Phí và thời gian giao báo khi bạn gọi hoặc nhắn Zalo."},
                        {"hoi": "Máy của tôi có dùng được không?",
                         "dap": "Bạn gửi model máy qua Zalo, Thành Đức kiểm tra giúp trước khi giao."},
                        {"hoi": "Mua số lượng nhiều thì sao?", "dap": "Bấm Yêu cầu báo giá, ghi số lượng để được báo riêng."}],
            "noi_dung": [],
        },
    },
    "DAY_MA_SAN_PHAM": {
        "ten": "Đẩy một mã sản phẩm",
        "tom_tat": "Tập trung bán một mã máy in hoặc thiết bị (biên tốt, tồn chậm, hay được mua kèm) trên web và mạng xã hội.",
        "name": "Đẩy {sp}", "goal": "DOANH_SO", "sp_thay": "sản phẩm", "can_san_pham": True,
        "channels": ["WEB", "FACEBOOK", "ZALO", "GBP"],
        "message": "{sp}: tư vấn đúng nhu cầu văn phòng, bán cho khách toàn quốc; tại TP.HCM giao và lắp đặt tận nơi, "
                   "thợ có mặt trong ngày.",
        "kpi_note": "Đơn và báo giá có mã chiến dịch, khách đọc mã giới thiệu; so số bán 30 ngày trước.",
        "schedule": ["Tuần 1 | WEB | Đăng landing {sp}",
                     "Tuần 1 | FACEBOOK | Bài giới thiệu {sp} + bộ 5 ảnh sản phẩm + link landing",
                     "Tuần 2 | GBP | Bài Google Maps giới thiệu {sp} + link landing",
                     "Tuần 2 | ZALO | Nhắn khách đang hỏi máy cùng tầm (người duyệt tin)",
                     "Tuần 3 | FACEBOOK | Ảnh thật giao, lắp {sp} tại văn phòng khách + link landing",
                     "Tuần 4 | FACEBOOK | Bài nhắc + đánh giá khách đã dùng"],
        "landing": {
            "tieu_de": "{sp}: bán toàn quốc, giao tận nơi TP.HCM",
            "mo_ta": "Tư vấn đúng nhu cầu; tại TP.HCM giao và lắp đặt tận nơi. Gọi hoặc nhắn Zalo để được báo giá.",
            "loi_ich": ["Tại TP.HCM giao và lắp đặt tận nơi, thợ có mặt trong ngày", "Tư vấn đúng nhu cầu in của văn phòng",
                        "Hướng dẫn sử dụng và kiểm tra bản in khi giao", "Xuất hóa đơn VAT cho công ty"],
            "hoi_dap": [{"hoi": "Ở tỉnh có mua được không?",
                         "dap": "Được, Thành Đức bán cho khách toàn quốc. Phí và thời gian giao báo khi bạn gọi hoặc nhắn Zalo."},
                        {"hoi": "Máy này có hợp văn phòng tôi không?",
                         "dap": "Bạn nhắn Zalo số người dùng và lượng in mỗi tháng, Thành Đức tư vấn giúp."},
                        {"hoi": "Mua số lượng nhiều thì sao?", "dap": "Bấm Yêu cầu báo giá, ghi số lượng để được báo riêng."}],
            "noi_dung": [],
        },
    },
    "UU_DAI_THEO_MUA": {
        "ten": "Ưu đãi theo mùa",
        "tom_tat": "Chương trình ngắn theo dịp (cuối năm, tựu trường, sau Tết). Mức ưu đãi báo khi khách gọi, không ghi trên web.",
        "name": "Ưu đãi mùa {sp}", "goal": "DOANH_SO", "sp_thay": "máy in và mực in",
        "channels": ["WEB", "FACEBOOK", "ZALO", "GBP"],
        "message": "Dịp này Thành Đức có ưu đãi riêng cho {sp}: khách đọc mã giới thiệu khi gọi để được báo ưu đãi.",
        "kpi_note": "Khách đọc mã giới thiệu, báo giá và đơn có mã chiến dịch trong thời gian chương trình.",
        "schedule": ["Tuần 1 | WEB | Đăng landing ưu đãi mùa",
                     "Tuần 1 | ZALO | Nhắn khách cũ thông báo chương trình (người duyệt tin)",
                     "Tuần 1 | FACEBOOK | Bài thông báo chương trình + link landing",
                     "Tuần 2 | GBP | Bài Google Maps về chương trình",
                     "Tuần 3 | FACEBOOK | Bài nhắc: chương trình sắp kết thúc",
                     "Tuần 4 | ZALO | Nhắc khách đã hỏi chưa chốt (người duyệt tin)"],
        "landing": {
            "tieu_de": "Ưu đãi theo mùa cho {sp}",
            "mo_ta": "Chương trình có hạn. Gọi hoặc nhắn Zalo và đọc mã giới thiệu để được báo ưu đãi.",
            "loi_ich": ["Ưu đãi riêng khi đọc mã giới thiệu", "Thợ có mặt trong ngày",
                        "Tư vấn đúng máy, đúng mực cho văn phòng", "Xuất hóa đơn VAT cho công ty"],
            "hoi_dap": [{"hoi": "Ưu đãi áp dụng thế nào?",
                         "dap": "Bạn gọi hoặc nhắn Zalo, đọc mã giới thiệu trên trang để được báo ưu đãi."},
                        {"hoi": "Chương trình đến khi nào?", "dap": "Đến hết ngày kết thúc ghi trên trang."}],
            "noi_dung": [],
        },
    },
}


def _fill(value, sp: str, kv: str):
    if isinstance(value, str):
        return value.replace("{sp}", sp).replace("{kv}", kv)
    if isinstance(value, list):
        return [_fill(v, sp, kv) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, sp, kv) for k, v in value.items()}
    return value


def next_monday(today: date | None = None) -> date:
    from .planner import next_monday as nm
    from .web_publish import today_vn
    return nm(today or today_vn())


def create_from(session: Session, user: User, client_id: int, form: dict, getlist=None) -> "campaigns.Campaign":
    getlist = getlist or (lambda k: [])
    key = form.get("mau", "")
    t = TEMPLATES.get(key)
    if t is None:
        raise BusinessError("INVALID", "Chọn một mẫu chiến dịch.", status=400)
    ids = [int(x) for x in getlist("product_ids") if str(x).isdigit()]
    first = session.get(Product, ids[0]) if ids else None
    if first is not None and first.client_id != client_id:
        first = None
    if t.get("can_san_pham") and first is None:
        raise BusinessError("INVALID", f"Mẫu \"{t['ten']}\" cần chọn sản phẩm.", status=400)
    sp = (first.name if first is not None else t["sp_thay"])[:80]
    kv = " ".join((form.get("khu_vuc") or "").split())[:60] or DEFAULT_AREA
    raw_start = (form.get("start_date") or "").strip()
    try:
        start = date.fromisoformat(raw_start) if raw_start else next_monday()
    except ValueError:
        raise BusinessError("INVALID", "Ngày bắt đầu chưa đúng (chọn ngày).", status=400)
    filled = _fill(t, sp, kv)
    c = campaigns.create(session, user, client_id, {
        "name": filled["name"][:200], "goal": t["goal"], "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=WEEKS * 7 - 1)).isoformat(), "ref_code": form.get("ref_code", ""),
        "kpi_khach_hoi": form.get("kpi_khach_hoi", ""), "kpi_don": form.get("kpi_don", ""),
        "note": f"Tạo từ mẫu: {t['ten']}."},
        lambda k: [str(i) for i in ids] if k == "product_ids" else (t["channels"] if k == "channels" else []))
    made_by = f"Mẫu: {t['ten']}"
    campaigns.add_plan(session, c, {"message": filled["message"], "schedule": "\n".join(filled["schedule"]),
                                    "kpi_note": filled["kpi_note"], "cost_note": "AI trong gói, không chạy quảng cáo."},
                       made_by)
    d, _ = campaign_landing.clean(filled["landing"], strict=True)
    d["slug"] = campaign_landing.free_slug(session, client_id, campaign_landing.slugify(c.name))
    c.landing = {"data": d, "status": "NHAP", "made_by": made_by, "warn": []}
    audit.log(session, user.id, "campaign.from_template", c.client_id, campaign_id=c.id, mau=key)
    session.commit()
    return c
