"""Tự tạo nháp chiến dịch từ Cơ hội bán (17/11/2026).

Sáng Thứ 2, ngay sau lượt quét Cơ hội bán, app lấy đề xuất Biên tốt / Tồn chậm / Bán kèm (điểm cao trước) và tự làm
NHÁP chiến dịch đủ phần: chiến dịch 4 tuần từ mẫu (hộp mực: "Đẩy một mã hộp mực", hàng khác: "Đẩy một mã sản phẩm"),
mục tiêu tính từ nhịp bán, ngân sách gợi ý 0đ, landing nháp, bài Giới thiệu sản phẩm Facebook (máy viết) và bộ ảnh
sản phẩm (máy vẽ, thông số lấy từ web tự xác nhận). Anh chỉ bấm "Chạy" (duyệt kế hoạch + landing, đăng landing công
khai, tự duyệt + đăng bài Facebook và bộ ảnh; phần máy chưa xong thì lượt mỗi giờ làm nốt) hoặc "Bỏ" (xóa nháp, ẩn
đề xuất 4 tuần).

Giới hạn: mỗi khách tối đa `per_week` nháp mỗi tuần (mặc định 2, chọn 0–3); chỉ mã đã ghép trang sản phẩm trên web.
Soát trùng (22/11/2026): một mã chỉ trong một chiến dịch chưa kết thúc; sản phẩm đã đăng bài Facebook trong 30 ngày
thì dùng lại bài đó; nút Chạy kiểm lại, còn trùng thì cảnh báo và chỉ chạy khi anh bấm "Chạy dù trùng".
Giá / bảo hành không bao giờ được máy tự duyệt: bài có giá / bảo hành vẫn bị chặn như mọi bài (product_post.blockers).

Tự động hoàn toàn (anh chốt 22/11/2026):
- Nút "Tạo chiến dịch nháp" trên thẻ Cơ hội bán cũng làm nháp đủ bộ như sáng Thứ 2 (make_draft, by_hand), không còn
  ra chiến dịch trống; mã chưa ghép trang web thì mới tạo chiến dịch trống như cũ.
- Ô "Tự chạy" (mặc định bật): nháp làm xong, Zalo báo anh kèm link Hoãn; RUN_AFTER_HOURS giờ sau không hoãn thì máy tự
  bấm Chạy (run_due, lượt mỗi giờ). Không tự chạy khi: còn trùng, landing / kế hoạch còn thiếu, tự đăng đang Dừng, hoặc
  Zalo không gửi được cho anh (chưa báo được thì không bao giờ tự chạy). Không bao giờ tự "Chạy dù trùng".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, campaign_landing, campaign_templates, campaigns, sales_opps
from .clients import get_client, plain
from .errors import BusinessError
from .models import (AppFlag, Campaign, CampaignProduct, Client, ContentItem, Product, ProductSheet, SalesOpportunity,
                     User, WebItem)
from .web_publish import today_vn

KINDS = ("BIEN_TOT", "TON_CHAM", "BAN_KEM")  # Bán lại khách cũ làm bên app quản lý, không thành chiến dịch
DEFAULT_PER_WEEK = 2
MAX_PER_WEEK = 3
BUDGET_NOTE = ("Ngân sách gợi ý: 0đ quảng cáo (AI viết bài, vẽ ảnh trong gói). "
               "Muốn chạy quảng cáo Facebook thì ghi số tiền vào dòng này trước khi bấm Chạy.")
INK_RE = re.compile(r"\b(muc|toner|drum|trong|ink|ruy bang|cartridge)\b")
OPEN_POST = ("IDEA", "DRAFT", "TEAM_OK", "CHANGES")
RECENT_POST_DAYS = 30  # sản phẩm đã đăng bài Facebook trong chừng này ngày thì nháp không viết bài mới
RUN_AFTER_HOURS = 24  # Zalo báo xong, chừng này giờ không hoãn thì máy tự bấm Chạy (anh chọn 22/11/2026)


# ---------- Soát trùng (anh chốt 22/11/2026) ----------
# 1) Một mã chỉ nằm trong một chiến dịch chưa kết thúc (nháp hoặc đang chạy), kể cả đề xuất Bán kèm.
# 2) Sản phẩm đã đăng bài Facebook trong RECENT_POST_DAYS ngày thì nháp dùng lại bài đó, không viết bài mới.
# 3) Nút Chạy kiểm lại lần cuối; còn trùng thì cảnh báo, anh bấm "Chạy dù trùng" mới chạy.

def other_campaigns(session: Session, client_id: int, product_ids: list[int],
                    exclude_id: int | None = None) -> list[tuple[Campaign, Product]]:
    """Chiến dịch khác (nháp / đang chạy, chưa hết hạn) đang có một trong các mã này."""
    if not product_ids:
        return []
    q = (select(Campaign, Product)
         .join(CampaignProduct, (CampaignProduct.campaign_id == Campaign.id)
               & (CampaignProduct.client_id == Campaign.client_id))
         .join(Product, Product.id == CampaignProduct.product_id)
         .where(Campaign.client_id == client_id, Campaign.status.in_(("NHAP", "DANG_CHAY")),
                Campaign.end_date >= today_vn(), CampaignProduct.product_id.in_(product_ids))
         .order_by(Campaign.id))
    if exclude_id is not None:
        q = q.where(Campaign.id != exclude_id)
    return [(c, p) for c, p in session.execute(q)]


def _posted_on(it: ContentItem) -> date:
    return it.planned_date or (it.updated_at or datetime.now(timezone.utc)).date()


def recent_post(session: Session, client_id: int, wp_id: int | None,
                exclude_id: int | None = None) -> ContentItem | None:
    """Bài Facebook giới thiệu sản phẩm này đã đăng trong RECENT_POST_DAYS ngày qua (mới nhất)."""
    if not wp_id:
        return None
    since = today_vn() - timedelta(days=RECENT_POST_DAYS)
    rows = [it for it in session.scalars(select(ContentItem).where(
        ContentItem.client_id == client_id, ContentItem.product_ref == f"product:{wp_id}",
        ContentItem.channel == "FACEBOOK", ContentItem.status == "PUBLISHED"))
        if it.id != exclude_id and _posted_on(it) >= since]
    return max(rows, key=lambda it: (_posted_on(it), it.id), default=None)


def duplicates(session: Session, c: Campaign) -> list[str]:
    """Những chỗ trùng của nháp tự tạo, kiểm lúc mở trang và lúc bấm Chạy."""
    a = c.auto or {}
    ids = [p.id for p in campaigns.products_of(session, c)]
    out = [f"{p.ext_code} đang nằm trong chiến dịch {o.code} \"{o.name}\" "
           f"({'đang chạy' if o.status == 'DANG_CHAY' else 'nháp'})."
           for o, p in other_campaigns(session, c.client_id, ids, exclude_id=c.id)]
    it = recent_post(session, c.client_id, a.get("wp_id"), exclude_id=a.get("content_id"))
    if it is not None:
        out.append(f"Sản phẩm đã có bài Facebook đăng ngày {_posted_on(it):%d/%m/%Y} (\"{it.title[:80]}\").")
    return out


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _flag_name(client_id: int) -> str:
    return f"auto_cd:{client_id}"


def settings(session: Session, client_id: int) -> dict:
    f = session.get(AppFlag, _flag_name(client_id))
    v = dict(f.value) if f is not None else {}
    n = v.get("per_week", DEFAULT_PER_WEEK)
    return {"on": bool(v.get("on", True)), "per_week": max(0, min(MAX_PER_WEEK, int(n))),
            "tu_chay": bool(v.get("tu_chay", True))}


def save_settings(session: Session, user: User, client_id: int, on: bool, per_week: str | int) -> dict:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới đổi được.", status=403)
    get_client(session, user, client_id)
    try:
        n = int(per_week)
    except (TypeError, ValueError):
        raise _bad("Số nháp mỗi tuần là số từ 0 đến 3.")
    if not 0 <= n <= MAX_PER_WEEK:
        raise _bad("Số nháp mỗi tuần là số từ 0 đến 3.")
    f = session.get(AppFlag, _flag_name(client_id))
    if f is None:
        f = AppFlag(name=_flag_name(client_id), value={})
        session.add(f)
    f.value = {**(f.value or {}), "on": bool(on), "per_week": n}
    audit.log(session, user.id, "auto_campaigns.settings", client_id, on=bool(on), per_week=n)
    session.commit()
    return settings(session, client_id)


def save_auto_run(session: Session, user: User, client_id: int, on: bool) -> dict:
    """Ô "Tự chạy": nháp chiến dịch Zalo báo xong RUN_AFTER_HOURS giờ thì máy tự bấm Chạy."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới đổi được.", status=403)
    get_client(session, user, client_id)
    f = session.get(AppFlag, _flag_name(client_id))
    if f is None:
        f = AppFlag(name=_flag_name(client_id), value={})
        session.add(f)
    f.value = {**(f.value or {}), "tu_chay": bool(on)}
    audit.log(session, user.id, "auto_campaigns.auto_run_setting", client_id, on=bool(on))
    session.commit()
    return settings(session, client_id)


