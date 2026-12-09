"""Bài giới thiệu sản phẩm: chọn một sản phẩm đang có trên web khách, kiểm tra nội dung đã có, rồi tạo bài
Facebook / Zalo kèm ảnh mẫu Thông số từ cùng một bộ dữ liệu sản phẩm, dẫn link về đúng trang sản phẩm đó.

Không có hệ thống sản phẩm riêng: sản phẩm là dòng "Sản phẩm" trong Bài trên web (web_items, lấy từ WooCommerce).
Bài tạo ra là bài thường của Lịch nội dung (content_items), ảnh là ảnh đăng kèm của bài (content_images), nên dùng
nguyên quy trình duyệt, lịch, chép bài, tải ảnh, đánh dấu đã đăng đang có. Không tạo bài web mới, không tự đăng.

Kiểm tra nội dung đã có phân biệt:
- Cùng sản phẩm: cùng mã sản phẩm trên web (ID), cùng SKU, cùng đường dẫn, hoặc bài trong app gắn cùng sản phẩm.
- Cùng model nhưng khác mục đích: bài hướng dẫn / tư vấn / so sánh nhắc đúng model; được tồn tại riêng.
- Model gần giống (cùng số, khác đuôi như M42625dn và M42625fdn): sản phẩm khác, không gộp, không tính trùng.
- Gần chủ đề: tiêu đề giống theo chữ, chỉ để người xem xét.
Chỉ trùng từ khóa hay chỉ nhắc cùng model thì không bao giờ kết luận là trùng.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, web_index
from .clients import get_client, plain
from .errors import BusinessError
from .image_specs import maker_of, parse_specs, specs_text, tidy_specs
from .models import CHANNELS, CONTENT_STATUSES, WEB_KINDS, Client, ContentItem, User, WebConnection, WebItem

PURPOSES = {
    "QUANG_BA": "Quảng bá trang sản phẩm đang có (Facebook / Zalo)",
    "CAP_NHAT": "Đề xuất cập nhật trang cũ",
    "CHU_DE_KHAC": "Bài web chủ đề khác về sản phẩm",
}
ANGLES = ["Tư vấn chọn máy", "So sánh với máy khác", "Hướng dẫn sử dụng", "Lỗi thường gặp và cách xử lý",
          "Mực, linh kiện đi kèm"]
SOCIAL = ("FACEBOOK", "ZALO")
OPEN = ("IDEA", "DRAFT", "TEAM_OK", "CLIENT_REVIEW", "CHANGES", "APPROVED", "ON_WEB_DRAFT")  # chưa đăng
_VN = timezone(timedelta(hours=7))

# ---------- Model máy ----------

_TOKEN = re.compile(r"[a-z0-9]+")
# Đơn vị hay gặp trong tên: không phải model
_UNIT_ONLY = re.compile(r"\d+(dpi|ppm|ipm|mb|gb|tb|gsm|hz|mm|cm|kg|ml|trang)|\d{1,2}|(19|20)\d\d", re.I)
_PREFIX_STOP = {"may", "in", "muc", "hop", "cho", "va", "the", "dong", "ban", "loai", "bo", "pro", "plus", "new",
                # chữ linh kiện hay viết không dấu: "say 2361" không phải model SAY2361
                "say", "rulo", "truc", "ong", "gat", "banh", "chip", "nap", "sua", "thay", "cuon", "dung", "voi"}


def model_codes(text: str) -> set[str]:
    """Mã model trong một đoạn chữ, viết thường, bỏ dấu cách và gạch: "HP LaserJet M42625dn" → {"m42625dn"};
    "Canon LBP 2900" → {"2900", "lbp2900"}. Không đoán, không gộp biến thể.
    Chữ tiếng Việt có dấu ("sấy 2361", "trục 2701") không ghép làm tiền tố model (04/12/2026, bài 93)."""
    toks: list[tuple[str, bool]] = []  # (chữ bỏ dấu, chữ gốc có dấu tiếng Việt)
    for raw in re.findall(r"[^\W_]+", (text or "").lower().replace("-", " ").replace("/", " ")):
        viet = any(ord(c) > 127 for c in raw)
        toks += [(t, viet) for t in _TOKEN.findall(plain(raw))]
    out: set[str] = set()
    for i, (t, _) in enumerate(toks):
        if not any(c.isdigit() for c in t) or len(t) < 3 or _UNIT_ONLY.fullmatch(t):
            continue
        if t.isdigit() or not t[0].isdigit() or len(t) >= 4:
            out.add(t)
        prev, prev_viet = toks[i - 1] if i else ("", False)
        if prev.isalpha() and 1 <= len(prev) <= 4 and prev not in _PREFIX_STOP and not prev_viet and t[0].isdigit():
            out.add(prev + t)
    return out


def _digits(code: str) -> str:
    m = re.search(r"\d{3,}", code)
    return m.group(0) if m else ""


def same_model(a: set[str], b: set[str]) -> str:
    """Mã model chung của hai bên (khớp đúng từng chữ), trống là không chung."""
    both = sorted(a & b, key=len, reverse=True)
    return both[0] if both else ""


def variant_of(a: set[str], b: set[str]) -> tuple[str, str]:
    """Model gần giống: cùng phần số nhưng khác chữ (M42625dn / M42625fdn). Trả về (mã bên a, mã bên b)."""
    if a & b:
        return "", ""
    for x in sorted(a):
        for y in sorted(b):
            if _digits(x) and _digits(x) == _digits(y) and x != y and not x.isdigit() and not y.isdigit():
                return x, y
    return "", ""


def primary_model(name: str) -> str:
    """Model in ra cho người xem: mã dài nhất trong tên, giữ kiểu chữ như trên web ("M42625dn")."""
    codes = model_codes(name)
    if not codes:
        return ""
    best = max(codes, key=lambda c: (not c.isdigit(), len(c)))
    flat = re.sub(r"[\s/-]", "", name or "")
    pos = plain(flat).find(best)
    return flat[pos:pos + len(best)] if pos >= 0 else best.upper()


# ---------- Dữ liệu sản phẩm ----------

def product_of(session: Session, client_id: int, wp_id: int) -> WebItem:
    w = session.scalar(select(WebItem).where(WebItem.client_id == client_id, WebItem.kind == "product",
                                             WebItem.wp_id == wp_id))
    if w is None:
        raise BusinessError("NOT_FOUND", "Không thấy sản phẩm này trong dữ liệu lấy từ web. Bấm \"Lấy bài từ web\" "
                                         "rồi chọn lại.", status=404)
    return w


def snapshot(w: WebItem) -> dict:
    """Dữ liệu dùng chung cho ảnh và bài, chụp lúc tạo bài. fp để biết sau này dữ liệu trên web có đổi không."""
    data = {"wp_id": w.wp_id, "name": w.title, "model": primary_model(w.title), "sku": w.sku, "url": w.link,
            "image": w.featured_image, "specs": list(w.specs or [])}
    data["fp"] = fingerprint(w)
    return data


def fingerprint(w: WebItem) -> str:
    raw = json.dumps([w.title, w.sku, w.link, w.featured_image, w.specs or []], ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def products(session: Session, user: User, client_id: int, q: str = "") -> tuple[Client, list[WebItem]]:
    client = get_client(session, user, client_id)
    rows = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == "product")
                                .order_by(WebItem.title)))
    if q.strip():
        need = plain(q).split()
        rows = [r for r in rows if all(w in plain(f"{r.title} {r.sku} {r.slug.replace('-', ' ')}") for w in need)]
    return client, rows


# ---------- Kiểm tra nội dung đã có ----------

KINDS = {
    "PAGE": ("Trang của sản phẩm này", "info"),
    "SAME": ("Cùng sản phẩm", "warn"),
    "SAME_PURPOSE": ("Đã có bài cùng sản phẩm, cùng mục đích", "warn"),
    "OTHER_PURPOSE": ("Cùng sản phẩm, khác mục đích", "info"),
    "VARIANT": ("Model gần giống, là sản phẩm khác", "info"),
    "NEAR": ("Gần chủ đề, cần xem", "warn"),
}
NEAR_SCORE = 0.45


@dataclass
class Related:
    kind: str
    title: str
    link: str
    where: str      # "Trên web · Bài viết" / "Trong app · Facebook"
    status: str     # "Đang đăng" / trạng thái bài trong app
    reason: str
    when: str = ""  # ngày đăng dự kiến của bài trong app

    @property
    def label(self) -> str:
        return KINDS[self.kind][0]

    @property
    def level(self) -> str:
        return KINDS[self.kind][1]


@dataclass
class Check:
    data_ok: bool
    note: str                     # "Chưa đủ dữ liệu để kiểm tra: ..." hoặc tóm tắt
    synced_at: datetime | None
    items: list[Related] = field(default_factory=list)

    @property
    def page(self) -> Related | None:
        return next((r for r in self.items if r.kind == "PAGE"), None)

    def of(self, *kinds: str) -> list[Related]:
        return [r for r in self.items if r.kind in kinds]

    @property
    def same_purpose(self) -> list[Related]:
        return self.of("SAME_PURPOSE")


def data_state(session: Session, client: Client) -> tuple[bool, str]:
    """Đủ dữ liệu web để kết luận chưa. Không đủ thì nói rõ, không bao giờ báo "không trùng"."""
    if session.get(WebConnection, client.id) is None and not (client.website or "").startswith("http"):
        return False, "Chưa đủ dữ liệu để kiểm tra: khách chưa có kết nối web."
    if client.web_synced_at is None:
        return False, "Chưa đủ dữ liệu để kiểm tra: chưa lấy bài từ web lần nào."
    if client.web_sync_error:
        return False, ("Chưa đủ dữ liệu để kiểm tra: lần lấy bài từ web gần nhất bị lỗi (" + client.web_sync_error[:200]
                       + "). Danh sách dưới đây có thể đã cũ.")
    if not session.scalar(select(func.count()).select_from(WebItem).where(WebItem.client_id == client.id)):
        return False, "Chưa đủ dữ liệu để kiểm tra: dữ liệu lấy từ web đang trống."
    return True, ""


def _app_where(it: ContentItem) -> tuple[str, str]:
    when = it.planned_date.strftime("%d/%m/%Y") if it.planned_date else ""
    return f"Trong app · {CHANNELS[it.channel]}", when


def check(session: Session, client: Client, w: WebItem, purpose: str = "QUANG_BA", channel: str = "",
          exclude_item_id: int | None = None) -> Check:
    """Các bài liên quan tới sản phẩm `w`, trên web và trong app (đang soạn, đã lên lịch, đã đăng)."""
    ok, note = data_state(session, client)
    mine = model_codes(w.title)
    out: list[Related] = []
    seen_links: set[str] = set()
    url = w.link.rstrip("/")

    # Trên web
    for o in session.scalars(select(WebItem).where(WebItem.client_id == client.id)):
        link = o.link.rstrip("/")
        where = f"Trên web · {WEB_KINDS[o.kind]}"
        if o.kind == "product" and o.wp_id == w.wp_id:
            out.append(Related("PAGE", o.title, o.link, where, "Đang đăng", f"Chính trang sản phẩm này (mã web #{o.wp_id})"))
            seen_links.add(link)
            continue
        if url and link == url:
            out.append(Related("SAME", o.title, o.link, where, "Đang đăng", "Cùng đường dẫn với trang sản phẩm"))
            continue
        codes = model_codes(f"{o.title} {o.slug.replace('-', ' ')}")
        if o.kind == "product":
            if w.sku and o.sku and plain(o.sku) == plain(w.sku):
                out.append(Related("SAME", o.title, o.link, where, "Đang đăng", f"Cùng mã sản phẩm (SKU {o.sku})"))
                continue
            a, b = variant_of(mine, codes)
            if a:
                out.append(Related("VARIANT", o.title, o.link, where, "Đang đăng",
                                   f"Model {b.upper()} khác {a.upper()}: sản phẩm khác, không tính trùng"))
                continue
            common = same_model(mine, codes)
            if common:
                score = _title_score(w.title, o.title)
                if score >= web_index.DUP_SCORE and maker_of(w.title) == maker_of(o.title):
                    out.append(Related("SAME", o.title, o.link, where, "Đang đăng",
                                       f"Cùng model {common.upper()}, tên gần như giống hệt: có thể là trang trùng"))
                else:
                    out.append(Related("OTHER_PURPOSE", o.title, o.link, where, "Đang đăng",
                                       f"Sản phẩm khác có nhắc model {common.upper()} (vd. mực, linh kiện đi kèm)"))
                continue
        else:
            common = same_model(mine, codes)
            if common:
                out.append(Related("OTHER_PURPOSE", o.title, o.link, where, "Đang đăng",
                                   f"Bài viết về model {common.upper()} (hướng dẫn, tư vấn, so sánh): được tồn tại riêng"))
                continue
            a, b = variant_of(mine, codes)
            if a:
                out.append(Related("VARIANT", o.title, o.link, where, "Đang đăng",
                                   f"Bài nói model {b.upper()}, khác {a.upper()}: không tính trùng"))
                continue
        score = _title_score(w.title, o.title)
        if score >= NEAR_SCORE:
            out.append(Related("NEAR", o.title, o.link, where, "Đang đăng",
                               f"Tiêu đề giống {round(score * 100)}% (chỉ giống chữ, chưa chắc trùng)"))

    # Trong app
    q = select(ContentItem).where(ContentItem.client_id == client.id)
    if exclude_item_id:
        q = q.where(ContentItem.id != exclude_item_id)
    ref = f"product:{w.wp_id}"
    for it in session.scalars(q.order_by(ContentItem.id.desc())):
        where, when = _app_where(it)
        status = CONTENT_STATUSES[it.status]
        link = f"/bai/{it.id}"
        if it.product_ref == ref:
            same = it.purpose == purpose and (not channel or it.channel == channel) and it.status in OPEN
            kind = "SAME_PURPOSE" if same else "OTHER_PURPOSE"
            why = (f"Bài {CHANNELS[it.channel]} cùng sản phẩm, cùng mục đích, chưa đăng" if same else
                   f"Gắn cùng sản phẩm; {PURPOSES.get(it.purpose, 'mục đích khác').lower()} · {CHANNELS[it.channel]}")
            fp = (it.product_data or {}).get("fp")
            if fp and fp != fingerprint(w) and it.status in OPEN:
                why += " · dữ liệu sản phẩm trên web đã đổi sau khi tạo bài, bản nháp có thể đã cũ"
            out.append(Related(kind, it.title, link, where, status, why, when))
            continue
        codes = model_codes(it.title)
        common = same_model(mine, codes)
        if common:
            out.append(Related("OTHER_PURPOSE", it.title, link, where, status,
                               f"Bài trong app nhắc model {common.upper()}, chưa gắn sản phẩm", when))
            continue
        if variant_of(mine, codes)[0]:
            continue
        score = _title_score(w.title, it.title)
        if score >= NEAR_SCORE:
            out.append(Related("NEAR", it.title, link, where, status, f"Tiêu đề giống {round(score * 100)}%", when))

    order = list(KINDS)
    out.sort(key=lambda r: order.index(r.kind))
    if ok:
        page = next((r for r in out if r.kind == "PAGE"), None)
        note = ("Sản phẩm đã có trang trên web: bài Facebook / Zalo sẽ dẫn link về trang này, không tạo bài web mới."
                if page else "Không thấy trang của sản phẩm trong dữ liệu web.")
    return Check(ok, note, client.web_synced_at, out)


def _title_score(a: str, b: str) -> float:
    x, y = web_index.words(a), web_index.words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


# ---------- Tạo bài ----------

def start(session: Session, user: User, client_id: int, wp_id: int, channel: str, planned_date: str = "",
          purpose: str = "QUANG_BA", confirm_reason: str = "", http=None) -> ContentItem:
    """Tạo bài Facebook / Zalo giới thiệu sản phẩm, dẫn về trang sản phẩm có sẵn, kèm ảnh mẫu Thông số."""
    from . import content as content_svc
    from .images import _make, save_photo
    from .models import WRITERS, MediaAsset
    client = get_client(session, user, client_id)
    if purpose not in PURPOSES:
        raise BusinessError("BAD_PURPOSE", "Mục đích này chưa làm được.")
    if channel not in SOCIAL:
        raise BusinessError("BAD_CHANNEL", "Bài quảng bá trang sản phẩm chỉ đăng Facebook hoặc Zalo, không tạo bài web mới.")
    w = product_of(session, client.id, int(wp_id))
    if not w.link:
        raise BusinessError("NO_LINK", "Sản phẩm này chưa có đường dẫn trên web để dẫn link về.")
    found = check(session, client, w, purpose, channel)
    if found.same_purpose and not confirm_reason.strip():
        raise BusinessError("SAME_PURPOSE", "Đã có bài " + CHANNELS[channel] + " cùng sản phẩm, cùng mục đích chưa đăng ("
                            + ", ".join(r.title for r in found.same_purpose[:3]) + "). Mở bài đó để sửa, hoặc ghi lý do "
                            "viết thêm bài mới.")
    data = snapshot(w)
    maker = maker_of(w.title)
    item = ContentItem(client_id=client.id, title=w.title[:300], channel=channel, purpose=purpose,
                       planned_date=content_svc._parse_date(planned_date), product_ref=f"product:{w.wp_id}",
                       target_url=w.link, product_data=data, maker=maker,
                       specs=tidy_specs(list(w.specs or []), w.title, maker),
                       request_note=f"Giới thiệu sản phẩm, dẫn link về trang sản phẩm: {w.link}")
    session.add(item)
    content_svc._event(item, user.full_name, "Tạo bài giới thiệu sản phẩm",
                       f"{PURPOSES[purpose]} · trang đích {w.link}"
                       + (f"\nKiểm tra dữ liệu: {found.note}" if not found.data_ok else "")
                       + (f"\nLý do viết thêm: {confirm_reason.strip()}" if confirm_reason.strip() else ""))
    session.flush()
    # Ảnh: tải ảnh sản phẩm trên web làm ảnh gốc, ghép mẫu Thông số (cùng tên, model, thông số với bài).
    if w.featured_image:
        try:
            raw = content_svc.wordpress_for(session, client.id, http).fetch_image(w.featured_image)
            photo = save_photo(client.id, raw, "ảnh sản phẩm")
            data["photo"] = photo
            item.product_data = dict(data)
            session.add(MediaAsset(client_id=client.id, kind="GOC", file=photo, headline=w.title[:200],
                                   description=f"Ảnh sản phẩm {w.title} (từ web)"[:500],
                                   tags=["Sản phẩm", w.title[:80]], status="READY", created_by=user.full_name))
            _make(item, user.full_name, "THONG_SO", ["VUONG"], w.title[:200], "", "", True, photo, "")
            content_svc._event(item, user.full_name, "Tạo ảnh mẫu Thông số sản phẩm từ ảnh trên web")
        except BusinessError as e:
            content_svc._event(item, user.full_name, "Không tải được ảnh sản phẩm, tải ảnh lên ở mục Ảnh đăng kèm",
                               e.message)
    if client.auto_write:
        item.ai_status, item.ai_changed_at = "QUEUED", func.now()
        content_svc._event(item, user.full_name, f"Tự gửi {WRITERS[client.ai_writer]} viết")
    audit.log(session, user.id, "content.product_post", client.id, content_id=item.id, wp_id=w.wp_id)
    session.commit()
    return item


def is_product_post(item: ContentItem) -> bool:
    return bool(item.product_ref)


def prompt_lines(item: ContentItem) -> list[str]:
    """Phần thêm vào yêu cầu gửi máy viết: đúng sản phẩm, thông số đã kiểm, link trang đích."""
    d = item.product_data or {}
    lines = ["", "SẢN PHẨM CẦN GIỚI THIỆU (chỉ dùng đúng dữ liệu này):", f"- Tên: {d.get('name') or item.title}"]
    if d.get("model"):
        lines.append(f"- Model: {d['model']} (ghi đúng y như vậy, không đổi sang model khác)")
    if d.get("sku"):
        lines.append(f"- Mã sản phẩm: {d['sku']}")
    # Dòng bảo hành trên trang sản phẩm không đưa cho máy viết: bài có bảo hành luôn phải chờ anh duyệt tay (09/12/2026).
    specs = [(v, lb) for v, lb in item.specs or [] if not re.search(r"bảo\s*hành", f"{v} {lb}", re.I)]
    if specs:
        lines.append("- Thông số:")
        lines += [f"  + {lb}: {v}" if lb else f"  + {v}" for v, lb in specs]
    else:
        lines.append("- Thông số: chưa có, KHÔNG tự nêu thông số nào.")
    page = d.get("url") or item.target_url
    lines += [f"- Trang sản phẩm trên web: {page}",
              "- Chỉ nêu thông số có trong danh sách. KHÔNG tự thêm giá, bảo hành, khuyến mãi, tính năng không có trong "
              "danh sách hay phần thương hiệu."]
    if item.purpose == "CAP_NHAT":
        lines.append("- Mục đích: bản cập nhật trang cũ; chỉ sửa / bổ sung đúng phần được yêu cầu, giữ ý đúng của bản cũ.")
        if is_proposal_only(item):
            lines += ["", "ĐÂY LÀ BẢN ĐỀ XUẤT CẬP NHẬT MÔ TẢ TRANG SẢN PHẨM (người duyệt sẽ chép vào trang sản phẩm):",
                      "MÔ TẢ ĐANG CÓ TRÊN WEB:", item.update_source or "(trang sản phẩm chưa có mô tả)", ""]
    elif item.purpose == "CHU_DE_KHAC":
        lines += ["- Đây KHÔNG phải trang sản phẩm: viết đúng góc nội dung trong \"Yêu cầu thêm\", không chép lại "
                  "mô tả sản phẩm.",
                  f"- Chèn 1–2 link Markdown về trang sản phẩm ({item.target_url}) ở chỗ nhắc tới máy, chữ gắn link là "
                  "tên máy."]
    else:
        lines += ["- Mục đích: giới thiệu sản phẩm, mời khách bấm xem chi tiết ở trang sản phẩm trên.",
                  f"- Cuối bài ghi link trang sản phẩm đúng như trên: {item.target_url}"]
    return lines


def ensure_link(item: ContentItem) -> None:
    """Máy viết quên link trang sản phẩm thì thêm một dòng cuối bài (bài cập nhật trang cũ thì không)."""
    if item.purpose != "CAP_NHAT" and item.target_url and item.body and item.target_url.rstrip("/") not in item.body:
        if item.channel == "WEB":
            name = (item.product_data or {}).get("name") or "sản phẩm"
            item.body = item.body.rstrip() + f"\n\nXem chi tiết sản phẩm: [{name}]({item.target_url})"
        else:
            item.body = item.body.rstrip() + f"\n\n👉 Xem chi tiết: {item.target_url}"


def _codes_in(item: ContentItem) -> set[str]:
    text = " ".join([item.title, item.body] + [f"{im.headline} {im.subline}" for im in item.images])
    return model_codes(text)


def _short_of(code: str, full: str) -> bool:
    """code là full bỏ bớt chữ ở đầu và/hoặc cuối, phần số giữ nguyên: "lbp8730" / "8730i" của "lbp8730i"."""
    i = full.find(code)
    if i < 0:
        return False
    head, tail = full[:i], full[i + len(code):]
    return (not head or head.isalpha()) and (not tail or tail.isalpha())


# Hậu tố đời máy chỉ khác cấu hình (in 2 mặt, mạng, wifi): linh kiện dùng chung thường hợp cả họ máy
_FAMILY_SUFFIX = {"", "d", "dn", "dw", "dnw", "n", "w", "nw"}


def _split(code: str) -> tuple[str, str, str]:
    """"m2701dw" → ("m", "2701", "dw"). Không có cụm 3+ số thì phần số trống."""
    m = re.search(r"\d{3,}", code)
    if not m:
        return code, "", ""
    return code[:m.start()], m.group(0), code[m.end():]


def allowed_models(item: ContentItem) -> set[str]:
    """Model được phép nhắc trong bài: model / tên sản phẩm, tên bài và cả danh sách máy trong ô thông số
    (dòng "Dùng cho ..." của linh kiện dùng chung nhiều máy)."""
    d = item.product_data or {}
    text = " ".join([d.get("name") or item.title, d.get("model") or ""]
                    + [f"{v}" for v, _lb in (getattr(item, "specs", None) or [])])
    return model_codes(text)


def _family_ok(code: str, allowed: set[str]) -> bool:
    """Linh kiện dùng chung (ô thông số có từ 2 dòng máy trở lên): "M2701D", "2701DW", "HLL2366DW" vẫn là
    máy trong danh sách nếu cùng phần số, tiền tố chữ (M, L, HL...) tùy ý, hậu tố chỉ là D/DN/DW/N/W."""
    head, num, tail = _split(code)
    if not num or tail not in _FAMILY_SUFFIX or (head and not head.isalpha()):
        return False
    return any(_split(m)[1] == num and _split(m)[2] in _FAMILY_SUFFIX for m in allowed)


def wrong_models(item: ContentItem) -> list[str]:
    """Model gần giống mà khác model sản phẩm xuất hiện trong tiêu đề / bài / chữ trên ảnh."""
    mine = allowed_models(item)
    if not mine:
        return []
    shared = len({_digits(m) for m in mine if _digits(m)}) >= 2  # linh kiện dùng cho nhiều dòng máy
    out = []
    for code in sorted(_codes_in(item) - mine):
        # Cùng model viết tắt bỏ đầu / đuôi chữ ("LBP8730", "8730i" cho "LBP8730i") không phải model khác.
        if any(_short_of(code, m) for m in mine):
            continue
        if shared and _family_ok(code, mine):
            continue
        if any(_digits(code) == _digits(m) and not code.isdigit() for m in mine if _digits(m)):
            out.append(code.upper())
    return out


def model_blocker(item: ContentItem) -> str:
    bad = wrong_models(item)
    if not bad:
        return ""
    return ("Bài hoặc ảnh ghi model " + ", ".join(bad) + " khác model sản phẩm "
            + ((item.product_data or {}).get("model") or item.title) + ".")


def blockers(item: ContentItem) -> list[str]:
    """Lý do bài giới thiệu sản phẩm chưa thể gửi duyệt. Rỗng là gửi được."""
    if not is_product_post(item):
        return []
    out = []
    if not item.body:
        out.append("Chưa có nội dung bài (máy đang viết hoặc chưa bấm Viết bài).")
    if item.purpose == "QUANG_BA" and not item.images:
        out.append("Chưa có ảnh đăng kèm (tạo ảnh mẫu Thông số ở mục Ảnh đăng kèm).")
    if not item.specs_checked:
        out.append("Chưa đánh dấu \"Đã kiểm thông số\" ở mục Sản phẩm.")
    if item.purpose != "CAP_NHAT" and item.body and item.target_url and item.target_url.rstrip("/") not in item.body:
        out.append(f"Bài chưa có link về trang sản phẩm ({item.target_url}).")
    if model_blocker(item):
        out.append(model_blocker(item))
    return out


def require_ready(item: ContentItem, owner_manual: bool = False) -> str:
    """Chặn gửi duyệt khi còn lỗi. Chủ bấm duyệt tay thì cảnh báo model chỉ ghi lại, không chặn (anh Tuấn
    04/12/2026: nút duyệt tay phải ưu tiên). Trả về cảnh báo model đã bỏ qua (trống là không có)."""
    b = blockers(item)
    skipped = model_blocker(item) if owner_manual else ""
    if skipped:
        b = [x for x in b if x != skipped]
    if b:
        raise BusinessError("NOT_READY", "Chưa gửi duyệt được: " + " ".join(b))
    return skipped


def save_specs(session: Session, user: User, item_id: int, text: str, checked: bool) -> ContentItem:
    """Sửa thông số dùng chung và đánh dấu đã kiểm. Thông số đổi thì ghép lại ảnh mẫu Thông số của bài;
    ảnh đổi là bài phải duyệt lại (đúng quy tắc ảnh đăng kèm)."""
    from . import content as content_svc
    from .images import _back_to_draft, _validate, rerender_specs
    item = content_svc.get_item(session, user, item_id)
    if not is_product_post(item):
        raise BusinessError("NOT_PRODUCT", "Bài này không gắn sản phẩm.")
    if item.status not in content_svc.EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới sửa thông số.")
    specs = parse_specs(text)
    changed = specs != list(item.specs or [])
    item.specs = specs
    if changed:
        n = rerender_specs(item, user.full_name)
        _back_to_draft(item, user.full_name, "Sửa thông số sản phẩm" + (f", ghép lại {n} ảnh" if n else ""))
    if checked != item.specs_checked or changed:
        item.specs_checked = checked
        content_svc._event(item, user.full_name, "Đã kiểm thông số" if checked else "Bỏ đánh dấu đã kiểm thông số")
    session.commit()
    return item


def specs_form(item: ContentItem) -> str:
    return specs_text(item.specs or [])


def stale(session: Session, item: ContentItem) -> WebItem | None:
    """Sản phẩm trên web đã đổi (tên, SKU, link, ảnh, thông số) sau khi tạo bài: trả về dữ liệu mới để báo."""
    if not item.product_ref or not (item.product_data or {}).get("fp"):
        return None
    w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "product",
                                             WebItem.wp_id == int(item.product_ref.split(":")[1])))
    return w if w is not None and fingerprint(w) != item.product_data["fp"] else None


def today() -> date:
    return datetime.now(_VN).date()


# ---------- Đợt 2: đề xuất cập nhật trang cũ, so sánh thay đổi, bản nháp đã cũ ----------

UPDATABLE = ("post", "page")   # app thay được nội dung qua WordPress (dùng đúng ID bài cũ)


def is_proposal_only(item: ContentItem) -> bool:
    """Đề xuất cập nhật trang sản phẩm WooCommerce: app chưa ghi được lên web, người duyệt chép tay trong wp-admin."""
    return item.purpose == "CAP_NHAT" and not item.update_ref


def _web_item(session: Session, client_id: int, kind: str, wp_id: int) -> WebItem:
    w = session.scalar(select(WebItem).where(WebItem.client_id == client_id, WebItem.kind == kind,
                                             WebItem.wp_id == wp_id))
    if w is None:
        raise BusinessError("NOT_FOUND", "Không thấy bài này trong dữ liệu lấy từ web.", status=404)
    return w


def propose_update(session: Session, user: User, client_id: int, wp_id: int, target: str, note: str,
                   planned_date: str = "") -> ContentItem:
    """Bản đề xuất cập nhật một trang cũ của sản phẩm. `target`: "product:<id>" (chính trang sản phẩm) hoặc
    "post:<id>" / "page:<id>" (bài cùng sản phẩm). Nội dung đang công khai giữ nguyên tới khi bản cập nhật được duyệt;
    bài viết / trang thì duyệt xong mới thay đúng ID bài cũ (có Hoàn tác), trang sản phẩm thì app chỉ soạn đề xuất."""
    from . import content as content_svc
    from .content_plan import _source, create_update_from_web, SOURCE_CHARS
    client = get_client(session, user, client_id)
    note = " ".join((note or "").split())
    if not note:
        raise BusinessError("NOTE_REQUIRED", "Ghi rõ trang cũ cần cập nhật gì (vd. thêm thông số, sửa đoạn lỗi thời).")
    w = product_of(session, client.id, int(wp_id))
    kind, _, tid = (target or "").partition(":")
    if kind not in ("product", *UPDATABLE) or not tid.isdigit():
        raise BusinessError("BAD_TARGET", "Chọn trang cần cập nhật.")
    t = w if kind == "product" and int(tid) == w.wp_id else _web_item(session, client.id, kind, int(tid))
    if kind == "product" and t is not w:
        raise BusinessError("BAD_TARGET", "Chỉ đề xuất cập nhật trang của chính sản phẩm này.")
    ref = f"{kind}:{t.wp_id}"
    busy = session.scalars(select(ContentItem).where(ContentItem.client_id == client.id, ContentItem.status.in_(OPEN),
                                                     ContentItem.purpose == "CAP_NHAT")).all()
    for it in busy:
        if (it.update_ref == ref) or (kind == "product" and not it.update_ref and it.product_ref == f"product:{w.wp_id}"):
            raise BusinessError("SAME_PURPOSE", f"Đã có bản đề xuất cập nhật trang này chưa xong: \"{it.title}\". "
                                                "Mở bài đó để sửa tiếp.")
    data = snapshot(w)
    maker = maker_of(w.title)
    if kind in UPDATABLE:
        item = create_update_from_web(session, user, client, t, reason=f"Cập nhật theo sản phẩm {w.title}: {note}",
                                      planned=content_svc._parse_date(planned_date))
    else:
        item = ContentItem(client_id=client.id, title=w.title[:300], channel="WEB",
                           planned_date=content_svc._parse_date(planned_date),
                           request_note=f"Đề xuất cập nhật mô tả trang sản phẩm: {note}. Trang cũ: {w.link}",
                           update_source=_source(w.content)[:SOURCE_CHARS])
        session.add(item)
        content_svc._event(item, user.full_name, "Tạo bản đề xuất cập nhật trang sản phẩm",
                           "App không ghi đè trang sản phẩm: duyệt xong chép nội dung vào wp-admin.")
        if client.auto_write:
            from .models import WRITERS
            item.ai_status, item.ai_changed_at = "QUEUED", func.now()
            content_svc._event(item, user.full_name, f"Tự gửi {WRITERS[client.ai_writer]} viết")
    item.purpose, item.product_ref, item.target_url = "CAP_NHAT", f"product:{w.wp_id}", t.link
    item.product_data, item.maker = data, maker
    item.specs = tidy_specs(list(w.specs or []), w.title, maker)
    audit.log(session, user.id, "content.product_update", client.id, content_id=item.id, target=ref)
    session.commit()
    return item


def changes(item: ContentItem, context: int = 1) -> list[tuple[str, str]]:
    """So bài cũ (chữ lấy về lúc tạo) với bản mới, theo từng dòng: [("add"|"del"|"same"|"gap", chữ)]."""
    import difflib
    from . import markdown
    if not item.update_source or not item.body:
        return []
    old = [ln.strip() for ln in item.update_source.splitlines() if ln.strip()]
    new = [ln.strip() for ln in markdown.to_text(item.body).splitlines() if ln.strip()]
    rows: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            same = old[i1:i2]
            if len(same) > 2 * context + 1:
                rows += [("same", x) for x in same[:context]]
                rows.append(("gap", f"… {len(same) - 2 * context} dòng giữ nguyên …"))
                rows += [("same", x) for x in same[-context:]] if context else []
            else:
                rows += [("same", x) for x in same]
            continue
        rows += [("del", x) for x in old[i1:i2]]
        rows += [("add", x) for x in new[j1:j2]]
    return rows


def refresh_from_web(session: Session, user: User, item_id: int, http=None) -> ContentItem:
    """Người dùng chủ động cập nhật bản nháp theo dữ liệu sản phẩm mới trên web: thông số, ảnh mẫu Thông số.
    Phải tick lại "Đã kiểm thông số"; bài đã qua nhóm duyệt thì về nháp. Không đụng bài đã duyệt / đã đăng."""
    from . import content as content_svc
    from .images import _back_to_draft, rerender_specs, save_photo
    item = content_svc.get_item(session, user, item_id)
    if item.status not in content_svc.EDITABLE:
        raise BusinessError("LOCKED", "Bài đã duyệt hoặc đã đăng: giữ nguyên bản đó. Muốn đổi thì bấm \"Đưa về nháp\".")
    w = stale(session, item)
    if w is None:
        raise BusinessError("NOT_STALE", "Dữ liệu sản phẩm trên web chưa đổi so với lúc tạo bài.")
    old = dict(item.product_data or {})
    data = snapshot(w)
    data["photo"] = old.get("photo", "")
    if w.featured_image and w.featured_image != old.get("image"):
        try:
            data["photo"] = save_photo(item.client_id, content_svc.wordpress_for(session, item.client_id, http)
                                       .fetch_image(w.featured_image), "ảnh sản phẩm")
            for im in item.images:
                if im.template == "THONG_SO" and im.photo1 == old.get("photo"):
                    im.photo1 = data["photo"]
        except BusinessError as e:
            content_svc._event(item, user.full_name, "Không tải được ảnh sản phẩm mới", e.message)
    item.product_data = data
    item.maker = maker_of(w.title)
    item.specs = tidy_specs(list(w.specs or []), w.title, item.maker)
    item.specs_checked = False
    n = rerender_specs(item, user.full_name)
    _back_to_draft(item, user.full_name, "Cập nhật theo dữ liệu sản phẩm mới trên web"
                   + (f", ghép lại {n} ảnh" if n else "") + "; cần kiểm lại thông số")
    session.commit()
    return item


# ---------- Đợt 3: bài web chủ đề khác ----------

@dataclass
class Near:
    title: str
    link: str
    where: str
    why: str


def near_existing(session: Session, client: Client, w: WebItem, title: str) -> list[Near]:
    """Bài đã có mà tiêu đề mới vẫn gần: trùng tiêu đề theo chữ (mức "có thể trùng" của quét trùng), hoặc gần như
    chép lại tên trang sản phẩm. Cùng model khác ý thì không tính."""
    out: list[Near] = []
    if _title_score(title, w.title) >= web_index.DUP_SCORE:
        out.append(Near(w.title, w.link, "Trên web · Sản phẩm", "Tiêu đề gần như tên trang sản phẩm: dễ thành trang trùng"))
    for m in web_index.similar(session, client.id, title, limit=5):
        if m.is_dup and m.link != w.link:
            out.append(Near(m.title, m.link, m.where, f"Tiêu đề giống {round(m.score * 100)}%"))
    return out


def write_new_topic(session: Session, user: User, client_id: int, wp_id: int, title: str, angle: str,
                    planned_date: str = "", confirm_reason: str = "") -> ContentItem:
    """Bài web mới với góc khác về sản phẩm (tư vấn, so sánh, hướng dẫn...), dẫn link nội bộ về trang sản phẩm.
    Vẫn gần nội dung cũ thì phải ghi lý do viết mới."""
    from . import content as content_svc
    from .models import WRITERS
    client = get_client(session, user, client_id)
    w = product_of(session, client.id, int(wp_id))
    title, angle = " ".join((title or "").split()), " ".join((angle or "").split())
    if not angle:
        raise BusinessError("ANGLE_REQUIRED", "Ghi rõ mục đích hoặc góc nội dung mới (vd. tư vấn chọn máy cho văn phòng).")
    if not title:
        raise BusinessError("TITLE_REQUIRED", "Nhập tiêu đề / chủ đề bài mới.")
    web_index.sync_if_stale(session, client)
    near = near_existing(session, client, w, title)
    reason = " ".join((confirm_reason or "").split())
    if near and not reason:
        raise BusinessError("NEAR_EXISTING", "Chủ đề này vẫn gần nội dung đã có: "
                            + "; ".join(f"{n.title} ({n.why})" for n in near[:3])
                            + ". Đổi tiêu đề / góc viết, hoặc ghi lý do vẫn viết mới.")
    maker = maker_of(w.title)
    item = ContentItem(client_id=client.id, title=title[:300], channel="WEB", purpose="CHU_DE_KHAC",
                       planned_date=content_svc._parse_date(planned_date), product_ref=f"product:{w.wp_id}",
                       target_url=w.link, product_data=snapshot(w), maker=maker,
                       specs=tidy_specs(list(w.specs or []), w.title, maker),
                       request_note=f"Góc nội dung: {angle}. Dẫn link nội bộ về trang sản phẩm {w.title}: {w.link}")
    session.add(item)
    content_svc._event(item, user.full_name, "Tạo bài web chủ đề khác về sản phẩm",
                       f"Góc: {angle} · trang sản phẩm {w.link}"
                       + ("\nGần bài đã có: " + "; ".join(f"{n.title} ({n.link})" for n in near) if near else "")
                       + (f"\nLý do vẫn viết mới: {reason}" if near else ""))
    if near:
        item.dup_note = ("\n".join(f"{n.title} ({n.where})" for n in near) + f"\nĐã xác nhận viết mới: {reason}")[:2000]
    if client.auto_write:
        item.ai_status, item.ai_changed_at = "QUEUED", func.now()
        content_svc._event(item, user.full_name, f"Tự gửi {WRITERS[client.ai_writer]} viết")
    session.flush()
    audit.log(session, user.id, "content.product_topic", client.id, content_id=item.id, wp_id=w.wp_id)
    session.commit()
    return item
