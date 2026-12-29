"""Bài viết: lịch tháng, máy trên Z2 viết (không tốn API), quét trùng trước khi viết, duyệt hai lớp, đăng lên web.

Vòng đời: Ý tưởng → Có nháp → Nhóm đã duyệt → Chờ khách duyệt → (Khách yêu cầu sửa → Có nháp ...) → Đã duyệt
→ Đã lên web, chờ đăng (hẹn ngày) / Đã đăng. Khách nội bộ: Có nháp → Duyệt và đăng (một lần bấm).
Không có đường tắt nào đưa bài chưa có người duyệt lên web.
"""
import re
import secrets
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session, selectinload

from . import audit, bundles, internal_links, markdown, permissions, publications, safety_rules, web_index
from .clients import brand_brief, get_client, price_ok
from .errors import BusinessError
from .models import CHANNELS, WRITERS, Client, ContentEvent, ContentItem, Keyword, User, WebConnection, WorkerHeartbeat
from .web_publish import WordPress, decrypt, encrypt, today_vn

_VN = timezone(timedelta(hours=7))  # giờ Việt Nam

EDITABLE = {"IDEA", "DRAFT", "TEAM_OK", "CHANGES"}


def _event(item: ContentItem, actor: str, action: str, note: str = "") -> None:
    item.events.append(ContentEvent(actor=actor, action=action, note=note))