def is_ink(name: str) -> bool:
    return bool(INK_RE.search(plain(name or "").lower()))


def target(o: SalesOpportunity) -> tuple[int, str]:
    """(chỉ tiêu đơn 4 tuần, câu giải thích) tính từ số của đề xuất."""
    n = o.numbers or {}
    days = max(int(n.get("ngay") or 90), 1)
    if o.kind == "BIEN_TOT":
        base = float(n.get("ban") or 0) * 28 / days
        goal = max(2, round(base * 1.3))
        return goal, (f"Mục tiêu: {goal} đơn trong 4 tuần, tăng khoảng 30% so với nhịp bán {days} ngày qua "
                      f"(khoảng {base:.0f} mỗi 4 tuần).".replace(".0 ", " "))
    if o.kind == "TON_CHAM":
        stock = float(n.get("ton") or 0)
        goal = max(2, round(stock * 0.2))
        return goal, f"Mục tiêu: bán được {goal} trong số {stock:.0f} đang tồn (khoảng 20%) trong 4 tuần."
    if o.kind == "BAN_KEM":
        both = float(n.get("cung_don") or 0) * 28 / days
        goal = max(2, round(both * 1.5))
        return goal, f"Mục tiêu: {goal} đơn có cả hai mã trong 4 tuần (gấp rưỡi nhịp {days} ngày qua)."
    return 2, ""


@dataclass
class Run:
    client: Client
    made: list[Campaign] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def made_this_week(session: Session, client_id: int, now: datetime | None = None) -> int:
    since = (now or datetime.now(timezone.utc)) - timedelta(days=6)
    return session.scalar(select(func.count(Campaign.id)).where(
        Campaign.client_id == client_id, Campaign.auto.has_key("opp_id"), ~Campaign.auto.has_key("by_hand"),
        Campaign.created_at >= since)) or 0


