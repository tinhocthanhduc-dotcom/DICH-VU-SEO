"""Landing page chiến dịch (Growth OS, PRD M6-7): soạn → Chủ duyệt → đẩy lên WordPress dạng NHÁP → người bấm Đăng trên web.

- Nội dung nằm trong campaigns.landing (JSONB). Ghi đè cả dict mỗi lần đổi (SQLAlchemy không theo dõi sửa lồng).
- Máy AI trên Z2 soạn qua /ai/landing/viec (loại LANDING_CD), trả JSON → thành bản NHÁP. Lệnh gửi máy KHÔNG có SĐT;
  giá bán ERP (đã gồm VAT) chỉ gửi khi thương hiệu cho ghi giá (clients.price_ok, anh bỏ quy tắc giấu giá 11/12/2026).
- Luật cứng (giống plugin thanhduc-tools): không hứa số phút/giờ, không "rẻ nhất/tốt nhất/số 1"; giá tiền chỉ cấm khi
  Hồ sơ thương hiệu ghi "giá" ở ô Không được nói.
  Người nhập thì báo lỗi ngay; máy soạn thì bỏ dòng vi phạm và ghi lại để người xem.
- Duyệt lưu dấu băm nội dung; đẩy lên web chỉ khi dấu băm còn khớp (sửa sau duyệt thì phải duyệt lại).
- App chỉ tạo/sửa trang NHÁP. Trang đã đăng thì không ghi đè. Sau khi người bấm Đăng trên web, nút "Kiểm tra đã đăng"
  lấy link thật và tạo sẵn link theo dõi Facebook / Zalo / Google Maps trỏ về trang.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, campaigns
from .clients import plain, price_ok
from .errors import BusinessError
from .models import CAMPAIGN_GOALS, Campaign, TrackingLink, User

KIND = "LANDING_CD"
ACTOR = "Máy soạn landing"
STUCK_MINUTES = 30
AUTO_LINKS = ("FACEBOOK", "ZALO", "GBP")
STATUSES = {"": "Chưa có", "NHAP": "Bản nháp", "DA_DUYET": "Đã duyệt", "DA_DAY": "Đã đẩy lên web (nháp)",
            "DA_DANG": "Đang chạy trên web"}

_RULES = (
    (re.compile(r"\d[\d.,]*\s*(?:đ|₫|vnđ|vnd|đồng|nghìn|ngàn|triệu|tr)(?![^\W_])", re.I), "có giá tiền"),
    # "k" chỉ tính khi là số nguyên từ 2 chữ số (50k, 250k): "2.6k" là số trang mực in, không phải giá.
    (re.compile(r"(?<![\d.,])\d{2,}\s*k(?![^\W_])", re.I), "có giá tiền"),
    (re.compile(r"\bgiá\s*(?:chỉ\s*)?(?:từ\s*)?:?\s*\d", re.I), "có giá tiền"),
    (re.compile(r"\d+\s*(?:-\s*\d+\s*)?phút", re.I), "hứa số phút"),
    (re.compile(r"(?:trong|sau|chỉ)\s*(?:vòng\s*)?\d+\s*(?:giờ|tiếng|h)(?![^\W_])", re.I), "hứa số giờ"),
    (re.compile(r"rẻ nhất|tốt nhất|số\s*1\b|số một|hàng đầu|duy nhất", re.I), "so sánh tuyệt đối"),
)


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def blocked(text: str, allow_price: bool = False) -> str:
    """Lý do câu này không được lên web, '' nếu được."""
    for rx, why in _RULES:
        if allow_price and why == "có giá tiền":
            continue
        if rx.search(text or ""):
            return why
    return ""


def _cut(text, n: int) -> str:
    return " ".join(str(text or "").split())[:n]


def slugify(text: str) -> str:
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", plain(text or ""))).strip("-")[:80]


def clean(raw: dict, strict: bool, allow_price: bool = False) -> tuple[dict, list[str]]:
    """Chuẩn hóa nội dung landing. strict=True (người nhập): dòng vi phạm thành lỗi. False (máy): bỏ dòng, ghi cảnh báo."""
    warn: list[str] = []

    def keep(label: str, text, n: int) -> str:
        text = _cut(text, n)
        why = blocked(text, allow_price) if text else ""
        if why:
            msg = f'{label} {why}: "{text[:60]}"'
            if strict:
                raise _bad(msg + ". Bỏ chỗ đó rồi lưu lại (thợ ghi \"có mặt trong ngày\").")
            warn.append(msg + " (đã bỏ)")
            return ""
        return text

    data = {"tieu_de": keep("Tiêu đề", raw.get("tieu_de"), 120), "mo_ta": keep("Câu giới thiệu", raw.get("mo_ta"), 300),
            "loi_ich": [], "hoi_dap": [], "noi_dung": [], "slug": slugify(raw.get("slug") or ""),
            "index": bool(raw.get("index"))}
    for line in list(raw.get("loi_ich") or [])[:6]:
        t = keep("Lợi ích", line if isinstance(line, str) else "", 140)
        if t:
            data["loi_ich"].append(t)
    for qa in list(raw.get("hoi_dap") or [])[:8]:
        if not isinstance(qa, dict):
            continue
        q, a = keep("Câu hỏi", qa.get("hoi"), 160), keep("Câu trả lời", qa.get("dap"), 600)
        if q and a:
            data["hoi_dap"].append({"hoi": q, "dap": a})
    body = raw.get("noi_dung") or []
    if isinstance(body, str):
        body = body.splitlines()
    for para in list(body)[:20]:
        t = keep("Đoạn nội dung", para if isinstance(para, str) else "", 800)
        if t:
            data["noi_dung"].append(t)
    return data, warn


def from_form(form: dict) -> dict:
    lines = lambda k: [x.strip() for x in (form.get(k) or "").splitlines() if x.strip()]  # noqa: E731
    qa = []
    for line in lines("hoi_dap"):
        q, sep, a = line.partition("|")
        if not sep:
            raise _bad(f'Dòng hỏi đáp cần dấu | giữa câu hỏi và trả lời: "{line[:60]}"')
        qa.append({"hoi": q.strip(), "dap": a.strip()})
    return {"tieu_de": form.get("tieu_de", ""), "mo_ta": form.get("mo_ta", ""), "loi_ich": lines("loi_ich"),
            "hoi_dap": qa, "noi_dung": lines("noi_dung"), "slug": form.get("slug", ""), "index": bool(form.get("index"))}


def landing(c: Campaign) -> dict:
    return dict(c.landing or {})


def data_of(c: Campaign) -> dict:
    return dict(landing(c).get("data") or {})


def form_text(c: Campaign) -> dict:
    d = data_of(c)
    return {"tieu_de": d.get("tieu_de", ""), "mo_ta": d.get("mo_ta", ""), "loi_ich": "\n".join(d.get("loi_ich", [])),
            "hoi_dap": "\n".join(f"{x['hoi']} | {x['dap']}" for x in d.get("hoi_dap", [])),
            "noi_dung": "\n".join(d.get("noi_dung", [])), "slug": d.get("slug") or slugify(c.name),
            "index": d.get("index", False)}


def page_meta(session: Session, c: Campaign, d: dict) -> dict:
    """Dữ liệu meta _tdt_lp cho plugin web (đúng khóa campaign-landing.php đọc)."""
    return {"ma": c.code, "ref": c.ref_code or "", "tieu_de": d.get("tieu_de", ""), "mo_ta": d.get("mo_ta", ""),
            "loi_ich": d.get("loi_ich", []), "san_pham": [p.ext_code for p in campaigns.products_of(session, c)][:8],
            "hoi_dap": d.get("hoi_dap", []), "ket_thuc": c.end_date.isoformat(), "index": bool(d.get("index"))}


def page_html(d: dict) -> str:
    """Phần nội dung trang (giữa trang chiến dịch): dòng bắt đầu '## ' là tiêu đề nhỏ, còn lại là đoạn văn."""
    out = []
    for para in d.get("noi_dung", []):
        if para.startswith("## "):
            out.append(f"<h2>{html.escape(para[3:].strip())}</h2>")
        else:
            out.append(f"<p>{html.escape(para)}</p>")
    return "\n".join(out)


def fingerprint(session: Session, c: Campaign, d: dict) -> str:
    blob = json.dumps({"meta": page_meta(session, c, d), "html": page_html(d), "slug": d.get("slug", "")},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


LP_SUFFIX = "giao-tan-noi"


def taken_slug(session: Session, client_id: int, slug: str) -> str:
    """Tiêu đề trang web (sản phẩm / bài) đang dùng đúng đường dẫn này, trống = còn trống.
    Landing trùng đường dẫn trang sản phẩm thì khách mở link landing lại thấy trang sản phẩm (26/11/2026)."""
    from .models import WebItem
    if not slug:
        return ""
    w = session.scalar(select(WebItem).where(WebItem.client_id == client_id, WebItem.slug == slug).limit(1))
    return w.title if w is not None else ""


def free_slug(session: Session, client_id: int, slug: str) -> str:
    """Đường dẫn landing không trùng trang có sẵn trên web: trùng thì thêm "-giao-tan-noi" (rồi số)."""
    if not taken_slug(session, client_id, slug):
        return slug
    for i in range(1, 20):
        cand = f"{slug}-{LP_SUFFIX}" + (f"-{i}" if i > 1 else "")
        if not taken_slug(session, client_id, cand):
            return cand
    return f"{slug}-{LP_SUFFIX}-{int(datetime.now(timezone.utc).timestamp())}"


def problems(session: Session, c: Campaign) -> list[str]:
    from .models import WebConnection
    d, out = data_of(c), []
    if not d:
        return ["Chưa có nội dung landing."]
    if not d.get("tieu_de"):
        out.append("Chưa có tiêu đề lớn.")
    if len(d.get("loi_ich", [])) < 2:
        out.append("Cần ít nhất 2 lợi ích.")
    if not d.get("slug"):
        out.append("Chưa có đường dẫn trang.")
    elif landing(c).get("status") != "DA_DANG" and taken_slug(session, c.client_id, d["slug"]):
        out.append(f"Đường dẫn \"{d['slug']}\" trùng trang có sẵn trên web "
                   f"(\"{taken_slug(session, c.client_id, d['slug'])[:80]}\"), đổi đường dẫn khác.")
    if session.get(WebConnection, c.client_id) is None:
        out.append("Khách chưa có Kết nối web.")
    return out


def _editable(c: Campaign) -> None:
    if c.status in ("KET_THUC", "DA_DANH_GIA"):
        raise _bad("Chiến dịch đã kết thúc.")


def _write(c: Campaign, **changes) -> None:
    c.landing = {**landing(c), **changes}


def save(session: Session, user: User, campaign_id: int, form: dict) -> Campaign:
    c = campaigns.get_campaign(session, user, campaign_id)
    _editable(c)
    if landing(c).get("status") == "DA_DANG":
        raise _bad("Trang đã đăng trên web. Sửa trực tiếp trong wp-admin để không ghi đè trang đang chạy.")
    if (landing(c).get("ai") or {}).get("status") in ("CHO", "DANG"):
        raise _bad("Máy đang soạn landing, chờ máy trả bài rồi sửa.")
    d, _ = clean(from_form(form), strict=True, allow_price=price_ok(c.client))
    if not d["slug"]:
        d["slug"] = slugify(c.name)
    _write(c, data=d, status="NHAP", made_by=user.full_name[:120], updated_at=_now().isoformat(), warn=[],
           hash="", approved_by="", approved_at="")
    audit.log(session, user.id, "campaign.landing_save", c.client_id, campaign_id=c.id)
    session.commit()
    return c


def approve(session: Session, user: User, campaign_id: int) -> Campaign:
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    _editable(c)
    if landing(c).get("status") != "NHAP":
        raise _bad("Không có bản nháp landing chờ duyệt.")
    bad = problems(session, c)
    if bad:
        raise _bad("Chưa duyệt được: " + " ".join(bad))
    d = data_of(c)
    clean(d, strict=True, allow_price=price_ok(c.client))  # kiểm lại luật cứng lúc duyệt
    _write(c, status="DA_DUYET", hash=fingerprint(session, c, d), approved_by=user.full_name[:120],
           approved_at=_now().isoformat())
    audit.log(session, user.id, "campaign.landing_approve", c.client_id, campaign_id=c.id)
    session.commit()
    return c


def push(session: Session, user: User, campaign_id: int, http=None, publish: bool = False) -> Campaign:
    """Đẩy bản đã duyệt lên web. Mặc định là Trang NHÁP (người xem trước rồi bấm Đăng trong wp-admin);
    publish=True thì đăng công khai luôn và tự tạo link theo dõi (anh chốt 17/11/2026: không cần qua nháp)."""
    from .content import wordpress_for
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    _editable(c)
    lp = landing(c)
    if lp.get("status") not in ("DA_DUYET", "DA_DAY"):
        raise _bad("Duyệt landing trước khi đẩy lên web.")
    d = data_of(c)
    if lp.get("hash") != fingerprint(session, c, d):
        raise _bad("Nội dung hoặc sản phẩm chiến dịch đã đổi sau khi duyệt. Duyệt lại rồi đẩy.")
    wp = wordpress_for(session, c.client_id, http=http)
    meta = page_meta(session, c, d)
    payload = {"title": d["tieu_de"], "slug": d["slug"], "content": page_html(d), "status": "publish" if publish else "draft",
               "meta": {"_tdt_lp": json.dumps(meta, ensure_ascii=False)}}
    page_id = lp.get("wp_id")
    if page_id:
        try:
            current = wp.page(page_id)
        except BusinessError as e:
            if getattr(e, "web_status", 0) != 404:
                raise
            current, page_id = None, None  # trang đã bị xóa hẳn trên web: tạo trang mới
        if current is not None and current.get("status") not in ("draft", "pending"):
            raise _bad("Trang trên web đã đăng (hoặc đã vào thùng rác), app không ghi đè. Sửa trực tiếp trong wp-admin.")
    saved = wp.save_page(page_id, payload)
    got = (saved.get("meta") or {}).get("_tdt_lp") or ""
    warn = [] if got else ["Web chưa nhận dữ liệu trang chiến dịch: kiểm tra plugin thanhduc-tools đã lên bản 1.8.6.0."]
    _write(c, status="DA_DAY", wp_id=int(saved["id"]), link=str(saved.get("link") or ""), pushed_at=_now().isoformat(),
           pushed_by=user.full_name[:120], warn=warn)
    audit.log(session, user.id, "campaign.landing_push", c.client_id, campaign_id=c.id, wp_id=int(saved["id"]),
              publish=publish)
    if publish and saved.get("status") == "publish":
        _write(c, status="DA_DANG", live_at=landing(c).get("live_at") or _now().isoformat())
        session.commit()
        _auto_links(session, user, c, str(saved.get("link") or ""))
    session.commit()
    return c


def edit_url(c: Campaign, site_url: str) -> str:
    wp_id = landing(c).get("wp_id")
    return f"{site_url.rstrip('/')}/wp-admin/post.php?post={int(wp_id)}&action=edit" if wp_id and site_url else ""


def check_live(session: Session, user: User, campaign_id: int, http=None) -> tuple[Campaign, int]:
    """Hỏi web trang đã đăng chưa. Đăng rồi: lưu link thật, tạo link theo dõi Facebook / Zalo / Google Maps (một lần)."""
    from .content import wordpress_for
    c = campaigns.get_campaign(session, user, campaign_id)
    lp = landing(c)
    if not lp.get("wp_id"):
        raise _bad("Chưa đẩy landing lên web.")
    page = wordpress_for(session, c.client_id, http=http).page(lp["wp_id"])
    if page.get("status") != "publish":
        raise _bad("Trang trên web vẫn là bản nháp. Vào wp-admin xem trước rồi bấm Đăng, sau đó kiểm tra lại.")
    link = str(page.get("link") or "")
    _write(c, status="DA_DANG", link=link, live_at=lp.get("live_at") or _now().isoformat())
    session.commit()
    return c, _auto_links(session, user, c, link)


def _auto_links(session: Session, user: User, c: Campaign, link: str) -> int:
    """Trang đã đăng: tạo link theo dõi Facebook / Zalo / Google Maps (mỗi kênh một lần)."""
    made = 0
    if link and c.status in ("NHAP", "DANG_CHAY"):
        have = set(session.scalars(select(TrackingLink.channel).where(TrackingLink.campaign_id == c.id,
                                                                       TrackingLink.target_url == link[:500])))
        for ch in AUTO_LINKS:
            if ch not in have:
                campaigns.create_link(session, user, c.id, ch, link, "Landing page", "landing")
                made += 1
    return made


# ---------- Máy AI soạn (loại LANDING_CD) ----------

def request_ai(session: Session, user: User, campaign_id: int, may: str = "codex") -> Campaign:
    c = campaigns.get_campaign(session, user, campaign_id)
    _editable(c)
    if may not in ("codex", "claude"):
        raise _bad("Chọn máy Codex hoặc Claude.")
    lp = landing(c)
    if (lp.get("ai") or {}).get("status") in ("CHO", "DANG"):
        raise _bad("Máy đang soạn landing cho chiến dịch này, chờ máy trả bài.")
    if lp.get("status") == "DA_DANG":
        raise _bad("Trang đã đăng trên web, không soạn lại.")
    _write(c, ai={"status": "CHO", "by": may, "changed": _now().isoformat(), "asked_by": user.full_name[:120]})
    audit.log(session, user.id, "campaign.landing_ai", c.client_id, campaign_id=c.id, may=may)
    session.commit()
    return c


def prompt(session: Session, c: Campaign) -> str:
    from .products import latest_brief, verified_facts
    lines = [f"Bạn viết landing page (trang đích quảng cáo) cho {c.client.name}, cửa hàng ở TP.HCM. Viết tiếng Việt, "
             "xưng hô với khách là \"bạn\", câu ngắn, rõ, không sáo rỗng.",
             f"Chiến dịch: {c.name}. Mục tiêu: {CAMPAIGN_GOALS[c.goal]}."]
    plan = campaigns.approved_plan(session, c) or campaigns.latest_plan(session, c)
    if plan is not None and plan.plan.get("message"):
        lines.append(f"Thông điệp chính của chiến dịch: {' '.join(plan.plan['message'].split())[:500]}")
    if c.ref_code:
        lines.append(f"Trang đã tự hiện mã giới thiệu {c.ref_code}; không cần nhắc lại.")
    prods = campaigns.products_of(session, c)
    if prods:
        lines.append("Sản phẩm (trang đã tự hiện thẻ sản phẩm, đừng liệt kê lại từng mã):")
    show_price = price_ok(c.client)
    for p in prods:
        price = f", giá bán {p.sale_price:,} đ (đã gồm VAT)".replace(",", ".") if show_price and p.sale_price else ""
        lines.append(f"- {p.name}" + (f" (model {p.model})" if p.model else "") + price)
        b = latest_brief(session, p)
        if b is not None and b.status == "DA_KIEM":
            if b.messages:
                lines.append(f"  Thông điệp đã duyệt: {' '.join(b.messages.split())[:400]}")
            for f in verified_facts(b)[:8]:
                lines.append(f"  Đã kiểm: {f['text'][:200]}")
    lines += ["",
              "Trang đã có sẵn: dòng \"Thợ có mặt trong ngày\", nút Gọi / Zalo / Yêu cầu báo giá / Đặt hàng. Bạn chỉ soạn chữ.",
              ("Quy tắc bắt buộc: giá chỉ được ghi đúng giá bán ở trên (không có thì không nêu số tiền); " if show_price
               else "Quy tắc bắt buộc: KHÔNG ghi giá hay số tiền; ") + "KHÔNG hứa thời gian bằng phút hay giờ (chỉ được nói \"có mặt "
              "trong ngày\"); KHÔNG dùng \"rẻ nhất\", \"tốt nhất\", \"số 1\", \"hàng đầu\", \"duy nhất\"; không nhắc đối thủ; "
              "không bịa thông số, khuyến mãi, bảo hành ngoài dòng Đã kiểm ở trên.",
              "Độ dài: tiêu đề tối đa 70 ký tự, câu giới thiệu 1–2 câu, 3–5 lợi ích mỗi ý dưới 120 ký tự, 3–5 câu hỏi "
              "thường gặp, phần nội dung 3–6 đoạn (dòng bắt đầu \"## \" là tiêu đề nhỏ).",
              "Chỉ trả về JSON đúng mẫu, không giải thích thêm:",
              '{"tieu_de": "...", "mo_ta": "...", "loi_ich": ["..."], "hoi_dap": [{"hoi": "...", "dap": "..."}], '
              '"noi_dung": ["## ...", "đoạn văn ..."]}']
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 1) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    from . import ai_gate
    st = Campaign.landing["ai"]["status"].astext
    stuck = (_now() - timedelta(minutes=STUCK_MINUTES)).isoformat()
    for c in session.scalars(select(Campaign).where(st == "DANG", Campaign.landing["ai"]["changed"].astext < stuck)):
        _write(c, ai={**landing(c)["ai"], "status": "CHO"})
    rows = session.scalars(select(Campaign).where(st == "CHO", Campaign.landing["ai"]["by"].astext == may,
                                                  Campaign.client_id.notin_(ai_gate.blocked_client_ids(session)))
                           .order_by(Campaign.id).limit(limit).with_for_update(skip_locked=True)).all()
    out = []
    for c in rows:
        ai = landing(c)["ai"]
        if c.status in ("KET_THUC", "DA_DANH_GIA"):
            _write(c, ai={**ai, "status": ""})
            continue
        if not ai_gate.admit(session, c.client, KIND, c.id):
            continue
        _write(c, ai={**ai, "status": "DANG", "changed": _now().isoformat()})
        out.append({"id": c.id, "loai": KIND, "ten": f"{c.client.code} · {c.code} · landing", "lenh": prompt(session, c)})
    session.commit()
    return out


def _running(session: Session, campaign_id: int) -> Campaign:
    c = session.get(Campaign, campaign_id)
    if c is None or (landing(c).get("ai") or {}).get("status") != "DANG":
        raise BusinessError("NOT_RUNNING", "Chiến dịch này không có việc soạn landing đang chạy.", status=409)
    return c


def submit(session: Session, campaign_id: int, answer: str) -> dict:
    from .studio_auto import _json
    c = _running(session, campaign_id)
    ai = landing(c)["ai"]
    try:
        d, warn = clean(_json(answer), strict=False, allow_price=price_ok(c.client))
        if not d["tieu_de"] or len(d["loi_ich"]) < 2:
            raise BusinessError("BAD_ANSWER", "thiếu tiêu đề hoặc lợi ích (sau khi bỏ dòng vi phạm)")
    except BusinessError as e:
        _write(c, ai={**ai, "status": "LOI", "error": e.message[:300], "changed": _now().isoformat()})
        session.commit()
        return {"ok": False, "loi": e.message}
    if landing(c).get("status") == "DA_DANG":  # người đã đăng trang trong lúc máy soạn: không ghi đè
        _write(c, ai={**ai, "status": "LOI", "error": "Trang đã đăng trên web trong lúc máy soạn.", "changed": _now().isoformat()})
        session.commit()
        return {"ok": False, "loi": "trang đã đăng"}
    d["slug"] = data_of(c).get("slug") or slugify(c.name)
    d["index"] = bool(data_of(c).get("index"))
    _write(c, data=d, status="NHAP", made_by=f"{ACTOR} ({ai.get('by', '')})", updated_at=_now().isoformat(), warn=warn,
           hash="", approved_by="", approved_at="",
           ai={**ai, "status": "XONG", "error": "", "changed": _now().isoformat()})
    session.commit()
    return {"ok": True, "bo": len(warn)}


def fail(session: Session, campaign_id: int, reason: str) -> None:
    c = _running(session, campaign_id)
    _write(c, ai={**landing(c)["ai"], "status": "LOI", "error": (reason or "Máy không soạn được.")[:300],
                  "changed": _now().isoformat()})
    session.commit()