def _parse_date(value: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BusinessError("BAD_DATE", "Sai định dạng ngày.")


def get_item(session: Session, user: User, item_id: int) -> ContentItem:
    item = session.get(ContentItem, item_id)
    if item is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy bài.", status=404)
    get_client(session, user, item.client_id)  # kiểm tra quyền xem khách
    return item


def _keyword_of(session: Session, client_id: int, keyword_id) -> Keyword | None:
    """Từ khóa gắn vào bài: phải là từ khóa của đúng khách này."""
    if not keyword_id:
        return None
    kw = session.get(Keyword, int(keyword_id)) if str(keyword_id).isdigit() else None
    if kw is None or kw.client_id != client_id:
        raise BusinessError("NOT_FOUND", "Không tìm thấy từ khóa này của khách.")
    return kw


def create_item(session: Session, user: User, client_id: int, title: str, channel: str = "WEB",
                planned_date: str = "", keyword_id: int | None = None, request_note: str = "",
                update_ref: str = "", update_source: str = "") -> ContentItem:
    client = get_client(session, user, client_id)
    kw = _keyword_of(session, client.id, keyword_id)
    title = " ".join((title or "").split())
    if not title and kw is not None:  # chỉ chọn từ khóa: lấy từ khóa làm chủ đề
        title = kw.keyword[:1].upper() + kw.keyword[1:]
    if not title:
        raise BusinessError("TITLE_REQUIRED", "Cần nhập chủ đề hoặc chọn từ khóa cho bài.")
    if channel not in CHANNELS:
        raise BusinessError("BAD_CHANNEL", "Kênh không hợp lệ.")
    item = ContentItem(client_id=client.id, title=title[:300], channel=channel, planned_date=_parse_date(planned_date),
                       keyword_id=kw.id if kw else None, request_note=(request_note or "").strip(),
                       update_ref=update_ref, update_source=update_source)
    if kw is not None and kw.status == "NEW":
        kw.status = "CHOSEN"
    _event(item, user.full_name, "Tạo bài cập nhật bài cũ trên web" if update_ref else "Tạo ý tưởng")
    # Quét trùng với bài đang có trên web khách và bài trong app trước khi cho máy viết.
    web_index.sync_if_stale(session, client)
    # Bài cập nhật cố ý trùng với bài cũ nên không quét trùng.
    dups = [] if update_ref else [m for m in web_index.similar(session, client.id, item.title) if m.is_dup]
    if dups:
        item.dup_note = "\n".join(f"{m.title} ({m.where})" for m in dups)[:2000]
        _event(item, "Quét trùng", "Có thể trùng, chưa cho máy viết", item.dup_note)
    elif client.auto_write:  # tự động: bài mới vào hàng chờ, máy trên Z2 tự viết
        item.ai_status, item.ai_changed_at = "QUEUED", func.now()
        _event(item, user.full_name, f"Tự gửi {WRITERS[client.ai_writer]} viết")
    session.add(item)
    session.flush()
    audit.log(session, user.id, "content.create", client.id, content_id=item.id)
    session.commit()
    return item


def month_items(session: Session, user: User, client_id: int, month: str) -> tuple[date, list[ContentItem], list[ContentItem]]:
    """Bài trong tháng (theo ngày dự kiến) và bài chưa xếp ngày."""
    client = get_client(session, user, client_id)
    try:
        y, m = (int(x) for x in month.split("-")) if month else (date.today().year, date.today().month)
        first = date(y, m, 1)
    except ValueError:
        raise BusinessError("BAD_MONTH", "Tháng phải dạng 2026-12.")
    last = date(first.year, first.month, monthrange(first.year, first.month)[1])
    base = select(ContentItem).where(ContentItem.client_id == client.id)
    planned = session.scalars(base.where(ContentItem.planned_date.between(first, last))
                              .order_by(ContentItem.planned_date, ContentItem.id)).all()
    unplanned = session.scalars(base.where(ContentItem.planned_date.is_(None))
                                .where(ContentItem.status != "PUBLISHED").order_by(ContentItem.id)).all()
    return first, list(planned), list(unplanned)


def _fold(text: str) -> str:
    """Chữ thường, bỏ dấu tiếng Việt: gõ "nap muc" vẫn tìm ra "Nạp mực"."""
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    return " ".join("".join(ch for ch in t if unicodedata.category(ch) != "Mn").split())


def search_items(session: Session, user: User, client_id: int, q: str, limit: int = 300) -> list[ContentItem]:
    """Tìm bài của khách theo tiêu đề hoặc từ khóa, mọi tháng, không phân biệt dấu. Mới nhất trước."""
    client = get_client(session, user, client_id)
    words = _fold(q).split()
    if not words:
        return []
    rows = session.scalars(select(ContentItem).where(ContentItem.client_id == client.id)
                           .options(selectinload(ContentItem.keyword))).all()
    found = [it for it in rows
             if all(w in _fold(it.title + " " + (it.keyword.keyword if it.keyword else "")) for w in words)]
    found.sort(key=lambda it: (it.planned_date or date.max, it.id), reverse=True)
    return found[:limit]


def update_plan(session: Session, user: User, item_id: int, title: str, channel: str, planned_date: str,
                request_note: str, keyword_id=None) -> ContentItem:
    """keyword_id: None = giữ từ khóa đang gắn, "" hoặc 0 = bỏ gắn, mã = gắn từ khóa đó (đổi lúc nào cũng được)."""
    item = get_item(session, user, item_id)
    if channel not in CHANNELS:
        raise BusinessError("BAD_CHANNEL", "Kênh không hợp lệ.")
    if item.purpose == "QUANG_BA" and channel not in ("FACEBOOK", "ZALO"):
        raise BusinessError("BAD_CHANNEL", "Bài quảng bá trang sản phẩm chỉ đăng Facebook hoặc Zalo, không thành bài web mới.")
    title = " ".join((title or "").split())
    if not title:
        raise BusinessError("TITLE_REQUIRED", "Cần nhập tiêu đề.")
    if item.status not in EDITABLE and (title != item.title or channel != item.channel):
        raise BusinessError("LOCKED", "Bài đã gửi duyệt hoặc đã duyệt: muốn đổi tiêu đề hay kênh thì bấm "
                                      "\"Đưa về nháp\" trước.")
    renamed = title[:300] != item.title
    item.title, item.channel = title[:300], channel
    item.planned_date = _parse_date(planned_date)
    item.request_note = (request_note or "").strip()
    if keyword_id is not None and str(keyword_id).strip() != str(item.keyword_id or ""):
        kw = _keyword_of(session, item.client_id, str(keyword_id).strip() or None)
        item.keyword_id = kw.id if kw else None
        if kw is not None and kw.status == "NEW":
            kw.status = "CHOSEN"
        _event(item, user.full_name, f"Gắn từ khóa \"{kw.keyword}\"" if kw else "Bỏ gắn từ khóa")
    if renamed and item.dup_note and not item.body and not item.ai_status:
        # Đổi chủ đề sau cảnh báo trùng: quét lại, hết trùng thì cho máy viết như bài mới.
        dups = [m for m in web_index.similar(session, item.client_id, item.title, exclude_item_id=item.id) if m.is_dup]
        item.dup_note = "\n".join(f"{m.title} ({m.where})" for m in dups)[:2000]
        if not dups and item.client.auto_write:
            item.ai_status, item.ai_error, item.ai_changed_at = "QUEUED", "", func.now()
            _event(item, user.full_name, f"Đổi chủ đề, hết trùng: tự gửi {WRITERS[item.client.ai_writer]} viết")
    session.commit()
    return item


# ---------- Soạn bằng AI ----------

_LENGTH = {"WEB": "khoảng 900–1.300 chữ", "FACEBOOK": "khoảng 120–220 chữ", "ZALO": "khoảng 80–150 chữ",
           "GOOGLE": "khoảng 80–150 chữ (Google Business giới hạn 1.500 ký tự)"}


# Bài Google Business đăng tay (11/12/2026, theo tài liệu "Mẫu đăng tay Google Business"): Google hay từ chối bài có số
# điện thoại trong nội dung; khách gọi bằng nút "Gọi ngay" của bài. Giá được ghi (anh bỏ quy tắc giấu giá 11/12).
GOOGLE_RULES = [
    "- Bài \"Thông tin cập nhật\" trên hồ sơ Google Maps của cửa hàng: 3–5 câu ngắn, câu đầu nêu đúng vấn đề khách gặp.",
    "- TUYỆT ĐỐI không ghi số điện thoại, không ghi link trong nội dung. Kết bằng \"Bấm Gọi ngay để ...\"",
    "  (người đăng sẽ gắn nút Gọi ngay hoặc Tìm hiểu thêm).",
    "- Không viết hoa cả câu, không biểu tượng cảm xúc, không hashtag. Thời gian thợ tới chỉ ghi \"có mặt trong ngày\".",
    "- Chỉ nêu dòng máy, khu vực, dịch vụ có trong thông tin thương hiệu hoặc bài web được chia sẻ; không bịa ưu đãi.",
]
# 27/12/2026 anh Tuấn: thôi để chỗ trống [điền giá] (bài nào cũng phải chờ anh điền tay); không có giá thật thì mời gọi.
GOOGLE_PRICE = ("- GIÁ: chỉ ghi con số có sẵn trong yêu cầu thêm hoặc bài web được chia sẻ, KHÔNG tự đoán giá. Không có giá "
                "thật thì KHÔNG ghi dòng giá, không để chỗ trống giá: mời khách bấm Gọi ngay để được báo giá.")


def google_rules(client, from_plan: bool = False) -> list[str]:
    if from_plan:  # mỗi ngày một bài (ONE giao, hoặc Đội AI tự soạn): để chỗ trống giá thì ngày nào anh cũng phải điền tay (24/12/2026)
        return GOOGLE_RULES + ["- KHÔNG ghi giá, không để chỗ trống giá: mời khách bấm Gọi ngay để được báo giá."]
    return GOOGLE_RULES + ([GOOGLE_PRICE] if price_ok(client) else ["- Không ghi giá (thương hiệu cấm nói giá)."])


def build_prompt(item: ContentItem) -> str:
    """Yêu cầu gửi cho máy viết trên Z2 (Codex hoặc Claude, gói có sẵn, không tốn API). Kèm hồ sơ thương hiệu để AI viết đúng giọng."""
    from .chat_import import PLACEHOLDER, topic
    from_chat = bool(item.chat_source)
    kw = item.keyword.keyword if item.keyword else item.title
    if from_chat and item.title == PLACEHOLDER:
        kw = item.keyword.keyword if item.keyword else "(tự chọn cụm từ khách hay gõ trên Google cho vấn đề này)"
    lines = [
        "Anh/chị là người viết nội dung marketing tiếng Việt cho một doanh nghiệp có cửa hàng ở TP.HCM. "
        "Nơi bán hàng và nơi thợ tới tận nơi: theo đúng thông tin thương hiệu dưới đây.",
        "",
        "THÔNG TIN THƯƠNG HIỆU:",
        brand_brief(item.client),
        "",
        "VIỆC CẦN LÀM:",
        f"- Kênh: {CHANNELS[item.channel]}",
        f"- Chủ đề: {item.title}" if not (from_chat and item.title == PLACEHOLDER)
        else "- Chủ đề: tự đặt tiêu đề theo kết luận của cuộc trò chuyện bên dưới (đúng điều khách hay tìm trên Google)",
        f"- Từ khóa chính: {kw}",
        f"- Độ dài: {_LENGTH[item.channel]}" if not from_chat
        else "- Độ dài: đủ để giữ toàn bộ nội dung đã chốt (không cắt cho ngắn), thường 1.000–2.500 chữ",
    ]
    if item.request_note:
        lines.append(f"- Yêu cầu thêm: {item.request_note}")
    if item.update_ref:
        lines += ["", "ĐÂY LÀ BÀI CẬP NHẬT một bài đang có trên web (bản mới sẽ thay nội dung bài cũ, giữ nguyên đường dẫn):",
                  "- Giữ những ý đúng và hữu ích của bài cũ, sửa chỗ lỗi thời, bổ sung phần còn thiếu theo yêu cầu thêm ở trên.",
                  "- Viết lại thành một bài hoàn chỉnh, không ghi kiểu \"bài đã được cập nhật\".",
                  "", "BÀI CŨ ĐANG CÓ TRÊN WEB:", item.update_source or "(không lấy được chữ bài cũ)", ""]
    if from_chat:
        lines += ["", "NGUỒN: CUỘC TRÒ CHUYỆN VỚI CHATGPT (người trong công ty hỏi, sửa đi sửa lại tới khi ra kết quả).",
                  "Xuất thành MỘT bài web hoàn chỉnh từ các câu trả lời cuối cùng đã chốt:",
                  "- GIỮ TOÀN BỘ nội dung các câu trả lời đã chốt: mọi bước, mọi lưu ý, mọi bảng, mọi hình, mọi sơ đồ. "
                  "Không tóm tắt, không cắt ý. Chỉ bỏ phần hỏi qua hỏi lại, câu chào, các cách đã thử nhưng sai hoặc bị "
                  "người hỏi bác bỏ, các bản cũ đã được sửa lại ở phía sau (giữ bản sửa sau cùng).",
                  "- KIỂM TRA TÍNH CHÍNH XÁC: thông tin kỹ thuật sai thì sửa cho đúng; không chắc chắn thì bỏ, không bịa "
                  "thêm. Mã máy, mã mực, thông số chỉ ghi khi cuộc chat đã chốt rõ.",
                  "- CHUẨN SEO: tiêu đề chứa cụm từ khách hay tìm; đoạn đầu trả lời ngay vấn đề; chia mục ## và ### rõ "
                  "ràng; câu ngắn; từ khóa xuất hiện tự nhiên. Sự cố / lỗi máy thì theo bố cục Triệu chứng → Nguyên nhân "
                  "→ Cách xử lý (từng bước) → Khi nào nên gọi thợ, nhưng vẫn giữ đủ nội dung gốc.",
                  "- BẢNG: giữ nguyên mọi bảng, viết dạng bảng Markdown (| cột | cột | rồi dòng |---|---|).",
                  "- HÌNH ĐÚNG VỊ TRÍ: mỗi dòng [HÌNH TRONG CHAT: ...] trong cuộc chat → một dòng riêng [ẢNH: mô tả ngắn "
                  "nội dung hình] đặt đúng chỗ tương ứng trong bài (ngay dưới tiêu đề phụ hoặc bước liên quan). "
                  "Có mục \"HÌNH ANH TẢI KÈM\" thì dùng ảnh thật đó: một dòng riêng ![mô tả hình có từ khóa](thu-vien:MÃ) "
                  "đúng mã đã cho, đặt ở chỗ hình đó minh họa; mỗi ảnh dùng một lần.",
                  "- SƠ ĐỒ KỸ THUẬT: sơ đồ trong cuộc chat (vẽ bằng ký tự, mermaid, khối code, mô tả luồng / cấu tạo) → một "
                  "dòng riêng [ẢNH: Sơ đồ <tên>: <liệt kê đủ các khối, mũi tên, nhãn theo thứ tự>] đặt đúng chỗ; app sẽ "
                  "tự vẽ sơ đồ. Không dùng khối code ``` trong bài.",
                  "- Không nhắc tới ChatGPT, AI hay cuộc trò chuyện; viết như kinh nghiệm thực tế của kỹ thuật viên "
                  "công ty.",
                  ("- Giá: chỉ giữ con số giá cuộc chat nói rõ, không tự đoán; " if price_ok(item.client)
                   else "- Không ghi giá, kể cả khi cuộc chat có nói giá. ")
                  + "Thời gian thợ tới nơi chỉ ghi \"có mặt trong ngày\".",
                  "- Cuối bài mời khách gọi thợ / nhắn Zalo theo thông tin thương hiệu.",
                  "", "=== CUỘC TRÒ CHUYỆN ===", item.chat_source, "=== HẾT CUỘC TRÒ CHUYỆN ===", ""]
    if item.status == "CHANGES" and item.client_feedback and item.body:
        lines += ["", "ĐÂY LÀ BẢN SỬA. Khách đã đọc bản dưới đây và góp ý:", item.client_feedback,
                  "Giữ những phần khách không nhắc tới, sửa đúng theo góp ý.", "", "BẢN KHÁCH ĐÃ ĐỌC:",
                  f"TIÊU ĐỀ: {item.title}", item.body, ""]
    from .cross_check import rewrite_lines
    lines += rewrite_lines(item)
    from .stuck_fix import prompt_lines as stuck_lines
    lines += stuck_lines(item)  # tự gỡ bài kẹt: bỏ câu bảo hành, ảnh sai máy, viết theo thông số web mới
    if item.channel == "WEB":
        lines += [
            "- Viết cho người đang tìm trên Google: trả lời đúng câu hỏi của họ ngay đoạn đầu, rồi mới giới thiệu dịch vụ.",
            "- Dùng từ khóa chính tự nhiên trong tiêu đề, đoạn đầu và 1–2 tiêu đề phụ. Không nhồi từ khóa.",
            "- Chia mục bằng tiêu đề phụ (## ...), có danh sách gạch đầu dòng khi liệt kê, đoạn văn ngắn.",
            "- Cuối bài có lời mời liên hệ theo thông tin thương hiệu.",
        ]
        from .post_photos import PHOTOS_HEAD
        lines += [
            f"- Ảnh: chỉ dùng đúng các ảnh thật ở mục \"{PHOTOS_HEAD}\" trong yêu cầu thêm, mỗi ảnh một dòng riêng "
            "![mô tả ảnh có từ khóa](thu-vien:MÃ) đúng mã đã cho. Không thêm dòng [ẢNH: ...], không tự nghĩ ra ảnh khác.",
        ] if PHOTOS_HEAD in (item.request_note or "") else [
            "- Đánh dấu 1–2 chỗ nên có ảnh minh họa bằng một dòng riêng dạng [ẢNH: mô tả ngắn ảnh nên có], "
            "đặt ngay dưới tiêu đề phụ liên quan. Không tự chèn ảnh hay link ảnh; người duyệt sẽ chọn ảnh thật.",
        ] if not from_chat else [
            "- Ảnh và sơ đồ: làm đúng mục HÌNH ĐÚNG VỊ TRÍ và SƠ ĐỒ KỸ THUẬT ở trên. Cuộc chat không có hình nào thì "
            "đánh dấu 1–2 chỗ [ẢNH: mô tả] dưới tiêu đề phụ liên quan.",
        ]
    elif item.channel == "GOOGLE":
        from .daily_posts import is_daily_item
        lines += google_rules(item.client, bool(item.one_plan_id) or is_daily_item(item))
    elif item.channel == "ZALO":
        lines += ["- Bài viết trên trang Zalo OA của cửa hàng: rút gọn ý chính, câu ngắn dễ đọc trên điện thoại, "
                  "có thể chia 2–3 đoạn hoặc gạch đầu dòng, 1–2 biểu tượng cảm xúc là đủ.",
                  "- TUYỆT ĐỐI không ghi giá, kể cả khi bài web có giá: mời khách bấm link đọc bài đầy đủ hoặc nhắn OA "
                  "để được báo giá.",
                  "- Không chèn ảnh (ảnh bìa app tự gắn). Thời gian thợ tới nơi chỉ ghi \"có mặt trong ngày\"."]
    else:
        lines += ["- Câu ngắn, dễ đọc trên điện thoại, 1–3 biểu tượng cảm xúc là đủ, kết bằng lời mời liên hệ."]
    if item.product_ref:
        from .product_post import prompt_lines
        lines += prompt_lines(item)
    session = object_session(item)
    related = web_index.similar(session, item.client_id, topic(item), exclude_item_id=item.id, web_only=True) \
        if session is not None else []
    if item.update_ref:  # chính bài đang được cập nhật không tính là "bài khác đã có"
        old = item.request_note.rsplit("Bài cũ: ", 1)[-1].strip().rstrip("/")
        related = [m for m in related if m.link.rstrip("/") != old]
    if related:
        lines += ["", "BÀI ĐÃ CÓ TRÊN WEB CỦA KHÁCH (gần chủ đề này):"]
        lines += [f"- {m.title}: {m.link}" for m in related]
        lines += ["- Không viết lặp lại nội dung các bài trên; tìm góc khác, trả lời câu hỏi khác."]
    links = internal_links.candidates(session, item.client_id, topic(item)) \
        if session is not None and item.channel == "WEB" else []
    if links:
        lines += ["", "LIÊN KẾT NỘI BỘ (trang có sẵn trên web của khách, dùng để dẫn link):"]
        lines += [f"- {m.title} ({m.where.split(' · ')[-1].lower()}): {m.link}" for m in links]
        lines += ["- Chèn 2–4 link Markdown [chữ mô tả](link) tới các trang trên, đặt ở chỗ thật sự liên quan trong bài.",
                  "- Chữ gắn link mô tả đúng trang đích (vd. \"nạp mực máy in Brother\"), không dùng \"bấm vào đây\", "
                  "\"xem thêm\".",
                  "- CHỈ dùng đúng các link trong danh sách này, không tự nghĩ ra link khác. Mỗi link chỉ dùng một lần."]
    lines += [
        "- Không bịa thông tin, con số, giá, chính sách không có trong phần thương hiệu.",
        "- Không để ô, chỗ trống chờ người điền giá: không có giá thật thì mời khách liên hệ để được báo giá.",
        "- Tuân thủ tuyệt đối mục \"Tuyệt đối không viết\".",
        "",
        "TRẢ VỀ ĐÚNG MẪU SAU (không thêm lời bình):",
        "TIÊU ĐỀ: <tiêu đề bài>",
    ]
    if item.channel == "WEB":
        lines.append("MÔ TẢ: <mô tả 140–160 ký tự cho Google>")
    lines.append("NỘI DUNG:\n<nội dung, định dạng Markdown>")
    return "\n".join(lines)


def parse_ai_result(text: str) -> tuple[str, str, str]:
    """Tách TIÊU ĐỀ / MÔ TẢ / NỘI DUNG từ kết quả AI. Không theo mẫu thì coi cả đoạn là nội dung."""
    text = (text or "").replace("\r\n", "\n").strip()
    title = desc = ""
    m = re.search(r"^\**\s*TI[ÊE]U Đ[ỀE]\s*\**\s*:\s*(.+)$", text, flags=re.M | re.I)
    if m:
        title = m.group(1).strip(" *#")
    m = re.search(r"^\**\s*M[ÔO] T[ẢA]\s*\**\s*:\s*(.+)$", text, flags=re.M | re.I)
    if m:
        desc = m.group(1).strip(" *")
    m = re.search(r"^\**\s*N[ỘO]I DUNG\s*\**\s*:\s*\n?", text, flags=re.M | re.I)
    body = text[m.end():].strip() if m else text
    if not m and title:
        body = re.sub(r"^\**\s*(TI[ÊE]U Đ[ỀE]|M[ÔO] T[ẢA])\s*\**\s*:.*$\n?", "", text, flags=re.M | re.I).strip()
    return title, desc, body


def _apply_body(item: ContentItem, actor: str, pasted: str = "", title: str | None = None,
                meta: str | None = None, body: str | None = None, action: str = "") -> None:
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới sửa.")
    if pasted.strip():
        t, d, b = parse_ai_result(pasted)
        title, meta, body = t or item.title, d or item.meta_description, b
        action = action or "Dán bài AI soạn"
    else:
        action = action or "Sửa nội dung"
    if not (body or "").strip():
        raise BusinessError("BODY_REQUIRED", "Chưa có nội dung bài.")
    item.title = " ".join((title or item.title).split())[:300]
    item.meta_description = " ".join((meta or "").split())[:300]
    item.body = body.strip()
    was = item.status
    item.status = "DRAFT"
    _event(item, actor, action + (" (bài quay về Có nháp)" if was == "TEAM_OK" else ""))


def set_body(session: Session, user: User, item_id: int, pasted: str = "", title: str | None = None,
             meta: str | None = None, body: str | None = None) -> ContentItem:
    """Dán kết quả AI (pasted) hoặc sửa tay từng ô. Sửa bài đã qua nhóm duyệt thì bài quay về Có nháp.
    Người sửa tay thì việc đang nhờ Codex (nếu có) bị hủy để Codex không ghi đè."""
    item = get_item(session, user, item_id)
    _apply_body(item, user.full_name, pasted, title, meta, body)
    if item.ai_status in ("QUEUED", "RUNNING"):
        _event(item, user.full_name, "Hủy việc nhờ máy viết (đã sửa tay)")
    item.ai_status, item.ai_error = None, ""
    session.commit()
    return item


# ---------- Máy trên Z2 viết bài: Codex (gói ChatGPT) hoặc Claude Code (gói Claude), không tốn API ----------

AI_STUCK_MINUTES = 20  # đang viết quá lâu (máy chết giữa chừng) thì đưa lại vào hàng chờ
MACHINES = {"codex": "CODEX", "claude": "CLAUDE"}  # tên máy trong script trên Z2 -> máy viết


def writer_of(item: ContentItem) -> str:
    return item.ai_writer or item.client.ai_writer or "CODEX"


def _actor(writer: str) -> str:
    return "Claude (Z2)" if writer == "CLAUDE" else "Codex (Z2)"


def queue_ai(session: Session, user: User, item_id: int, writer: str = "") -> ContentItem:
    """Gửi bài cho máy trên Z2 viết. writer trống thì theo máy mặc định của khách."""
    item = get_item(session, user, item_id)
    if writer and writer not in WRITERS:
        raise BusinessError("BAD_WRITER", "Máy viết không hợp lệ.")
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới nhờ viết lại.")
    if item.ai_status in ("QUEUED", "RUNNING"):
        raise BusinessError("ALREADY_QUEUED", "Bài này đang chờ máy viết rồi.")
    item.ai_writer = writer or None
    item.ai_status, item.ai_error, item.ai_changed_at = "QUEUED", "", func.now()
    item.dup_note = ""  # người đã xem cảnh báo trùng và vẫn cho viết
    name = WRITERS[writer_of(item)]
    _event(item, user.full_name, f"Gửi {name} viết" if not item.body else f"Gửi {name} viết lại")
    session.commit()
    return item


def cancel_ai(session: Session, user: User, item_id: int) -> ContentItem:
    item = get_item(session, user, item_id)
    if item.ai_status:
        item.ai_status, item.ai_error = None, ""
        if (item.qc or {}).get("tu_go", {}).get("dang"):  # anh hủy lượt tự sửa: không tự gửi lại bài này nữa
            item.qc = {**item.qc, "tu_go": {**item.qc["tu_go"], "dang": False, "het": True, "n": 99}}
        _event(item, user.full_name, "Hủy việc nhờ máy viết")
        session.commit()
    return item


def worker_seen(session: Session, writer: str) -> datetime | None:
    may = next(k for k, v in MACHINES.items() if v == writer)
    hb = session.get(WorkerHeartbeat, f"{may}-z2")
    return hb.seen_at if hb else None


def ai_take_jobs(session: Session, may: str = "codex", limit: int = 3) -> list[dict]:
    """Máy trên Z2 hỏi việc: ghi nhận máy còn sống, nhận tối đa `limit` bài của đúng máy đó (chuyển sang Đang viết)."""
    writer = MACHINES.get(may)
    if writer is None:
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    from . import ai_gate
    if ai_gate.lane() == "CLI":  # máy gọi API (khóa của khách) không phải máy gói trên Z2: không ghi "máy còn sống"
        name = f"{may}-z2"
        hb = session.get(WorkerHeartbeat, name) or WorkerHeartbeat(name=name)
        hb.seen_at = func.now()
        session.add(hb)
    stuck = datetime.now(timezone.utc) - timedelta(minutes=AI_STUCK_MINUTES)
    session.execute(update(ContentItem).where(ContentItem.ai_status == "RUNNING", ContentItem.ai_changed_at < stuck)
                    .values(ai_status="QUEUED"))
    mine = func.coalesce(ContentItem.ai_writer, Client.ai_writer) == writer
    blocked = ai_gate.blocked_client_ids(session)
    items = session.scalars(select(ContentItem).join(Client, Client.id == ContentItem.client_id)
                            .where(ContentItem.ai_status == "QUEUED", mine, ContentItem.client_id.notin_(blocked))
                            .order_by(ContentItem.ai_changed_at, ContentItem.id).limit(limit)
                            .with_for_update(of=ContentItem, skip_locked=True)).all()
    jobs = []
    for item in items:
        if item.status not in EDITABLE:  # bài đã được duyệt/gửi khách trong lúc chờ: bỏ việc
            item.ai_status = None
            continue
        if not ai_gate.admit(session, item.client, "VIET_BAI", item.id):  # chính sách / ngân sách: để nằm chờ
            continue
        item.ai_status, item.ai_changed_at = "RUNNING", func.now()
        jobs.append({"id": item.id, "loai": "viet_bai", "ten": f"{item.client.code} · {item.title}",
                     "lenh": build_prompt(item)})
    session.commit()
    return jobs


def ai_submit(session: Session, item_id: int, text: str) -> ContentItem:
    item = session.get(ContentItem, item_id)
    if item is None or item.ai_status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Bài này không còn chờ máy viết (đã hủy hoặc đã có người sửa).", status=409)
    actor = _actor(writer_of(item))
    try:
        _apply_body(item, actor, pasted=text, action="Viết xong")
    except BusinessError as e:
        item.ai_status, item.ai_error = "FAILED", f"Kết quả {actor} không dùng được: {e.message}"
        session.commit()
        raise
    item.ai_status, item.ai_error = None, ""
    from .stuck_fix import after_write as stuck_after
    fixing = stuck_after(item)  # bài tự sửa: bỏ ảnh soát chéo đã chê, không tự chèn ảnh Thư viện
    if item.chat_source:  # bài nhập từ chat ChatGPT: gắn từ khóa + quét trùng theo tiêu đề máy vừa đặt
        from .chat_import import after_write
        after_write(session, item)
    if item.product_ref:  # bài giới thiệu sản phẩm: máy quên link trang sản phẩm thì thêm cuối bài
        from .product_post import ensure_link
        ensure_link(item)
    if item.channel == "WEB" and item.request_note:
        from .post_photos import ensure as ensure_photos, listed
        if listed(item):  # bài thêm ảnh từ cổng tải: đủ ảnh đã giao, bỏ ảnh "Không đăng"
            n = ensure_photos(session, item)
            if n:
                _event(item, "Tự động", f"Máy viết quên {n} ảnh chụp thật: app tự đặt vào chỗ hợp nhất")
    if item.channel == "WEB" and not fixing:
        from .inline_images import auto_fill
        n = auto_fill(session, item)
        if n:
            _event(item, "Tự động", f"Chèn {n} ảnh Thư viện vào chỗ gợi ý")
    if item.channel == "WEB" and item.client.auto_write:
        from .image_jobs import auto_featured, auto_slots
        if not item.images:
            auto_featured(item, session)  # có ảnh chụp thật hợp bài thì dùng ảnh thật trước (10/12/2026)
        auto_slots(item)  # chỗ [ẢNH] chưa có ảnh Thư viện khớp: nhờ vẽ, tối đa 2 ảnh
    from .cross_check import queue as queue_cross_check
    queue_cross_check(item)  # Đội AI: máy kia soát chéo
    session.commit()
    return item


def ai_fail(session: Session, item_id: int, reason: str) -> ContentItem:
    item = session.get(ContentItem, item_id)
    if item is None or item.ai_status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Bài này không còn chờ máy viết.", status=409)
    item.ai_status, item.ai_error = "FAILED", (reason or "Máy không viết được.")[:500]
    if (item.qc or {}).get("tu_go", {}).get("dang"):  # tự gỡ bài kẹt: máy lỗi thì thôi lượt này, bài chờ anh như cũ
        item.qc = {**item.qc, "tu_go": {**item.qc["tu_go"], "dang": False}}
    _event(item, _actor(writer_of(item)), "Không viết được", item.ai_error)
    session.commit()
    return item


# Giá: số + đơn vị tiền. "k" chỉ tính khi là số nguyên từ 2 chữ số (50k, 250k): "2.6k" là số trang mực in, không phải giá.
_PRICE = safety_rules.MONEY   # bộ luật an toàn dùng chung (app/safety_rules.py)
_MINUTES = re.compile(r"\d+\s*phút", re.I)


def checks(item: ContentItem) -> list[tuple[str, str]]:
    """Kiểm tra nhanh trước khi duyệt. Trả về [(mức, lời nhắc)], mức là ok hoặc warn."""
    out: list[tuple[str, str]] = []
    if not item.body:
        return out
    text = markdown.to_text(item.body)
    words = markdown.word_count(item.body)
    if item.channel == "WEB":
        out.append(("ok" if words >= 700 else "warn", f"Độ dài {words} chữ" + ("" if words >= 700 else ", bài web nên từ 700 chữ")))
        n = len(item.meta_description)
        out.append(("ok" if 120 <= n <= 165 else "warn", f"Mô tả Google {n} ký tự (nên 120–165)"))
        session = object_session(item)
        if session is not None:
            out += internal_links.check_body(session, item.client, item.body)
        pics, slots = markdown.image_refs(item.body), markdown.image_slots(item.body)
        if pics:
            out.append(("ok", f"Có {len(pics)} ảnh trong bài"))
        if slots:
            out.append(("warn", f"Còn {len(slots)} chỗ máy gợi ý chèn ảnh chưa có ảnh (đăng mà không chèn thì tự bỏ)"))
        if any(not alt for _, alt in pics):
            out.append(("warn", "Có ảnh trong bài chưa có chữ mô tả (alt)"))
    kw = item.keyword.keyword if item.keyword else ""
    if kw:
        from .clients import plain
        in_title = plain(kw) in plain(item.title)
        in_body = plain(kw) in plain(text)
        out.append(("ok" if in_title else "warn", "Từ khóa có trong tiêu đề" if in_title else "Từ khóa chưa có trong tiêu đề"))
        out.append(("ok" if in_body else "warn", "Từ khóa có trong bài" if in_body else "Từ khóa chưa có trong bài"))
    forbidden = (item.client.brand.forbidden if item.client.brand else "").lower()
    if "giá" in forbidden and _PRICE.search(text):
        out.append(("warn", f"Có vẻ có ghi giá (\"{_PRICE.search(text).group(0)}\") trong khi khách không cho ghi giá"))
    if safety_rules.PRICE_GAP.search(text):
        out.append(("warn", "Còn chỗ trống [điền giá]: điền giá thật trước khi đăng"))
    if "phút" in forbidden and _MINUTES.search(text):
        out.append(("warn", f"Có hứa thời gian tính bằng phút (\"{_MINUTES.search(text).group(0)}\")"))
    return out


# ---------- Duyệt ----------

def _need(item: ContentItem, *statuses: str) -> None:
    if item.status not in statuses:
        from .models import CONTENT_STATUSES
        raise BusinessError("BAD_STEP", f"Bài đang ở bước \"{CONTENT_STATUSES[item.status]}\", không làm được thao tác này.")


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def team_approve(session: Session, user: User, item_id: int, manual: bool = False) -> ContentItem:
    """manual=True: người bấm nút trên giao diện (không phải máy tự duyệt)."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    _need(item, "DRAFT")
    from .product_post import require_ready
    skipped = require_ready(item, owner_manual=manual and user.is_owner)
    item.status = "TEAM_OK"
    item.ai_status, item.ai_error = None, ""  # đã duyệt bản này thì không để Codex ghi đè
    _event(item, user.full_name, "Nhóm duyệt")
    if skipped:
        _event(item, user.full_name, "Chủ duyệt tay, bỏ qua cảnh báo model", skipped)
    session.commit()
    return item


def send_to_client(session: Session, user: User, item_id: int) -> ContentItem:
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    _need(item, "TEAM_OK")
    item.status = "CLIENT_REVIEW"
    item.review_token = secrets.token_urlsafe(24)
    item.client_feedback = ""
    _event(item, user.full_name, "Gửi khách duyệt")
    session.commit()
    return item


def approve_on_behalf(session: Session, user: User, item_id: int, note: str) -> ContentItem:
    """Khách duyệt qua Zalo/điện thoại, hoặc khách nội bộ: Chủ ghi nhận thay, bắt buộc ghi rõ cách khách duyệt."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    _need(item, "TEAM_OK", "CLIENT_REVIEW")
    note = (note or "").strip()
    if not note and item.client.package != "NOI_BO":
        raise BusinessError("NOTE_REQUIRED", "Ghi rõ khách duyệt bằng cách nào, ví dụ: \"Anh Nam duyệt qua Zalo 10/12\".")
    from .zalo_article import require_ok
    require_ok(session, item)  # bài Zalo OA không ghi giá (15/12/2026)
    from . import post_image
    if post_image.auto_posts(session, item, True):  # mọi bài đăng phải có ảnh sát nội dung, không có thì nhờ vẽ (15/12)
        post_image.require(session, item, user.full_name)
    item.status = "APPROVED"
    item.review_token = None
    _event(item, user.full_name, "Ghi nhận khách đã duyệt", note or "Khách nội bộ")
    from .studio import from_content
    from_content(session, item)
    bundles.approve(session, item, f"{user.full_name} (ghi nhận khách duyệt)")
    session.commit()
    if item.channel == "FACEBOOK":
        from .facebook import after_approve
        return after_approve(session, user, item)
    if item.channel == "ZALO":  # người bấm ghi nhận duyệt: OA đã nối thì đăng / chờ giờ đăng
        from .zalo_article import after_approve as zalo_after
        return zalo_after(session, user, item)
    return item


def _zalo_busy(item: ContentItem) -> None:
    """Bài Zalo OA đã gửi lên, Zalo đang xử lý: chưa cho sửa / ghi đã đăng tay (tránh đăng trùng, đếm trùng)."""
    if item.channel == "ZALO" and item.status == "ON_WEB_DRAFT":
        raise BusinessError("ZL_BUSY", "Bài đã gửi lên Zalo OA, Zalo đang xử lý. Chờ app ghi link bài (tối đa 1 giờ) "
                                       "rồi mới sửa; muốn gỡ thì ẩn bài ở trang Bài viết OA.")


def back_to_draft(session: Session, user: User, item_id: int) -> ContentItem:
    item = get_item(session, user, item_id)
    if item.status == "PUBLISHED" and item.update_ref and item.channel == "WEB":
        # bài cập nhật đã thay lên web: sửa lại rồi duyệt lần nữa sẽ thay tiếp (vẫn giữ bản gốc trước lần thay đầu)
        _owner(user)
    else:
        _need(item, "TEAM_OK", "CLIENT_REVIEW", "APPROVED", "ON_WEB_DRAFT")
    _zalo_busy(item)
    item.status = "DRAFT"
    item.review_token = None
    _event(item, user.full_name, "Đưa về nháp để sửa")
    session.commit()
    return item


DROPPABLE = ("IDEA", "DRAFT", "TEAM_OK", "CLIENT_REVIEW", "CHANGES")  # bài chưa lên web


def drop(session: Session, user: User, item_id: int, reason: str = "") -> ContentItem:
    """Bỏ bài chưa lên web (bài trùng, đổi ý): ẩn khỏi Lịch, không tự viết/soát/đăng nữa. Không xóa, Lấy lại được."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    if item.status not in DROPPABLE:
        raise BusinessError("BAD_STEP", "Chỉ bỏ được bài chưa lên web. Bài đã duyệt đăng thì đưa về nháp trước, "
                                        "bài đã đăng thì gỡ trên web.")
    reason = " ".join((reason or "").split())[:300]
    item.status, item.review_token = "DROPPED", None
    item.ai_status, item.ai_error = None, ""
    _event(item, user.full_name, "Bỏ bài", reason)
    audit.log(session, user.id, "content.drop", item.client_id, content_id=item.id, reason=reason)
    session.commit()
    return item


def restore(session: Session, user: User, item_id: int) -> ContentItem:
    """Lấy lại bài đã bỏ: về Có nháp (có nội dung) hoặc Ý tưởng, chờ người duyệt như thường."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    _need(item, "DROPPED")
    item.status, item.one_reason = "DRAFT" if item.body else "IDEA", ""
    _event(item, user.full_name, "Lấy lại bài đã bỏ")
    audit.log(session, user.id, "content.restore", item.client_id, content_id=item.id)
    session.commit()
    return item


def mark_published(session: Session, user: User, item_id: int, note: str = "") -> ContentItem:
    item = get_item(session, user, item_id)
    _need(item, "APPROVED", "ON_WEB_DRAFT")
    _zalo_busy(item)
    # Chưa ra ngoài thì phải đúng bộ đã duyệt. Đã lên web (chờ ngày đăng) thì chỉ ghi nhận theo bộ đã đưa lên.
    b = bundles.require_unchanged(session, item, user.full_name) if item.status == "APPROVED" \
        else (bundles.current(session, item) or bundles.approve(session, item, f"{user.full_name} (bài duyệt trước khi có bộ xuất bản)"))
    key = f"publish:bundle:{b.id}:{item.channel}:tay"
    if bundles.start(session, item.client_id, key, "MARK_PUBLISHED") is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã được ghi đã đăng theo đúng bản đã duyệt rồi.")
    item = get_item(session, user, item_id)
    item.status = "PUBLISHED"
    _event(item, user.full_name, "Đánh dấu đã đăng", (note or "").strip())
    publications.for_content(session, item, "DA_DANG", user.full_name, publications.url_in(note), level=3,
                             bundle_hash=b.hash)
    bundles.finish(session, key, {"by": user.full_name, "note": (note or "").strip()[:300]})
    session.commit()
    return item


def item_by_token(session: Session, token: str) -> ContentItem:
    item = session.scalar(select(ContentItem).where(ContentItem.review_token == token)) if token else None
    if item is None:
        raise BusinessError("NOT_FOUND", "Đường link duyệt không còn hiệu lực. Liên hệ người gửi để lấy link mới.", status=404)
    return item


def client_decide(session: Session, token: str, approve: bool, name: str, feedback: str) -> ContentItem:
    item = item_by_token(session, token)
    _need(item, "CLIENT_REVIEW")
    name = " ".join((name or "").split())[:120] or "Khách"
    feedback = (feedback or "").strip()
    if approve:
        item.status = "APPROVED"
        _event(item, f"{name} (khách)", "Khách duyệt qua link", feedback)
        from .studio import from_content
        from_content(session, item)
        bundles.approve(session, item, f"{name} (khách, qua link)")
    else:
        if not feedback:
            raise BusinessError("FEEDBACK_REQUIRED", "Anh/chị ghi giúp cần sửa chỗ nào.")
        item.status = "CHANGES"
        item.client_feedback = feedback
        _event(item, f"{name} (khách)", "Khách yêu cầu sửa", feedback)
    session.commit()
    return item


# ---------- Web ----------

def save_connection(session: Session, user: User, client_id: int, url: str, wp_user: str, password: str) -> WebConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    url = (url or "").strip().rstrip("/")
    if not url.startswith("https://"):
        raise BusinessError("BAD_URL", "Địa chỉ web phải bắt đầu bằng https://", field="wp_url")
    if not (wp_user or "").strip():
        raise BusinessError("USER_REQUIRED", "Cần tên đăng nhập WordPress.", field="wp_user")
    conn = session.get(WebConnection, client.id)
    password = " ".join((password or "").split())
    if conn is None:
        if not password:
            raise BusinessError("PASSWORD_REQUIRED", "Cần mật khẩu ứng dụng.", field="wp_password")
        conn = WebConnection(client_id=client.id, wp_url=url, wp_user=wp_user.strip(), wp_password_enc=encrypt(password))
        session.add(conn)
    else:
        conn.wp_url, conn.wp_user = url, wp_user.strip()
        if password:
            conn.wp_password_enc = encrypt(password)
    audit.log(session, user.id, "web.connection", client.id, url=url)
    session.commit()
    return conn


def wordpress_for(session: Session, client_id: int, http=None) -> WordPress:
    conn = session.get(WebConnection, client_id)
    if conn is None:
        raise BusinessError("NO_CONNECTION", "Khách này chưa có kết nối web. Vào \"Kết nối web\" để nhập.")
    return WordPress(conn.wp_url, conn.wp_user, decrypt(conn.wp_password_enc), client=http)


PUBLISH_FAILED = "Đăng lên web không được"


def publish_blockers(session: Session, item: ContentItem) -> list[tuple[str, str]]:
    """Vì sao bài web chưa lên web được (hoặc sắp không lên được): [(câu, link sửa)]. Rỗng là không vướng gì."""
    if item.channel != "WEB" or item.status == "PUBLISHED" or (item.purpose == "CAP_NHAT" and not item.update_ref):
        return []
    ready = item.status in ("APPROVED", "ON_WEB_DRAFT") or (item.status == "DRAFT" and item.client.package == "NOI_BO")
    if not ready:
        return []
    out = []
    base = f"/khach-hang/{item.client_id}"
    from .update_guard import for_item
    bad = for_item(session, item)
    if bad:
        out.append((bad, f"/bai/{item.id}#thanh-bai-moi"))
    if session.get(WebConnection, item.client_id) is None:
        out.append(("Khách chưa có kết nối web nên app không đăng thẳng được: duyệt xong bài chỉ chuyển Đã duyệt, phải chép tay lên web.",
                    f"{base}/ket-noi"))
    elif item.client.web_sync_error:
        from .overview import short_error
        out.append(("Lần gần nhất app vào web của khách bị lỗi, đăng có thể không được: "
                    + short_error(item.client.web_sync_error) + " Hết lỗi thì bấm Kiểm tra kết nối để xóa cảnh báo.",
                    f"{base}/ket-noi"))
    last = item.events[0] if item.events else None  # events xếp mới nhất trước
    if last is not None and last.action == PUBLISH_FAILED:
        out.append((f"Lần bấm đăng lúc {last.at.astimezone(_VN):%H:%M %d/%m} bị lỗi: {last.note}", f"{base}/ket-noi"))
    return out


def push_to_web(session: Session, user: User, item_id: int, http=None) -> ContentItem:
    """Bài đã duyệt lên web: tới ngày đăng thì đăng ngay, chưa tới thì hẹn ngày (WordPress tự đăng)."""
    item = get_item(session, user, item_id)
    _need(item, "APPROVED", "ON_WEB_DRAFT")
    if item.channel != "WEB":
        raise BusinessError("NOT_WEB", "Chỉ bài web mới đưa lên WordPress. Bài mạng xã hội chép tay rồi bấm \"Đã đăng\".")
    if item.purpose == "CAP_NHAT" and not item.update_ref:
        raise BusinessError("PROPOSAL_ONLY", "Đây là bản đề xuất cập nhật trang sản phẩm: app không ghi đè trang sản phẩm. "
                                             "Chép nội dung vào trang sản phẩm trong wp-admin rồi bấm \"Đánh dấu đã đăng\".")
    bundle = bundles.require_unchanged(session, item, user.full_name)  # đúng bộ đã duyệt mới đăng
    key = f"publish:bundle:{bundle.id}:WEB"
    if bundles.start(session, item.client_id, key, "PUBLISH_WEB") is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã được đưa lên web theo đúng bản đã duyệt rồi, không đăng lần hai. "
                                            "Muốn đăng lại thì Đưa về nháp, sửa rồi duyệt lại.")
    item = get_item(session, user, item_id)
    try:
        wp = wordpress_for(session, item.client_id, http)
        from .inline_images import featured_media, web_html
        is_cat = item.update_ref.startswith("product_cat:")
        featured = None if is_cat else featured_media(session, wp, item)
        meta = {} if is_cat else wp.seo_meta(item.meta_description, item.keyword.keyword if item.keyword else "")
        if item.update_ref:  # bài cập nhật: thay nội dung bài cũ đang đăng, giữ đường dẫn
            from .update_guard import GONE, for_item, gone, problem
            bad = for_item(session, item)
            if bad:
                raise BusinessError("PROTECTED_PAGE", bad)
            kind, wp_id = item.update_ref.split(":")
            live = wp.post_raw(kind, int(wp_id))  # đối chiếu lần cuối với web thật: đúng trang nào, dựng bằng gì
            if live.get("status", "publish") not in ("publish", ""):  # bài cũ đã về nháp/đã xóa (vd gộp 301)
                raise BusinessError("PROTECTED_PAGE", gone(session, item.client_id, item.update_ref))
            bad = problem(kind, live.get("link", "") or "x/x", live.get("content", ""))
            if bad == GONE:  # link ?p= của bài ẩn: báo kèm bài nhận chuyển hướng
                raise BusinessError("PROTECTED_PAGE", gone(session, item.client_id, item.update_ref))
            if bad:
                raise BusinessError("PROTECTED_PAGE", bad)
            if not item.update_backup:  # giữ bản cũ để Hoàn tác (lần đăng lại sau lỗi không ghi đè bản gốc)
                item.update_backup = {**live, "at": datetime.now(timezone.utc).isoformat()}
            elif item.update_backup.get("restored_at"):  # đã hoàn tác rồi thay lại: vẫn giữ bản gốc để hoàn tác lần nữa
                item.update_backup = {k: v for k, v in item.update_backup.items() if k != "restored_at"}
            body = web_html(session, wp, item)
            post = wp.update_live(kind, int(wp_id), item.title, body, item.meta_description, featured, meta=meta)
            post["status"] = "updated"
            if is_cat:
                lost = _lost_tags(body, str(post.get("description") or ""))
                if lost:
                    _event(item, "Web", "Web lọc mất định dạng mô tả danh mục: " + ", ".join(lost),
                           "Cần plugin thanhduc-tools từ 1.8.5.4 (giữ tiêu đề phụ, danh sách, ảnh khi app ghi mô tả "
                           "danh mục). Cập nhật plugin xong: bấm Sửa bài rồi Duyệt và đăng lại.")
        else:
            post = wp.publish_post(item.wp_post_id, item.title, web_html(session, wp, item), item.meta_description,
                                   featured, item.planned_date, meta=meta)
    except BusinessError as e:
        # Ghi lại lỗi vào lịch sử bài để lần sau mở bài vẫn thấy vì sao chưa đăng được (trang lỗi chỉ hiện một lần).
        session.rollback()
        item = get_item(session, user, item_id)
        _event(item, user.full_name, PUBLISH_FAILED, e.message)
        bundles.fail(session, key, e.message)
        session.commit()
        raise
    item.wp_post_id = int(post["id"])
    if meta and not wp.seo_meta_saved(post, item.meta_description):
        _event(item, "Yoast", "Web chưa cho ghi mô tả Google vào Yoast",
               "Mô tả vẫn ở phần Tóm tắt. Web cần mở ô Yoast cho app ghi (thanhduc.vn: plugin thanhduc-tools từ 1.8.5.3).")
    conn = session.get(WebConnection, item.client_id)
    item.wp_edit_link = (f"{conn.wp_url}/wp-admin/term.php?taxonomy=product_cat&tag_ID={item.wp_post_id}"
                         if item.update_ref.startswith("product_cat:") else
                         f"{conn.wp_url}/wp-admin/post.php?post={item.wp_post_id}&action=edit")
    link = str(post.get("link") or item.wp_edit_link)
    status = post.get("status")
    if item.client.web_sync_error:  # vừa ghi lên web được: lỗi cũ của lần lấy bài không còn đúng
        item.client.web_sync_error = ""
    if status == "updated":
        item.status = "PUBLISHED"
        _event(item, user.full_name, "Cập nhật bài cũ trên web", link)
        if item.update_ref.startswith("product_cat:"):
            _event(item, "Yoast", "Mô tả Google của danh mục sửa tay trong wp-admin (Sản phẩm → Danh mục → Yoast)",
                   item.meta_description)
    elif status == "publish":
        item.status = "PUBLISHED"
        _event(item, user.full_name, "Đăng lên web", link)
    elif status == "future" and item.planned_date:
        item.status = "ON_WEB_DRAFT"
        _event(item, user.full_name, f"Hẹn đăng lên web ngày {item.planned_date:%d/%m/%Y}", link)
    else:  # web không cho đăng (tài khoản WordPress chỉ có quyền viết nháp): bài nằm chờ, người đăng trong wp-admin
        item.status = "ON_WEB_DRAFT"
        _event(item, user.full_name, f"Đưa lên web, web để ở trạng thái \"{status}\"", item.wp_edit_link)
    audit.log(session, user.id, "content.push_web", item.client_id, content_id=item.id, wp_post_id=item.wp_post_id,
              wp_status=str(post.get("status", "")))
    publications.for_content(session, item, "LEN_LICH" if status == "future" else
                             "DA_DANG" if status in ("updated", "publish") else "LOI_DANG", user.full_name,
                             link, level=1, ext_id=str(item.wp_post_id), bundle_hash=bundle.hash)
    if status in ("updated", "publish", "future"):
        bundles.finish(session, key, {"wp_post_id": item.wp_post_id, "wp_status": str(status), "link": link[:500]})
    else:  # web chỉ cho để nháp: cho bấm lại (lần sau cập nhật đúng bài wp_post_id này, không tạo bài mới)
        bundles.fail(session, key, f"Web để trạng thái \"{status}\"")
    session.commit()
    return item