def _products(session: Session, client_id: int, codes: list[str]) -> list[Product]:
    rows = {p.ext_code.upper(): p for p in session.scalars(select(Product).where(
        Product.client_id == client_id, func.upper(Product.ext_code).in_([c.upper() for c in codes])))}
    return [rows[c.upper()] for c in codes if c.upper() in rows]


def _post(session: Session, owner: User, client: Client, w: WebItem, day: date, http=None) -> tuple[int | None, str]:
    from . import product_post
    try:
        return product_post.start(session, owner, client.id, w.wp_id, "FACEBOOK", day.isoformat(), http=http).id, ""
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        old = session.scalar(select(ContentItem.id).where(
            ContentItem.client_id == client.id, ContentItem.product_ref == f"product:{w.wp_id}",
            ContentItem.channel == "FACEBOOK", ContentItem.status.in_(product_post.OPEN)).order_by(ContentItem.id.desc()))
        if old:
            return old, "Dùng bài Facebook giới thiệu sản phẩm đang có (chưa đăng)."
        return None, f"Chưa tạo được bài Facebook: {e.message}"


def _sheet(session: Session, owner: User, client: Client, w: WebItem, http=None) -> tuple[int | None, str]:
    from . import product_sets
    from .team import product_dict
    try:
        sheet = product_sets.create_set(session, owner, client.id, product_dict(w), http)
        confirm_web_specs(session, owner, sheet.id)
        return sheet.id, ""
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        old = session.scalar(select(ProductSheet.id).where(ProductSheet.client_id == client.id,
                                                           ProductSheet.product_ref == str(w.wp_id)))
        return old, ("" if old else f"Chưa làm được bộ ảnh: {e.message}")


def confirm_web_specs(session: Session, owner: User, sheet_id: int) -> int:
    """Thông số lấy nguyên từ trang sản phẩm trên web thì khớp web sẵn: tự tick xác nhận để ghép ảnh 03 và giao
    Codex soạn chữ ảnh 04 (anh chốt 17/11/2026: nháp chiến dịch tự duyệt ảnh). Dòng người gõ tay không đụng."""
    from . import product_sets
    sheet = session.get(ProductSheet, sheet_id)
    rows = [dict(r) for r in sheet.rows or []]
    n = 0
    for r in rows:
        if r.get("source") == "Web" and r.get("value") and not r.get("ok"):
            r["ok"], n = True, n + 1
    if not n:
        return 0
    sheet.rows = rows
    from . import spec_confirm
    spec_confirm.queue(session, sheet)  # đã tick đủ: thôi việc AI đối chiếu đang chờ
    product_sets._log(sheet, "Máy (nháp chiến dịch)", f"Tự xác nhận {n} thông số lấy từ trang sản phẩm trên web")
    try:
        product_sets._refresh(session, owner, sheet)
        product_sets._auto_choose(session, owner, sheet)
    except BusinessError as e:
        product_sets._log(sheet, "Máy (nháp chiến dịch)", f"Chưa làm tiếp được ảnh 03/04: {e.message}")
    session.commit()
    return n


def link_web(session: Session, p: Product) -> WebItem | None:
    """Mã kho chưa ghép trang web: web ghi đúng mã này (sku) ở đúng một trang sản phẩm thì tự ghép."""
    if p.web_item_id:
        return session.get(WebItem, p.web_item_id)
    rows = list(session.scalars(select(WebItem).where(
        WebItem.client_id == p.client_id, WebItem.kind == "product",
        func.upper(func.trim(WebItem.sku)) == (p.ext_code or "").strip().upper())).all()) if p.ext_code else []
    if not rows:
        rows = by_model(session, p)
    if len(rows) != 1:
        return None
    p.web_item_id = rows[0].id
    session.flush()
    return rows[0]


def by_model(session: Session, p: Product) -> list[WebItem]:
    """Web chưa ghi mã kho (ô SKU trống): trang sản phẩm có SKU trống mà tên chứa đúng model của mã kho (mã có cả chữ
    lẫn số, dài từ 4 ký tự, vd. DR-B027 → b027). Chỉ dùng khi ra đúng một trang (09/12/2026)."""
    from .product_post import model_codes
    codes = {c for c in model_codes(p.name or "") if len(c) >= 4 and not c.isdigit() and any(ch.isdigit() for ch in c)}
    if not codes:
        return []
    best = max(codes, key=len)
    return [w for w in session.scalars(select(WebItem).where(WebItem.client_id == p.client_id,
                                                             WebItem.kind == "product",
                                                             func.coalesce(func.trim(WebItem.sku), "") == ""))
            if best in model_codes(w.title or "")]


NO_FULL_DRAFT = "NO_FULL_DRAFT"  # không làm được nháp đủ bộ (loại đề xuất / mã chưa ghép web): nút tay tạo nháp trống


