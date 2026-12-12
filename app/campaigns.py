"""Growth OS Đợt 3 (D3-1, D3-5): chiến dịch nhỏ + kế hoạch có phiên bản + link theo dõi.

- Chiến dịch có mã (C-2611-136X) để nhân viên ghi vào báo giá/đơn và để gắn UTM; mã giới thiệu ngắn (vd. TD136X) để
  khách đọc khi gọi/nhắn.
- Kế hoạch theo phiên bản; chỉ Chủ duyệt. Duyệt kế hoạch thì chiến dịch chuyển Đang chạy. Tạm dừng là cờ, không hủy gì.
- UTM CHỈ cho link từ kênh ngoài (Facebook, Zalo, Google Maps, sàn, email, tin nhắn) về web khách; link nội bộ giữa các
  trang web không gắn UTM. Link ngắn /r/<mã> chỉ chuyển về đúng tên miền web của khách (không thành link chuyển hướng
  tự do cho người ngoài lợi dụng).
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client, plain
from .errors import BusinessError
from .models import (CAMPAIGN_GOALS, LINK_CHANNELS, Campaign, CampaignPlan, CampaignProduct, Client, Product,
                     TrackingLink, User, WebConnection)

CODE_RE = re.compile(r"^C-\d{4}-[A-Z0-9]{2,12}$")
REF_RE = re.compile(r"^[A-Z0-9]{3,12}$")
PLAN_CHANNELS = {"WEB": "Web"} | {k: v[0] for k, v in LINK_CHANNELS.items()}
MAX_PLAN_ROWS = 60


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được việc này.", status=403)


def _date(raw: str, label: str) -> date:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        raise _bad(f"{label} chưa đúng (chọn ngày).")


def _slug(text: str, n: int = 8) -> str:
    return re.sub(r"[^A-Z0-9]", "", plain(text).upper())[:n]


def list_campaigns(session: Session, user: User, client_id: int) -> list[Campaign]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(Campaign).where(Campaign.client_id == client.id)
                                .order_by(Campaign.start_date.desc(), Campaign.id.desc())))


def get_campaign(session: Session, user: User, campaign_id: int) -> Campaign:
    c = session.get(Campaign, campaign_id)
    if c is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy chiến dịch.", status=404)
    get_client(session, user, c.client_id)  # kiểm người dùng được giao khách này
    return c


def products_of(session: Session, c: Campaign) -> list[Product]:
    return list(session.scalars(select(Product).join(CampaignProduct, CampaignProduct.product_id == Product.id)
                                .where(CampaignProduct.campaign_id == c.id).order_by(Product.ext_code)))


def _values(session: Session, client: Client, form: dict, getlist) -> dict:
    name = " ".join((form.get("name") or "").split())[:200]
    if not name:
        raise _bad("Nhập tên chiến dịch.")
    goal = (form.get("goal") or "DOANH_SO").strip()
    if goal not in CAMPAIGN_GOALS:
        raise _bad("Mục tiêu không hợp lệ.")
    start, end = _date(form.get("start_date", ""), "Ngày bắt đầu"), _date(form.get("end_date", ""), "Ngày kết thúc")
    if end < start:
        raise _bad("Ngày kết thúc phải sau ngày bắt đầu.")
    if (end - start).days > 120:
        raise _bad("Chiến dịch nhỏ tối đa 4 tháng. Dài hơn thì chia thành nhiều chiến dịch.")
    channels = [ch for ch in getlist("channels") if ch in PLAN_CHANNELS]
    ref = (form.get("ref_code") or "").strip().upper()
    if ref and not REF_RE.match(ref):
        raise _bad("Mã giới thiệu 3–12 chữ in hoa không dấu hoặc số, vd. TD136X.")
    kpi = {}
    for key in ("khach_hoi", "don"):
        raw = (form.get(f"kpi_{key}") or "").strip()
        if raw:
            if not raw.isdigit():
                raise _bad("Chỉ tiêu khách hỏi / đơn phải là số.")
            kpi[key] = int(raw)
    return {"name": name, "goal": goal, "start_date": start, "end_date": end, "channels": channels, "ref_code": ref,
            "kpi": kpi, "note": (form.get("note") or "").strip()[:2000]}


def _new_code(session: Session, start: date, hint: str) -> str:
    base = f"C-{start:%y%m}-{_slug(hint) or 'CD'}"
    code, n = base, 2
    while session.scalar(select(Campaign.id).where(Campaign.code == code)):
        code, n = f"{base[:21]}{n}", n + 1
    return code


def _set_products(session: Session, c: Campaign, ids: list[int]) -> None:
    ok = set(session.scalars(select(Product.id).where(Product.client_id == c.client_id, Product.id.in_(ids)))) \
        if ids else set()
    session.execute(delete(CampaignProduct).where(CampaignProduct.campaign_id == c.id))
    for pid in sorted(ok):
        session.add(CampaignProduct(client_id=c.client_id, campaign_id=c.id, product_id=pid))


def _ids(getlist) -> list[int]:
    return [int(x) for x in getlist("product_ids") if str(x).isdigit()]


def create(session: Session, user: User, client_id: int, form: dict, getlist=None) -> Campaign:
    getlist = getlist or (lambda k: [])
    client = get_client(session, user, client_id)
    v = _values(session, client, form, getlist)
    ids = _ids(getlist)
    hint = ""
    if ids:
        p = session.get(Product, ids[0])
        hint = (p.model or p.ext_code) if p is not None and p.client_id == client.id else ""
    code = (form.get("code") or "").strip().upper() or _new_code(session, v["start_date"], hint or v["name"])
    if not CODE_RE.match(code):
        raise _bad("Mã chiến dịch dạng C-YYMM-XXXX, vd. C-2612-136X (để trống để app tự đặt).")
    c = Campaign(client_id=client.id, code=code, created_by=user.full_name, **v)
    session.add(c)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise _bad("Mã chiến dịch hoặc mã giới thiệu đã dùng cho chiến dịch khác.")
    _set_products(session, c, ids)
    audit.log(session, user.id, "campaign.create", client.id, campaign_id=c.id, code=c.code)
    session.commit()
    return c


def update_info(session: Session, user: User, campaign_id: int, form: dict, getlist=None) -> Campaign:
    getlist = getlist or (lambda k: [])
    c = get_campaign(session, user, campaign_id)
    if c.status in ("KET_THUC", "DA_DANH_GIA"):
        raise _bad("Chiến dịch đã kết thúc, không sửa nữa.")
    v = _values(session, c.client, form, getlist)
    for k, val in v.items():
        setattr(c, k, val)
    _set_products(session, c, _ids(getlist))
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise _bad("Mã giới thiệu đã dùng cho chiến dịch khác.")
    audit.log(session, user.id, "campaign.update", c.client_id, campaign_id=c.id)
    session.commit()
    return c


# ---------- Kế hoạch ----------

def plans(session: Session, c: Campaign) -> list[CampaignPlan]:
    return list(session.scalars(select(CampaignPlan).where(CampaignPlan.campaign_id == c.id)
                                .order_by(CampaignPlan.version.desc())))


def latest_plan(session: Session, c: Campaign) -> CampaignPlan | None:
    return session.scalar(select(CampaignPlan).where(CampaignPlan.campaign_id == c.id)
                          .order_by(CampaignPlan.version.desc()).limit(1))


def approved_plan(session: Session, c: Campaign) -> CampaignPlan | None:
    return session.scalar(select(CampaignPlan).where(CampaignPlan.campaign_id == c.id,
                                                     CampaignPlan.status == "DA_DUYET").limit(1))


def parse_schedule(text: str) -> list[dict]:
    """Mỗi dòng: "Tuần 1 | Facebook | Bài giới thiệu hộp mực 136X" (kênh có thể bỏ). Dòng trống bỏ qua."""
    names = {plain(v).upper(): k for k, v in PLAN_CHANNELS.items()} | {k: k for k in PLAN_CHANNELS}
    rows = []
    for line in (text or "").splitlines():
        parts = [" ".join(x.split()) for x in line.split("|")]
        parts = [x for x in parts if x]
        if not parts:
            continue
        if len(parts) == 1:
            raise _bad(f"Dòng \"{line.strip()[:60]}\" cần dạng: Tuần 1 | Kênh | Việc.")
        when, title = parts[0][:40], parts[-1][:300]
        channel = ""
        if len(parts) >= 3:
            channel = names.get(plain(parts[1]).upper().replace(" ", ""), "") or names.get(plain(parts[1]).upper(), "")
            if not channel:
                raise _bad(f"Kênh \"{parts[1]}\" không có. Dùng: {', '.join(PLAN_CHANNELS.values())}.")
        rows.append({"when": when, "channel": channel, "title": title})
    if len(rows) > MAX_PLAN_ROWS:
        raise _bad(f"Tối đa {MAX_PLAN_ROWS} dòng lịch.")
    return rows


def schedule_text(plan: CampaignPlan | None) -> str:
    if plan is None:
        return ""
    return "\n".join(" | ".join(x for x in (r["when"], PLAN_CHANNELS.get(r["channel"], ""), r["title"]) if x)
                     for r in plan.plan.get("weeks", []))


def save_plan(session: Session, user: User, campaign_id: int, form: dict, made_by: str = "") -> CampaignPlan:
    c = get_campaign(session, user, campaign_id)
    p = add_plan(session, c, form, made_by or user.full_name)
    audit.log(session, user.id, "campaign.plan_save", c.client_id, campaign_id=c.id, version=p.version)
    session.commit()
    return p


def add_plan(session: Session, c: Campaign, form: dict, made_by: str) -> CampaignPlan:
    """Ghi một bản kế hoạch nháp mới (không commit). Người soạn hay Giám đốc AI soạn đều qua đây."""
    if c.status in ("KET_THUC", "DA_DANH_GIA"):
        raise _bad("Chiến dịch đã kết thúc.")
    plan = {"message": (form.get("message") or "").strip()[:2000], "weeks": parse_schedule(form.get("schedule", "")),
            "kpi_note": (form.get("kpi_note") or "").strip()[:1000],
            "cost_note": (form.get("cost_note") or "").strip()[:1000]}
    last = latest_plan(session, c)
    p = CampaignPlan(client_id=c.client_id, campaign_id=c.id, version=(last.version + 1) if last else 1, plan=plan,
                     made_by=made_by[:120])
    session.add(p)
    session.flush()
    return p


def plan_problems(session: Session, c: Campaign, p: CampaignPlan | None) -> list[str]:
    out = []
    if p is None:
        return ["Chưa có kế hoạch."]
    if not p.plan.get("message"):
        out.append("Kế hoạch chưa có thông điệp chính.")
    if not p.plan.get("weeks"):
        out.append("Kế hoạch chưa có dòng lịch nào.")
    if not products_of(session, c):
        out.append("Chiến dịch chưa chọn sản phẩm.")
    return out


def approve_plan(session: Session, user: User, campaign_id: int) -> CampaignPlan:
    _owner(user)
    c = get_campaign(session, user, campaign_id)
    if c.status in ("KET_THUC", "DA_DANH_GIA"):
        raise _bad("Chiến dịch đã kết thúc.")
    if (c.auto or {}).get("one_cancelled"):
        raise _bad("ONE đã hủy yêu cầu giao chiến dịch này nên không duyệt kế hoạch được. Cần chạy thì giao lại từ ONE.")
    p = latest_plan(session, c)
    if p is not None and p.status == "DA_DUYET":
        raise _bad("Kế hoạch mới nhất đã được duyệt rồi.")
    bad = plan_problems(session, c, p)
    if bad:
        raise _bad("Chưa duyệt được: " + " ".join(bad))
    now = datetime.now(timezone.utc)
    session.execute(update(CampaignPlan).where(CampaignPlan.campaign_id == c.id, CampaignPlan.status == "DA_DUYET")
                    .values(status="HET_HIEU_LUC"))
    p.status, p.approved_by, p.approved_at = "DA_DUYET", user.full_name, now
    c.approved_by, c.approved_at = user.full_name, now
    if c.status == "NHAP":
        c.status = "DANG_CHAY"
    audit.log(session, user.id, "campaign.plan_approve", c.client_id, campaign_id=c.id, version=p.version)
    session.commit()
    return p


def set_paused(session: Session, user: User, campaign_id: int, paused: bool) -> Campaign:
    _owner(user)
    c = get_campaign(session, user, campaign_id)
    if c.status != "DANG_CHAY":
        raise _bad("Chỉ tạm dừng / tiếp tục chiến dịch đang chạy.")
    c.paused = paused
    audit.log(session, user.id, "campaign.pause" if paused else "campaign.resume", c.client_id, campaign_id=c.id)
    session.commit()
    return c


def close(session: Session, user: User, campaign_id: int) -> Campaign:
    _owner(user)
    c = get_campaign(session, user, campaign_id)
    if c.status != "DANG_CHAY":
        raise _bad("Chỉ kết thúc chiến dịch đang chạy.")
    c.status, c.paused = "KET_THUC", False
    audit.log(session, user.id, "campaign.close", c.client_id, campaign_id=c.id)
    from . import campaign_review
    campaign_review.on_close(session, c)
    session.commit()
    return c


def runnable(c: Campaign) -> bool:
    """Máy (Trưởng nhóm, worker) chỉ làm việc mới cho chiến dịch đang chạy và không tạm dừng."""
    return c.status == "DANG_CHAY" and not c.paused


# ---------- Link theo dõi (UTM, link ngắn) ----------

def web_host(session: Session, client: Client) -> str:
    conn = session.get(WebConnection, client.id)
    raw = (conn.wp_url if conn else "") or client.website or ""
    if raw and "://" not in raw:
        raw = "https://" + raw
    return (urlparse(raw).hostname or "").lower().removeprefix("www.")


def _same_site(host: str, site: str) -> bool:
    host = (host or "").lower().removeprefix("www.")
    return bool(site) and (host == site or host.endswith("." + site))


def with_utm(target: str, utm: dict) -> str:
    u = urlparse(target)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not k.startswith("utm_")]
    q += [(k, utm[k]) for k in ("utm_source", "utm_medium", "utm_campaign", "utm_content") if utm.get(k)]
    return urlunparse(u._replace(query=urlencode(q)))


def links(session: Session, c: Campaign) -> list[TrackingLink]:
    return list(session.scalars(select(TrackingLink).where(TrackingLink.campaign_id == c.id)
                                .order_by(TrackingLink.id.desc())))


def create_link(session: Session, user: User, campaign_id: int, channel: str, target: str, label: str = "",
                content_code: str = "") -> TrackingLink:
    c = get_campaign(session, user, campaign_id)
    if channel not in LINK_CHANNELS:
        raise _bad("Chọn kênh ngoài sẽ đăng link (Facebook, Zalo, Google Maps…). Link giữa các trang web không gắn UTM.")
    target = (target or "").strip()
    u = urlparse(target)
    site = web_host(session, c.client)
    if u.scheme not in ("http", "https") or not _same_site(u.hostname or "", site):
        raise _bad(f"Link đích phải là trang trên web của khách ({site or 'chưa có web: nhập ở Kết nối web'}).")
    _, source, medium = LINK_CHANNELS[channel]
    utm = {"utm_source": source, "utm_medium": medium, "utm_campaign": c.code.lower(),
           "utm_content": re.sub(r"[^a-z0-9-]", "", plain(content_code).lower().replace(" ", "-"))[:40]}
    for _ in range(5):
        slug = secrets.token_urlsafe(5).replace("-", "").replace("_", "")[:6].lower()
        if len(slug) == 6 and not session.scalar(select(TrackingLink.id).where(TrackingLink.slug == slug)):
            break
    else:
        raise BusinessError("BUSY", "Chưa tạo được mã link, bấm lại.")
    link = TrackingLink(client_id=c.client_id, campaign_id=c.id, slug=slug, channel=channel, target_url=target[:500],
                        utm={k: v for k, v in utm.items() if v}, label=" ".join((label or "").split())[:200],
                        created_by=user.full_name)
    session.add(link)
    session.flush()
    audit.log(session, user.id, "campaign.link_create", c.client_id, campaign_id=c.id, link_id=link.id)
    session.commit()
    return link


def full_url(link: TrackingLink) -> str:
    return with_utm(link.target_url, link.utm)


def follow(session: Session, slug: str) -> str:
    """Link ngắn công khai: đếm lượt bấm rồi trả link đích có UTM. Đích luôn là web khách (đã kiểm lúc tạo)."""
    link = session.scalar(select(TrackingLink).where(TrackingLink.slug == (slug or "").lower()[:16]))
    if link is None:
        raise BusinessError("NOT_FOUND", "Link không còn.", status=404)
    session.execute(update(TrackingLink).where(TrackingLink.id == link.id)
                    .values(clicks=TrackingLink.clicks + 1, last_click_at=datetime.now(timezone.utc)))
    session.commit()
    return full_url(link)