def undo_update(session: Session, user: User, item_id: int, http=None) -> ContentItem:
    """Trả lại bài cũ trên web đúng như trước khi bài cập nhật này thay vào (chỉ Chủ)."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    b = item.update_backup or {}
    if not item.update_ref or item.status != "PUBLISHED" or not b.get("content"):
        raise BusinessError("NO_BACKUP", "Bài này không có bản cũ để trả lại.")
    if b.get("restored_at"):
        raise BusinessError("ALREADY_RESTORED", "Đã trả lại bài cũ rồi.")
    kind, wp_id = item.update_ref.split(":")
    wp = wordpress_for(session, item.client_id, http)
    wp.update_live(kind, int(wp_id), b.get("title", ""), b["content"], b.get("excerpt", ""),
                   b.get("featured_media") or None)
    item.update_backup = {**b, "restored_at": datetime.now(timezone.utc).isoformat()}
    _event(item, user.full_name, "Hoàn tác: trả lại bài cũ trên web", "Nội dung, tiêu đề, tóm tắt về như trước khi thay")
    audit.log(session, user.id, "content.undo_update", item.client_id, content_id=item.id)
    session.commit()
    return item


def _lost_tags(sent: str, saved: str) -> list[str]:
    """Thẻ có trong bản gửi lên mà web lưu lại thì mất (web lọc HTML)."""
    names = {"h2": "tiêu đề phụ", "h3": "tiêu đề phụ", "ul": "danh sách", "li": "danh sách", "img": "ảnh"}
    out: list[str] = []
    for tag, label in names.items():
        if re.search(rf"<{tag}\b", sent, re.I) and not re.search(rf"<{tag}\b", saved, re.I) and label not in out:
            out.append(label)
    return out


def to_new_post(session: Session, user: User, item_id: int) -> ContentItem:
    """Bài cập nhật trỏ nhầm (trang chủ, trang hệ thống...): bỏ liên kết bài cũ, giữ nội dung đã viết thành bài mới."""
    item = get_item(session, user, item_id)
    if not item.update_ref or item.status == "PUBLISHED":
        raise BusinessError("NOT_UPDATE", "Bài này không phải bài cập nhật đang chờ đăng.")
    old = item.update_ref
    item.update_ref, item.update_source, item.update_backup = "", "", {}
    item.title = re.sub(r"\s+[–|-]\s+(Tin Học )?Thành Đức.*$", "", item.title, flags=re.I)[:300] or item.title
    _event(item, user.full_name, "Chuyển thành bài mới", f"Bỏ liên kết bài cũ {old}; bài sẽ đăng thành bài viết riêng.")
    audit.log(session, user.id, "content.to_new_post", item.client_id, content_id=item.id, old=old)
    session.commit()
    return item


def _retarget_category(session: Session, user: User, item: ContentItem, cat: dict) -> ContentItem:
    from .content_plan import SOURCE_CHARS, _source
    from .update_guard import problem
    bad = problem("product_cat", str(cat.get("link") or ""), str(cat.get("description") or ""))
    if bad:
        raise BusinessError("NOT_UPDATABLE", bad)
    old, link = item.update_ref, str(cat.get("link") or "")
    item.update_ref, item.update_backup = f"product_cat:{int(cat['id'])}", {}
    item.update_source = _source(str(cat.get("description") or ""))[:SOURCE_CHARS]
    head = item.request_note.rsplit("Bài cũ: ", 1)[0] if "Bài cũ: " in item.request_note else (item.request_note + " ")
    item.request_note = (head + "Bài cũ: " + link).strip()
    _event(item, user.full_name, "Đổi bài cũ cần cập nhật",
           f"{old or 'bài mới'} → danh mục sản phẩm \"{cat.get('name', '')}\" {link} (thay phần mô tả danh mục, "
           "giữ tên và danh sách sản phẩm)")
    audit.log(session, user.id, "content.retarget", item.client_id, content_id=item.id, old=old, new=item.update_ref)
    session.commit()
    return item


def retarget(session: Session, user: User, item_id: int, url: str, http=None) -> ContentItem:
    """Bài cập nhật trỏ nhầm bài cũ: anh dán đúng link bài cũ trên web, app đổi sang bài đó (đối chiếu Bài trên web)."""
    from .models import WebItem
    from .update_guard import problem
    item = get_item(session, user, item_id)
    if item.channel != "WEB" or item.status == "PUBLISHED":
        raise BusinessError("NOT_UPDATE", "Chỉ đổi bài cũ cho bài web chưa đăng.")
    url = (url or "").strip()
    key = url.split("#")[0].split("?")[0].rstrip("/").lower()
    if not key.startswith("http"):
        raise BusinessError("BAD_URL", "Dán đầy đủ link bài cũ trên web, vd https://thanhduc.vn/may-in-cu/.")
    w = next((x for x in session.scalars(select(WebItem).where(WebItem.client_id == item.client_id))
              if x.link.rstrip("/").lower() == key), None)
    if w is None:  # có thể là danh mục sản phẩm (vd /may-in-cu/): thay phần mô tả danh mục
        cat = wordpress_for(session, item.client_id, http).category_by_link(url)
        if cat is not None:
            return _retarget_category(session, user, item, cat)
        raise BusinessError("NOT_ON_WEB", "Link này không có trong Bài trên web của app (chỉ thay được bài viết, trang và mô tả danh mục "
                            "sản phẩm; trang lọc thì không). Vào tab Bài trên web bấm Lấy lại rồi thử lại, hoặc "
                            "bấm Chuyển thành bài mới.")
    if w.kind == "product_cat":
        return _retarget_category(session, user, item, {"id": w.wp_id, "name": w.title, "link": w.link,
                                                        "description": w.content})
    bad = problem(w.kind, w.link, w.content)
    if bad:
        raise BusinessError("NOT_UPDATABLE", bad)
    old = item.update_ref
    from .content_plan import SOURCE_CHARS, _source
    item.update_ref, item.update_backup = f"{w.kind}:{w.wp_id}", {}
    item.update_source = _source(w.content)[:SOURCE_CHARS]
    head = item.request_note.rsplit("Bài cũ: ", 1)[0] if "Bài cũ: " in item.request_note else (item.request_note + " ")
    item.request_note = (head + "Bài cũ: " + w.link).strip()
    _event(item, user.full_name, "Đổi bài cũ cần cập nhật", f"{old or 'bài mới'} → {w.link}")
    audit.log(session, user.id, "content.retarget", item.client_id, content_id=item.id, old=old, new=item.update_ref)
    session.commit()
    return item


def publish_when(item: ContentItem, has_web: bool) -> str:
    """Câu báo bấm duyệt thì bài lên web lúc nào, hiện cạnh nút."""
    if item.channel == "FACEBOOK":
        from .facebook import connection, describe, ready
        session = object_session(item)
        if session is not None and ready(connection(session, item.client_id)):
            return f"bài {describe(item)} (Page đã nối, không phải bấm thêm)."
    if item.channel == "ZALO":
        from . import zalo_article
        session = object_session(item)
        if session is not None and zalo_article.ready(session, item.client_id):
            return f"bài {zalo_article.describe(item)} (Zalo OA đã nối, không phải bấm thêm)."
    if item.channel != "WEB" or not has_web:
        return "bài chuyển sang Đã duyệt, anh chép bài đăng tay."
    if item.purpose == "CAP_NHAT" and not item.update_ref:
        return "bản đề xuất chuyển sang Đã duyệt; app không ghi đè trang sản phẩm, anh chép vào wp-admin."
    if item.update_ref:
        return "bản này thay ngay nội dung bài cũ trên web (giữ đường dẫn; bản cũ vẫn khôi phục được trong wp-admin)."
    if item.planned_date and item.planned_date > today_vn():
        return f"bài lên web ngay và hẹn tự đăng lúc 8:00 ngày {item.planned_date:%d/%m/%Y}."
    return "bài đăng lên web ngay."


def approve_and_publish(session: Session, user: User, item_id: int, http=None, post_social: bool = True,
                        manual: bool = False) -> ContentItem:
    """Khách nội bộ (Thành Đức): Chủ vừa là nhóm vừa là khách nên một lần bấm thay cho Nhóm duyệt + Khách duyệt,
    rồi bài web lên luôn (đăng ngay hoặc hẹn ngày). Vẫn là người duyệt bấm, không có đường máy tự đăng."""
    item = get_item(session, user, item_id)
    permissions.require_approve(session, user, f"content:{item.id}")
    if item.client.package != "NOI_BO":
        raise BusinessError("NOT_INTERNAL", "Khách ngoài phải qua đủ hai lớp: Nhóm duyệt rồi khách duyệt.")
    _need(item, "DRAFT", "TEAM_OK")
    from .product_post import require_ready
    from .update_guard import for_item
    # Chủ bấm duyệt tay: cảnh báo model chỉ ghi lại, không chặn (máy tự duyệt thì vẫn chặn)
    skipped = require_ready(item, owner_manual=manual and user.is_owner)
    bad = for_item(session, item)
    if bad:
        raise BusinessError("PROTECTED_PAGE", bad)
    from .zalo_article import require_ok
    require_ok(session, item)  # bài Zalo OA không ghi giá (15/12/2026)
    # Anh Tuấn 15/12/2026: mọi bài đăng phải có ảnh minh họa sát nội dung; app tự tìm ảnh hợp, không có thì nhờ vẽ rồi
    # mới đăng (thay luật riêng "bài Facebook phải có ảnh" 22/11/2026). Chỉ khi app đăng thẳng lên kênh đó.
    from . import post_image
    if post_image.auto_posts(session, item, post_social and (manual or item.channel != "ZALO")):
        post_image.require(session, item, user.full_name if manual else "Đội AI")
    item.status = "APPROVED"
    item.review_token = None
    item.ai_status, item.ai_error = None, ""  # đã duyệt bản này thì không để máy ghi đè
    _event(item, user.full_name, "Duyệt (khách nội bộ)")
    if skipped:
        _event(item, user.full_name, "Chủ duyệt tay, bỏ qua cảnh báo model", skipped)
    from .studio import from_content
    from_content(session, item)
    bundles.approve(session, item, user.full_name)
    session.commit()
    if item.channel == "WEB" and session.get(WebConnection, item.client_id) is not None \
            and not (item.purpose == "CAP_NHAT" and not item.update_ref):
        return push_to_web(session, user, item.id, http)
    if item.channel == "FACEBOOK" and post_social:  # người duyệt bấm: Page đã nối thì đăng / hẹn giờ luôn
        from .facebook import after_approve
        return after_approve(session, user, item, http=http)
    if item.channel == "ZALO" and post_social and manual:  # chỉ NGƯỜI bấm duyệt mới cho lên Zalo OA (việc #9)
        from .zalo_article import after_approve as zalo_after
        return zalo_after(session, user, item, http=http)
    return item


def mark_live_from_web(session: Session, client_id: int, live_post_ids: set[int]) -> int:
    """Lấy lại danh sách bài trên web: bài hẹn ngày (hoặc nháp cũ) đã đăng công khai thì tự chuyển Đã đăng."""
    if not live_post_ids:
        return 0
    waiting = session.scalars(select(ContentItem).where(ContentItem.client_id == client_id,
                                                        ContentItem.status == "ON_WEB_DRAFT",
                                                        ContentItem.wp_post_id.in_(live_post_ids))).all()
    for item in waiting:
        item.status = "PUBLISHED"
        _event(item, "Web", "Đã đăng trên web (tự cập nhật)")
        publications.for_content(session, item, "DA_DANG", "Web", url="", level=1,
                                 ext_id=str(item.wp_post_id or ""))
    return len(waiting)