def make_draft(session: Session, owner: User, client: Client, opp_id: int, http=None,
               by_hand: bool = False) -> Campaign:
    o = session.get(SalesOpportunity, opp_id)
    if o is None or o.client_id != client.id or o.status != "MOI":
        raise _bad("Đề xuất không còn để tạo nháp.")
    if o.kind not in KINDS:
        raise BusinessError(NO_FULL_DRAFT, "Loại đề xuất này không làm nháp đủ bộ được.", status=400)
    items = _products(session, client.id, list(o.codes or []))
    if not items:
        raise BusinessError(NO_FULL_DRAFT, "Không tìm thấy sản phẩm của đề xuất.", status=400)
    main = items[0]
    extra = items[1] if o.kind == "BAN_KEM" and len(items) > 1 else None
    link_web(session, main)
    w = session.get(WebItem, main.web_item_id) if main.web_item_id else None
    if w is None or w.client_id != client.id:
        raise BusinessError(NO_FULL_DRAFT, f"{main.ext_code} chưa ghép trang sản phẩm trên web.", status=400)
    busy = other_campaigns(session, client.id, [p.id for p in items[:2]])
    if busy:
        o2, p2 = busy[0]
        raise _bad(f"{p2.ext_code} đang nằm trong chiến dịch {o2.code}, không tạo nháp trùng mã.")
    mau = "DAY_MA_HOP_MUC" if is_ink(main.name) else "DAY_MA_SAN_PHAM"
    goal, goal_text = target(o)
    start = campaign_templates.next_monday(today_vn())
    ids = [str(p.id) for p in items[:2]]
    reason, kind, found = o.reason, o.kind, o.found_at
    c = campaign_templates.create_from(session, owner, client.id, {
        "mau": mau, "start_date": start.isoformat(), "kpi_don": str(goal), "kpi_khach_hoi": str(goal * 2)},
        lambda k: ids if k == "product_ids" else [])
    cid = c.id
    c.goal = sales_opps.GOALS[kind]
    c.note = (f"Nháp tự tạo từ Cơ hội bán ({found:%d/%m/%Y}). {reason}")[:2000]
    p = campaigns.latest_plan(session, c)
    plan = dict(p.plan)
    plan["kpi_note"] = (goal_text + " " + plan.get("kpi_note", "")).strip()[:1000]
    plan["cost_note"] = BUDGET_NOTE
    if extra is not None:
        plan["message"] = (plan.get("message", "") + f" Gợi ý mua kèm: {extra.name}.")[:2000]
    p.plan = plan
    session.commit()
    wid = w.id
    notes = []
    w = session.get(WebItem, wid)
    old = recent_post(session, client.id, w.wp_id)
    if old is not None:
        content_id, note = old.id, (f"Sản phẩm đã có bài Facebook đăng ngày {_posted_on(old):%d/%m/%Y}: "
                                    "không viết bài mới, chiến dịch dùng lại bài đó.")
    else:
        content_id, note = _post(session, owner, client, w, start, http)
    if note:
        notes.append(note)
    sheet_id, note = (None, "Trang sản phẩm chưa có ảnh nên chưa làm bộ ảnh.")
    w = session.get(WebItem, wid)
    from .printer_only import is_printer
    if w.featured_image and not is_printer(w):  # anh 29/12/2026: bộ ảnh chỉ làm cho máy in
        note = "Bộ ảnh chỉ làm cho máy in: sản phẩm này không làm bộ ảnh."
    elif w.featured_image:
        sheet_id, note = _sheet(session, owner, client, w, http)
    if note:
        notes.append(note)
    c = session.get(Campaign, cid)
    c.auto = {"opp_id": opp_id, "kind": kind, "content_id": content_id, "sheet_id": sheet_id, "wp_id": w.wp_id,
              "made_at": datetime.now(timezone.utc).isoformat(), "notes": notes, **({"by_hand": True} if by_hand else {})}
    o = session.get(SalesOpportunity, opp_id)
    o.status, o.campaign_id = "DA_TAO_CD", cid
    o.snooze_until = today_vn() + timedelta(days=sales_opps.DONE_DAYS)
    o.decided_by = owner.full_name if by_hand else "Máy (tự tạo nháp)"
    o.decided_at = datetime.now(timezone.utc)
    audit.log(session, owner.id if by_hand else None, "auto_campaigns.draft", client.id, campaign_id=cid, opp_id=opp_id)
    session.commit()
    return c


def run_client(session: Session, owner: User, client: Client, http=None) -> Run:
    run = Run(client=client)
    s = settings(session, client.id)
    if not s["on"]:
        return run
    room = s["per_week"] - made_this_week(session, client.id)
    if room <= 0:
        return run
    opps = list(session.scalars(select(SalesOpportunity).where(
        SalesOpportunity.client_id == client.id, SalesOpportunity.status == "MOI",
        SalesOpportunity.kind.in_(KINDS))))
    opps.sort(key=lambda o: (-o.score, sales_opps.ORDER.index(o.kind)))
    cid = client.id
    for oid in [o.id for o in opps]:
        if room <= 0:
            break
        try:
            c = make_draft(session, owner, session.get(Client, cid), oid, http)
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            o = session.get(SalesOpportunity, oid)
            run.notes.append(f"{o.title[:60]}: {e.message}")
            continue
        run.made.append(c)
        room -= 1
    return run


def run_all(session: Session, owner: User, http=None) -> list[Run]:
    """n8n sáng Thứ 2 (sau lượt quét Cơ hội bán): tự tạo nháp cho mọi khách đang phục vụ."""
    out = []
    for cid in list(session.scalars(select(Client.id).where(Client.status == "ACTIVE").order_by(Client.code))):
        try:
            out.append(run_client(session, owner, session.get(Client, cid), http))
        except Exception:  # noqa: BLE001  một khách lỗi không làm hỏng lượt của khách khác
            session.rollback()
    return out


# ---------- Trên trang chiến dịch ----------

def is_auto(c: Campaign) -> bool:
    """Nháp đủ bộ (bài FB + bộ ảnh + landing) có nút Chạy: tự tạo từ Cơ hội bán, hoặc anh yêu cầu tạo tay cho một
    sản phẩm ("tay": True, 26/11/2026). Nháp tay không có opp_id nên không vào lượt tự chạy 24h, anh bấm Chạy."""
    a = c.auto or {}
    return bool(a.get("opp_id") or a.get("tay"))


def blank_opp(session: Session, c: Campaign) -> SalesOpportunity | None:
    """Nháp TRỐNG tạo từ Cơ hội bán trước 22/11/2026 (chỉ tên + sản phẩm, chưa kế hoạch): trả đề xuất gốc."""
    if c.status != "NHAP" or is_auto(c) or campaigns.latest_plan(session, c) is not None:
        return None
    return session.scalar(select(SalesOpportunity).where(
        SalesOpportunity.client_id == c.client_id, SalesOpportunity.campaign_id == c.id))


def fill_blank(session: Session, user: User, campaign_id: int, http=None) -> Campaign:
    """Nháp trống: làm lại thành nháp đủ bộ (kế hoạch, landing, bài FB, bộ ảnh) từ đề xuất gốc.
    Kiểm trước (loại đề xuất, mã ghép web, trùng mã) rồi mới bỏ vỏ cũ, để lỗi thì nháp cũ còn nguyên."""
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    o = blank_opp(session, c)
    if o is None:
        raise _bad("Nháp này không phải nháp trống từ Cơ hội bán.")
    if o.kind not in KINDS:
        raise _bad("Loại đề xuất này không làm nháp đủ bộ được.")
    items = _products(session, c.client_id, list(o.codes or []))
    if not items:
        raise _bad("Không tìm thấy sản phẩm của đề xuất.")
    if link_web(session, items[0]) is None:
        raise _bad(f"{items[0].ext_code} chưa có trang sản phẩm trên web (hoặc web chưa ghi mã này). "
                   "Đăng trang sản phẩm lên web trước, hoặc bỏ nháp này.")
    busy = other_campaigns(session, c.client_id, [p.id for p in items[:2]], exclude_id=c.id)
    if busy:
        o2, p2 = busy[0]
        raise _bad(f"{p2.ext_code} đang nằm trong chiến dịch {o2.code}. Bỏ một trong hai nháp trước.")
    client = session.get(Client, c.client_id)
    oid = o.id
    session.delete(c)
    o.status, o.campaign_id = "MOI", None
    session.flush()
    return make_draft(session, user, client, oid, http=http, by_hand=True)


def drop_blank(session: Session, user: User, campaign_id: int) -> int:
    """Bỏ nháp trống: xóa vỏ, đề xuất gốc ẩn 4 tuần (như nút Bỏ của nháp đủ bộ)."""
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    o = blank_opp(session, c)
    if o is None:
        raise _bad("Chỉ bỏ được nháp trống chưa chạy.")
    client_id = c.client_id
    o.status, o.campaign_id = "BO_QUA", None
    o.snooze_until = today_vn() + timedelta(days=sales_opps.SKIP_DAYS)
    o.decided_by, o.decided_at = user.full_name, datetime.now(timezone.utc)
    session.delete(c)
    audit.log(session, user.id, "auto_campaigns.drop", client_id, campaign_id=campaign_id)
    session.commit()
    return client_id


def parts(session: Session, c: Campaign) -> dict:
    """Tình trạng từng phần của nháp để hiện trên trang chiến dịch."""
    a = c.auto or {}
    item = session.get(ContentItem, a["content_id"]) if a.get("content_id") else None
    sheet = session.get(ProductSheet, a["sheet_id"]) if a.get("sheet_id") else None
    if item is None:
        post = "Chưa có bài"
    elif item.status in ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"):
        post = "Đã duyệt"
    elif item.ai_status in ("QUEUED", "RUNNING") or item.status == "IDEA":
        post = "Máy đang viết"
    else:
        post = "Đã viết xong, chờ Chạy"
    lp = campaign_landing.landing(c).get("status", "")
    dups = duplicates(session, c) if c.status == "NHAP" else []
    return {"item": item, "sheet": sheet, "post": post, "landing": lp, "notes": a.get("notes", []), "dups": dups,
            "tu_chay": auto_run_state(session, c) if c.status == "NHAP" else None}


def run(session: Session, user: User, campaign_id: int, http=None, force: bool = False) -> list[str]:
    """Nút Chạy: duyệt kế hoạch, duyệt + đăng landing công khai trên web, duyệt bài Facebook nếu đã viết xong.
    Còn trùng (mã trong chiến dịch khác, bài FB vừa đăng) thì dừng lại báo, trừ khi anh bấm "Chạy dù trùng"."""
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    if not is_auto(c):
        raise _bad("Nút Chạy chỉ dành cho nháp đủ bộ (tự tạo từ Cơ hội bán hoặc tạo tay).")
    if c.status != "NHAP":
        raise _bad("Chiến dịch này đã chạy rồi.")
    dups = duplicates(session, c)
    if dups and not force:
        raise BusinessError("DUPLICATE", "Chưa chạy vì có chỗ trùng: " + " ".join(dups)
                            + " Mở nháp để xem, bấm \"Chạy dù trùng\" nếu anh vẫn muốn chạy.", status=400)
    cid, content_id = c.id, (c.auto or {}).get("content_id")
    campaigns.approve_plan(session, user, cid)
    done = ["Đã duyệt kế hoạch, chiến dịch chuyển Đang chạy."]
    if dups:
        done.append("Anh đã chọn chạy dù trùng.")
    try:
        if campaign_landing.landing(session.get(Campaign, cid)).get("status") == "NHAP":
            campaign_landing.approve(session, user, cid)
        lp = campaign_landing.landing(campaign_landing.push(session, user, cid, http, publish=True))
        done.append("Landing đã đăng công khai trên web" + (f": {lp['link']}" if lp.get("link") else "")
                    + ", đã tạo link theo dõi Facebook, Zalo, Google Maps." if lp.get("status") == "DA_DANG"
                    else "Landing đã lên web nhưng web chưa báo đăng công khai, anh kiểm lại trong wp-admin.")
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        done.append(f"Landing chưa lên web: {e.message}")
    notes, pending = finish_parts(session, user, cid, http)
    done += notes
    if pending:
        done.append("Phần máy chưa làm xong, app tự duyệt và đăng khi xong (kiểm mỗi giờ).")
    c = session.get(Campaign, cid)
    c.auto = {**(c.auto or {}), "ran_by": user.full_name, "ran_at": datetime.now(timezone.utc).isoformat(),
              "pending": pending, **({"ran_despite": dups} if dups else {})}
    audit.log(session, user.id, "auto_campaigns.run", c.client_id, campaign_id=cid)
    session.commit()
    return done


def _post_part(session: Session, owner: User, a: dict, http=None) -> tuple[str, bool]:
    """(ghi chú, còn chờ máy). Bài đã viết xong thì duyệt + đăng như anh bấm Duyệt (vẫn qua kiểm thông số;
    bài có giá / bảo hành bị chặn thì để anh duyệt tay)."""
    from . import content
    if a.get("post_done"):
        return "", False
    item = session.get(ContentItem, a["content_id"]) if a.get("content_id") else None
    if item is None:
        return "Không có bài Facebook đi kèm.", False
    if item.status in ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"):
        return "Bài Facebook đã duyệt.", False
    qc = (item.qc or {}).get("status", "")
    if item.status not in ("DRAFT", "TEAM_OK") or item.ai_status is not None or qc in ("CHO", "DANG", "VIET_LAI"):
        return "", True
    if ai_check_specs(session, item):
        session.commit()  # giữ dấu AI dù bước duyệt sau đó bị chặn lý do khác (không lặp lại mỗi giờ)
    try:
        content.approve_and_publish(session, owner, item.id, http=http)
        return "Bài Facebook đã tự duyệt, Page đã nối thì app hẹn đăng.", False
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        from .autopublish_policy import never_reason
        why = never_reason(session, f"content:{item.id}")  # lý do thật (giá, bảo hành, thông số lệch web)
        return f"Bài Facebook chờ anh duyệt tay: {('bài ' + why + '.') if why else e.message}", False


def ai_check_specs(session: Session, item: ContentItem) -> bool:
    """Anh chốt 07/12/2026: bỏ tick tay "Đã kiểm thông số". Bài sản phẩm của chiến dịch qua được never_reason
    (không giá, không bảo hành, mọi thông số khớp trang sản phẩm trên web) thì AI đánh dấu thay, có ghi lịch sử.
    Bài có giá / bảo hành / thông số lệch web vẫn để anh duyệt tay. Không commit."""
    from .autopublish_policy import never_reason
    from .team import ACTOR, _event
    if not item.product_ref or item.specs_checked or never_reason(session, f"content:{item.id}"):
        return False
    item.specs_checked = True
    _event(item, ACTOR, "Đã kiểm thông số (AI đối chiếu trang sản phẩm trên web)",
           "Bài chiến dịch: mọi con số và đơn vị trong bài, ảnh khớp thông số trên web.")
    session.flush()
    return True


def _stuck_on_specs(session: Session, c: Campaign) -> bool:
    """Chiến dịch đã chạy mà bài Facebook trước đây bị kẹt vì chưa tick "Đã kiểm thông số" (trước 08/12/2026),
    nay AI tick được thì chạy lại phần bài. Bài có giá / bảo hành không lặp lại mỗi giờ (never_reason vẫn chặn)."""
    from .autopublish_policy import never_reason
    a = c.auto or {}
    item = session.get(ContentItem, a["content_id"]) if a.get("content_id") else None
    return bool(a.get("post_done") and item is not None and item.status in ("DRAFT", "TEAM_OK")
                and item.ai_status is None and item.product_ref and not item.specs_checked
                and not never_reason(session, f"content:{item.id}"))


def _images_part(session: Session, owner: User, a: dict, http=None) -> tuple[str, bool]:
    """Tự duyệt các ảnh của bộ đã ghép xong, rồi đưa bộ ảnh lên trang sản phẩm khi không còn ảnh nào máy đang làm."""
    from . import product_sets, studio
    from .studio_auto import busy
    if a.get("images_done") or not a.get("sheet_id"):
        return "", False
    sheet = session.get(ProductSheet, a["sheet_id"])
    if sheet is None:
        return "", False
    pending, approved = False, 0
    for p in product_sets.set_projects(session, sheet).values():
        if p.status == "DONE":
            continue
        try:
            if p.status == "DRAFT":
                if not studio.ready_to_send(p) or busy(p) or p.ai_status in ("QUEUED", "RUNNING"):
                    pending = True
                    continue
                studio.team_approve(session, owner, p.id)
            if p.status in ("TEAM_OK", "CLIENT_REVIEW"):
                studio.approve_on_behalf(session, owner, p.id, "Tự duyệt khi bấm Chạy chiến dịch")
                approved += 1
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
    if pending:
        return "", True
    sheet = session.get(ProductSheet, a["sheet_id"])
    if product_sets.web_state(sheet).get("new"):
        return "", False
    try:
        product_sets.publish(session, owner, sheet.id, http=http)
        return f"Bộ ảnh đã tự duyệt ({approved} ảnh mới) và lên trang sản phẩm.", False
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        return f"Bộ ảnh chưa lên web: {e.message}", False


def finish_parts(session: Session, owner: User, campaign_id: int, http=None) -> tuple[list[str], bool]:
    """Duyệt + đăng phần bài và bộ ảnh của nháp đã bấm Chạy. Phần nào máy còn làm thì để lượt sau."""
    a = dict(session.get(Campaign, campaign_id).auto or {})
    notes = []
    note, post_wait = _post_part(session, owner, a, http)
    if note:
        notes.append(note)
    note, img_wait = _images_part(session, owner, a, http)
    if note:
        notes.append(note)
    c = session.get(Campaign, campaign_id)
    c.auto = {**(c.auto or {}), "post_done": a.get("post_done") or not post_wait,
              "images_done": a.get("images_done") or not img_wait, "pending": post_wait or img_wait,
              "notes": ((c.auto or {}).get("notes", []) + notes)[-10:]}
    session.commit()
    return notes, post_wait or img_wait


FOLLOW_DAYS = 7  # quá chừng này ngày sau khi Chạy mà máy vẫn chưa xong thì thôi, để anh làm tay


def follow_up(session: Session, owner: User, http=None) -> int:
    """n8n mỗi giờ: nháp đã bấm Chạy mà phần bài / bộ ảnh lúc đó máy chưa xong thì giờ duyệt và đăng nốt."""
    since = datetime.now(timezone.utc) - timedelta(days=FOLLOW_DAYS)
    done = 0
    for c in list(session.scalars(select(Campaign).where(Campaign.status == "DANG_CHAY",
                                                        Campaign.auto["pending"].astext == "true"))):
        cid = c.id
        try:
            # bài Facebook vừa được tự sửa (app/stuck_fix.py) thì tính lại 7 ngày từ lúc gửi sửa
            last = max(filter(None, [_parse(c.auto.get("ran_at")), _parse(c.auto.get("tu_go_at"))]))
            if last < since:
                c.auto = {**c.auto, "pending": False}
                session.commit()
                continue
            finish_parts(session, owner, cid, http)
            done += 1
        except Exception:  # noqa: BLE001  một chiến dịch lỗi không chặn các chiến dịch khác
            session.rollback()
    for c in list(session.scalars(select(Campaign).where(Campaign.status == "DANG_CHAY",
                                                        Campaign.auto["post_done"].astext == "true"))):
        cid = c.id
        try:
            ran = _parse((c.auto or {}).get("ran_at"))
            if ran is None or ran < since or not _stuck_on_specs(session, c):
                continue
            c.auto = {**c.auto, "post_done": False}
            finish_parts(session, owner, cid, http)
            done += 1
        except Exception:  # noqa: BLE001
            session.rollback()
    return done


def drop(session: Session, user: User, campaign_id: int) -> int:
    """Nút Bỏ: xóa nháp, ẩn đề xuất 4 tuần. Bài và bộ ảnh giữ lại (bỏ ngày đăng của bài) để dùng sau."""
    campaigns._owner(user)
    c = campaigns.get_campaign(session, user, campaign_id)
    if not is_auto(c) or c.status != "NHAP":
        raise _bad("Chỉ bỏ được nháp tự tạo chưa chạy.")
    client_id, a = c.client_id, dict(c.auto or {})
    item = session.get(ContentItem, a["content_id"]) if a.get("content_id") else None
    if item is not None and item.status in OPEN_POST:
        item.planned_date = None
    o = session.get(SalesOpportunity, a.get("opp_id")) if a.get("opp_id") else None
    if o is not None and o.client_id == client_id:
        o.status, o.campaign_id = "BO_QUA", None
        o.snooze_until = today_vn() + timedelta(days=sales_opps.SKIP_DAYS)
        o.decided_by, o.decided_at = user.full_name, datetime.now(timezone.utc)
    session.delete(c)
    audit.log(session, user.id, "auto_campaigns.drop", client_id, campaign_id=campaign_id)
    session.commit()
    return client_id


# ---------- Tự chạy (anh chốt 22/11/2026) ----------

def _parse(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def auto_blockers(session: Session, c: Campaign) -> list[str]:
    """Lý do máy KHÔNG được tự bấm Chạy nháp này (trống = được). Không bao giờ tự "Chạy dù trùng"."""
    from . import autopublish_switch
    out = list(duplicates(session, c))
    stop = autopublish_switch.stopped(session)
    if stop:
        out.append(f"Tự đăng đang Dừng ({stop}).")
    out += campaigns.plan_problems(session, c, campaigns.latest_plan(session, c))
    if campaign_landing.landing(c).get("status") in ("", "NHAP", None):
        out += [f"Landing: {p}" for p in campaign_landing.problems(session, c)]
    return out


def auto_run_state(session: Session, c: Campaign) -> dict:
    """Để hiện trên trang chiến dịch: tắt / hoãn / bị chặn / chờ Zalo báo / sẽ tự chạy lúc ..."""
    a = c.auto or {}
    if not a.get("opp_id"):
        return {"state": "TAY"}  # nháp tạo tay: không vào lượt tự chạy, anh bấm Chạy
    if not settings(session, c.client_id)["tu_chay"]:
        return {"state": "TAT"}
    if a.get("hold"):
        return {"state": "HOAN", "by": a.get("hold_by", "")}
    if a.get("blocked"):
        return {"state": "CHAN", "why": a["blocked"]}
    run_at = _parse(a.get("run_at"))
    if run_at is None:
        return {"state": "CHO_BAO"}
    return {"state": "HEN", "run_at": run_at}


def hold_link(base: str, campaign_id: int) -> str:
    from .autopublish_switch import sign
    return f"{base}/hoan-chien-dich/{campaign_id}?k={sign('hoan-cd', campaign_id)}"


def check_hold_link(campaign_id: int, k: str) -> bool:
    from .autopublish_switch import check
    return check("hoan-cd", campaign_id, k)


def set_hold(session: Session, user: User | None, campaign_id: int, hold: bool, via: str = "app") -> Campaign:
    """Hoãn = máy không tự Chạy nháp này (anh vẫn bấm Chạy tay được). Bỏ hoãn = Zalo báo lại rồi chờ đủ giờ mới chạy."""
    if user is not None:
        campaigns._owner(user)
        c = campaigns.get_campaign(session, user, campaign_id)
    else:
        c = session.get(Campaign, campaign_id)
    if c is None or not is_auto(c) or c.status != "NHAP":
        raise _bad("Chỉ hoãn được nháp tự tạo chưa chạy.")
    a = {k: v for k, v in (c.auto or {}).items() if k not in ("hold", "hold_by", "notified_at", "run_at", "blocked")}
    if hold:
        a.update(hold=True, hold_by=user.full_name if user else "Anh (link Zalo)")
    c.auto = a
    audit.log(session, user.id if user else None, "auto_campaigns.hold" if hold else "auto_campaigns.unhold",
              c.client_id, campaign_id=c.id, via=via)
    session.commit()
    return c


def _vn(ts: datetime) -> str:
    return (ts + timedelta(hours=7)).strftime("%H:%M %d/%m")


def run_due(session: Session, owner: User, base: str, now: datetime | None = None, http=None) -> dict:
    """Lượt mỗi giờ: báo Zalo nháp mới (kèm link Hoãn), tới giờ thì tự bấm Chạy. Trả số đã báo / đã chạy."""
    from . import zalo
    now = now or datetime.now(timezone.utc)
    out = {"bao": 0, "chay": 0}
    chat = zalo.owner_chat(session)
    for cid in list(session.scalars(select(Campaign.id).where(Campaign.status == "NHAP", Campaign.auto.has_key("opp_id"))
                                    .order_by(Campaign.id))):
        try:
            c = session.get(Campaign, cid)
            if not settings(session, c.client_id)["on"] or not settings(session, c.client_id)["tu_chay"]:
                continue
            a = dict(c.auto or {})
            if a.get("hold"):
                continue
            label = f"{c.code} · {c.name}"
            blocks = auto_blockers(session, c)
            if blocks:
                if a.get("blocked") != blocks:
                    text = (f"Nháp chiến dịch {label}: máy CHƯA tự chạy vì: " + " ".join(blocks)
                            + f" Anh mở xem: {base}/chien-dich/{cid}#nhap-tu-dong")
                    if chat:
                        zalo.send(session, chat, text, http)
                    c.auto = {**a, "blocked": blocks}
                    session.commit()
                continue
            if a.get("blocked"):  # hết chặn: báo lại và chờ đủ giờ từ đầu, không chạy ngay
                a = {k: v for k, v in a.items() if k not in ("blocked", "notified_at", "run_at")}
                c.auto = a
                session.commit()
            run_at = _parse(a.get("run_at"))
            if run_at is None:
                at = now + timedelta(hours=RUN_AFTER_HOURS)
                text = (f"Nháp chiến dịch {label}: máy sẽ TỰ CHẠY lúc {_vn(at)} (duyệt kế hoạch, đăng landing công "
                        f"khai, xếp bài Facebook và bộ ảnh). Xem: {base}/chien-dich/{cid}#nhap-tu-dong\n"
                        f"Không muốn chạy thì bấm Hoãn: {hold_link(base, cid)}")
                if chat and zalo.send(session, chat, text, http):  # chưa báo được anh thì không bao giờ tự chạy
                    c.auto = {**a, "notified_at": now.isoformat(), "run_at": at.isoformat()}
                    session.commit()
                    out["bao"] += 1
                continue
            if now < run_at:
                continue
            try:
                done = run(session, owner, cid, http=http)
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                c = session.get(Campaign, cid)
                c.auto = {**(c.auto or {}), "blocked": [e.message]}
                session.commit()
                continue
            c = session.get(Campaign, cid)
            c.auto = {**(c.auto or {}), "auto_ran": True, "ran_by": "Máy (tự chạy sau Zalo báo)"}
            audit.log(session, None, "auto_campaigns.auto_run", c.client_id, campaign_id=cid)
            session.commit()
            out["chay"] += 1
            if chat:
                zalo.send(session, chat, f"Đã tự chạy chiến dịch {label}. " + " ".join(done)
                          + f" {base}/chien-dich/{cid}", http)
        except Exception:  # noqa: BLE001  một nháp lỗi không chặn các nháp khác
            session.rollback()
    return out
