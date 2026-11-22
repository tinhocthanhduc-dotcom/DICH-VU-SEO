"""Cơ hội bán hàng (PRD 5.2, luồng U2): mỗi sáng Thứ 2 tìm tối đa 5 đề xuất bán hàng từ dữ liệu app quản lý.

Tính bằng luật cố định trên số đã đồng bộ (sản phẩm, tồn khả dụng, nhóm biên, dòng đơn đã chốt), không gọi máy AI,
không tốn tiền. Mỗi đề xuất có lý do bằng số. Đề xuất chỉ là đề xuất: người bấm Bỏ qua / Đã làm, hoặc tạo chiến dịch nháp
(vẫn duyệt kế hoạch như mọi chiến dịch).

  TON_CHAM  tồn nhiều mà bán chậm: tồn khả dụng chia nhịp bán 90 ngày, quá TON_CHAM_DAYS ngày mới hết.
  BIEN_TOT  nhóm biên Cao, đang bán, còn hàng, chưa nằm trong chiến dịch nào: đáng đẩy thêm. Chỉ tài khoản Chủ thấy.
  BAN_KEM   cặp mã hay nằm chung một đơn (180 ngày): gợi ý ghi "mua kèm" trên trang / tin sàn, hoặc làm combo.
  BAN_LAI   khách quá nhịp lấy mực: app quản lý tự tính (màn Nhắc mực), ở đây chỉ có số đếm + link mở danh sách.
            Gọi và gửi tin cho khách vẫn làm bên app quản lý, có duyệt.

Nhóm biên do app quản lý tự tính, Growth OS không bao giờ có số giá vốn. Lượt quét hỏi thêm nhóm biên cho mã đang xét
(erp_sync.refresh_bands), vì đồng bộ mỗi giờ chỉ hỏi những mã đang dùng cho marketing.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, erp_sync
from .clients import get_client
from .errors import BusinessError
from .models import (Campaign, CampaignProduct, Client, ErpOrder, Product, SalesOpportunity, SyncState, User)
from .web_publish import today_vn

MAX_SHOWN = 5             # mỗi tuần tối đa chừng này đề xuất mới
WINDOW = 90               # số ngày bán dùng để tính nhịp bán
MIN_HISTORY = 60          # dữ liệu đơn ngắn hơn chừng này ngày thì chưa xét tồn chậm (nhịp bán chưa đáng tin)
TON_CHAM_DAYS = 180       # tồn quá chừng này ngày bán mới hết thì gọi là tồn chậm
TON_CHAM_MIN_STOCK = 3    # tồn ít hơn thì bỏ qua (vài cái lẻ không đáng làm chiến dịch)
BAND_CANDIDATES = 30      # mỗi lượt hỏi nhóm biên tối đa chừng này mã ứng viên
SKIP_DAYS = 28            # Bỏ qua: ẩn 4 tuần
DONE_DAYS = 56            # Đã làm / Đã tạo chiến dịch: ẩn 8 tuần
OWNER_ONLY = ("BIEN_TOT",)  # đề xuất dựa trên nhóm biên: chỉ Chủ xem
ORDER = ("BIEN_TOT", "TON_CHAM", "BAN_KEM", "BAN_LAI")  # thứ tự lấy luân phiên khi chọn 5 đề xuất
SOLD = ("XAC_NHAN", "HOAN")  # đơn đã chốt (đơn có hoàn vẫn là đã bán)
PAIR_WINDOW = 180         # bán kèm: xét đơn trong chừng này ngày
PAIR_MIN = 3              # cặp phải cùng đơn ít nhất chừng này lần
PAIR_SHARE = 0.2          # và ít nhất 20% số đơn có mã chính
GOALS = {"TON_CHAM": "GIAI_PHONG_TON", "BIEN_TOT": "LOI_NHUAN", "BAN_KEM": "DOANH_SO"}
CAMPAIGN_DAYS = 27        # chiến dịch nháp từ đề xuất: 4 tuần, bắt đầu Thứ 2 tới


def _bad(msg: str) -> BusinessError:
    return BusinessError("INVALID", msg, status=400)


def _num(n: float | int) -> str:
    return f"{int(round(n)):,}".replace(",", ".")


def _money(n: int | None) -> str:
    if not n:
        return "—"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " triệu"
    return _num(n) + "đ"


@dataclass
class Candidate:
    kind: str
    key: str
    codes: list[str]
    title: str
    reason: str
    numbers: dict
    score: float


@dataclass
class ScanResult:
    found: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class Sales:
    """Số bán theo mã trong cửa sổ `days` ngày (dòng của đơn đã chốt)."""
    days: int
    first: date | None
    qty: dict[str, float]
    revenue: dict[str, int]


def sales(session: Session, client_id: int, today: date, days: int = WINDOW) -> Sales:
    first = session.scalar(select(func.min(ErpOrder.order_date)).where(
        ErpOrder.client_id == client_id, ErpOrder.kind == "DON", ErpOrder.status.in_(SOLD)))
    start = today - timedelta(days=days)
    window = days if first is None or first <= start else max((today - first).days, 0)
    qty: dict[str, float] = defaultdict(float)
    revenue: dict[str, int] = defaultdict(int)
    for lines in session.scalars(select(ErpOrder.lines).where(
            ErpOrder.client_id == client_id, ErpOrder.kind == "DON", ErpOrder.status.in_(SOLD),
            ErpOrder.order_date > start, ErpOrder.order_date <= today)):
        for ln in lines or []:
            code = str(ln.get("ma") or "").strip().upper()
            if not code:
                continue
            try:
                qty[code] += float(ln.get("sl") or 0)
                revenue[code] += int(ln.get("tien") or 0)
            except (TypeError, ValueError):
                continue
    return Sales(days=window, first=first, qty=dict(qty), revenue=dict(revenue))


def _in_campaign(session: Session, client_id: int, today: date) -> set[int]:
    """Sản phẩm đang nằm trong chiến dịch chưa kết thúc (nháp hoặc đang chạy)."""
    return set(session.scalars(select(CampaignProduct.product_id).join(
        Campaign, (Campaign.id == CampaignProduct.campaign_id) & (Campaign.client_id == CampaignProduct.client_id))
        .where(CampaignProduct.client_id == client_id, Campaign.status.in_(("NHAP", "DANG_CHAY")),
               Campaign.end_date >= today)))


def _slow(products: list[Product], s: Sales, busy: set[int]) -> list[Candidate]:
    out = []
    for p in products:
        stock = p.stock_available
        if stock is None or stock < TON_CHAM_MIN_STOCK or p.id in busy:
            continue
        sold = s.qty.get(p.ext_code.upper(), 0)
        per_day = sold / s.days if s.days else 0
        days_left = int(stock / per_day) if per_day else None
        if days_left is not None and days_left < TON_CHAM_DAYS:
            continue
        value = stock * p.sale_price if p.sale_price else 0
        unit = p.unit or "cái"
        if days_left is None:
            why = f"Tồn {_num(stock)} {unit}, {s.days} ngày qua không bán được cái nào."
        else:
            months = days_left / 30
            when = f"khoảng {months:.0f} tháng" if months < 24 else f"khoảng {months / 12:.1f} năm".replace(".", ",")
            why = f"Tồn {_num(stock)} {unit}, {s.days} ngày qua bán {_num(sold)}: {when} nữa mới bán hết."
        if value:
            why += f" Giá trị theo giá bán khoảng {_money(value)}."
        numbers = {"ton": stock, "ban": sold, "ngay": s.days, "ngay_het": days_left, "gia_tri": value,
                   "bien": p.margin_band}
        out.append(Candidate("TON_CHAM", p.ext_code, [p.ext_code], f"{p.ext_code} · {p.name}", why, numbers,
                             float(value or stock)))
    out.sort(key=lambda c: -c.score)
    return out


def _good_margin(products: list[Product], s: Sales, busy: set[int]) -> list[Candidate]:
    out = []
    for p in products:
        if p.margin_band != "CAO" or p.id in busy or (p.stock_available is not None and p.stock_available <= 0):
            continue
        code = p.ext_code.upper()
        sold, rev = s.qty.get(code, 0), s.revenue.get(code, 0)
        if sold <= 0:
            continue
        unit = p.unit or "cái"
        why = f"Nhóm biên Cao. {s.days} ngày qua bán {_num(sold)} {unit}, doanh thu {_money(rev)}"
        why += f", còn tồn {_num(p.stock_available)}." if p.stock_available is not None else "."
        why += " Chưa nằm trong chiến dịch nào."
        if p.web_item_id is None:
            why += " Chưa ghép trang sản phẩm trên web."
        numbers = {"ban": sold, "doanh_thu": rev, "ngay": s.days, "ton": p.stock_available,
                   "co_trang_web": p.web_item_id is not None}
        out.append(Candidate("BIEN_TOT", p.ext_code, [p.ext_code], f"{p.ext_code} · {p.name}", why, numbers, float(rev)))
    out.sort(key=lambda c: -c.score)
    return out


def _pairs(session: Session, client_id: int, today: date, products: list[Product],
           busy: set[int] = frozenset()) -> list[Candidate]:
    by_code = {p.ext_code.upper(): p for p in products}
    n: dict[str, int] = defaultdict(int)
    both: dict[tuple[str, str], int] = defaultdict(int)
    for lines in session.scalars(select(ErpOrder.lines).where(
            ErpOrder.client_id == client_id, ErpOrder.kind == "DON", ErpOrder.status.in_(SOLD),
            ErpOrder.order_date > today - timedelta(days=PAIR_WINDOW), ErpOrder.order_date <= today)):
        codes = sorted({str(ln.get("ma") or "").strip().upper() for ln in lines or []} & set(by_code))
        for c in codes:
            n[c] += 1
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                both[(a, b)] += 1
    out = []
    for (a, b), k in both.items():
        if k < PAIR_MIN:
            continue
        # Mã chính là mã mà phần lớn đơn của nó có kèm mã kia (vd. máy in → hộp mực, không ngược lại).
        main, extra = (a, b) if k / n[a] >= k / n[b] else (b, a)
        share = k / n[main]
        pm, pe = by_code[main], by_code[extra]
        if pm.id in busy or pe.id in busy:
            continue  # một trong hai mã đang nằm trong chiến dịch khác (soát trùng 22/11/2026)
        if share < PAIR_SHARE or any(x.stock_available is not None and x.stock_available <= 0 for x in (pm, pe)):
            continue
        why = (f"{PAIR_WINDOW} ngày qua có {n[main]} đơn mua {main}, {k} đơn trong đó mua kèm {extra} "
               f"({share:.0%}). Gợi ý: ghi \"Mua kèm {pe.name}\" trên trang và tin sàn của {main}, hoặc làm combo.")
        numbers = {"don_chinh": n[main], "cung_don": k, "ty_le": round(share, 3), "ngay": PAIR_WINDOW}
        out.append(Candidate("BAN_KEM", f"{main}+{extra}", [main, extra], f"{pm.name} + {pe.name}", why, numbers,
                             float(k) + share))
    out.sort(key=lambda c: -c.score)
    return out


def _band_candidates(products: list[Product], s: Sales, busy: set[int]) -> list[Product]:
    """Mã nên hỏi nhóm biên trước khi xét: bán chạy nhất (cho Biên tốt) rồi tồn lớn nhất (để ghi biên âm cho Tồn chậm)."""
    selling = sorted((p for p in products if p.id not in busy and s.revenue.get(p.ext_code.upper(), 0) > 0),
                     key=lambda p: -s.revenue.get(p.ext_code.upper(), 0))
    stocked = sorted((p for p in products if p.id not in busy and (p.stock_available or 0) >= TON_CHAM_MIN_STOCK),
                     key=lambda p: -((p.stock_available or 0) * (p.sale_price or 1)))
    out, seen = [], set()
    for p in selling[:BAND_CANDIDATES * 2 // 3] + stocked:
        if p.id not in seen:
            out.append(p)
            seen.add(p.id)
        if len(out) >= BAND_CANDIDATES:
            break
    return out


def candidates(session: Session, client: Client, today: date, res: ScanResult, http=None) -> list[Candidate]:
    products = list(session.scalars(select(Product).where(Product.client_id == client.id, Product.active)
                                    .order_by(Product.ext_code)))
    if not products:
        res.notes.append("Chưa có sản phẩm (chưa nối app quản lý hoặc chưa nhập).")
        return []
    s = sales(session, client.id, today)
    busy = _in_campaign(session, client.id, today)
    try:
        erp_sync.refresh_bands(session, client, _band_candidates(products, s, busy), http)
    except BusinessError as e:
        res.notes.append(f"Chưa hỏi được nhóm biên mới ({e.message}), dùng nhóm biên đã lưu.")
    slow: list[Candidate] = []
    if s.first is None:
        res.notes.append("Chưa có đơn đã chốt nào nên chưa tính được nhịp bán.")
    elif s.days < MIN_HISTORY:
        res.notes.append(f"Dữ liệu đơn mới có từ {s.first:%d/%m/%Y} ({s.days} ngày), cần đủ {MIN_HISTORY} ngày "
                         "mới xét tồn chậm.")
    else:
        slow = _slow(products, s, busy)
    # Một mã chỉ một loại: biên cao mà bán chậm là tồn chậm (trang ghi thêm "còn chỗ giảm giá").
    slow_codes = {c.key for c in slow}
    return ([c for c in _good_margin(products, s, busy) if c.key not in slow_codes] + slow
            + _pairs(session, client.id, today, products, busy) + _rebuy(client, res, http))


def _rebuy(client: Client, res: ScanResult, http=None) -> list[Candidate]:
    try:
        ink = erp_sync.ink_summary(client, http)
    except BusinessError as e:
        res.notes.append(f"Chưa đọc được số khách đến hạn mực ({e.message}).")
        return []
    if ink is None or not ink["goi"]:
        return []
    why = f"App quản lý có {ink['goi']} khách đã quá nhịp lấy mực"
    why += f", thêm {ink['sap']} khách sắp đến hạn trong 7 ngày." if ink["sap"] else "."
    if ink["xong_tuan"]:
        why += f" Tuần này đã gọi {ink['xong_tuan']} cuộc."
    why += " Mở danh sách Nhắc mực bên app quản lý để gọi hỏi thăm; tin gửi khách vẫn duyệt bên đó."
    return [Candidate("BAN_LAI", "MUC", [], "Khách lâu chưa lấy mực", why, ink, float(ink["goi"]))]


def _pick(cands: list[Candidate], blocked: set[tuple[str, str]]) -> list[Candidate]:
    """Lấy luân phiên theo loại (mỗi loại cái điểm cao nhất trước) tới MAX_SHOWN, bỏ đề xuất đang ẩn."""
    by_kind: dict[str, list[Candidate]] = defaultdict(list)
    for c in cands:
        if (c.kind, c.key) not in blocked:
            by_kind[c.kind].append(c)
    picked: list[Candidate] = []
    while len(picked) < MAX_SHOWN and any(by_kind.values()):
        for k in ORDER:
            if by_kind.get(k) and len(picked) < MAX_SHOWN:
                picked.append(by_kind[k].pop(0))
    return picked


def scan(session: Session, client: Client, today: date | None = None, http=None) -> ScanResult:
    today = today or today_vn()
    res = ScanResult()
    rows = {(o.kind, o.key): o for o in session.scalars(select(SalesOpportunity).where(
        SalesOpportunity.client_id == client.id))}
    blocked = {k for k, o in rows.items() if o.status in ("BO_QUA", "DA_LAM", "DA_TAO_CD")
               and (o.snooze_until is None or o.snooze_until > today)}
    picked = _pick(candidates(session, client, today, res, http), blocked)
    now = datetime.now(timezone.utc)
    keep = set()
    for c in picked:
        o = rows.get((c.kind, c.key))
        if o is None:
            o = SalesOpportunity(client_id=client.id, kind=c.kind, key=c.key)
            session.add(o)
        elif o.status != "MOI":
            o.campaign_id, o.decided_by, o.decided_at, o.snooze_until = None, "", None, None
        o.codes, o.title, o.reason, o.numbers, o.score = c.codes, c.title[:300], c.reason, c.numbers, c.score
        o.status, o.found_at = "MOI", now
        keep.add((c.kind, c.key))
    for k, o in rows.items():
        if o.status == "MOI" and k not in keep:
            o.status = "HET"  # quét lại không còn đúng (đã bán bớt, đã vào chiến dịch...) hoặc nhường chỗ
    res.found = len(picked)
    st = session.get(SyncState, f"sales_opps:{client.id}")
    if st is None:
        st = SyncState(key=f"sales_opps:{client.id}", value={})
        session.add(st)
    st.value = {"at": now.isoformat(), "found": res.found, "notes": res.notes}
    audit.log(session, None, "sales_opps.scan", client.id, found=res.found)
    session.commit()
    return res


def scan_all(session: Session, today: date | None = None) -> dict[str, int]:
    """n8n gọi sáng Thứ 2 (cùng lúc lập lịch): quét mọi khách đang phục vụ có sản phẩm."""
    out = {}
    has = select(Product.client_id).distinct()
    for c in session.scalars(select(Client).where(Client.status == "ACTIVE", Client.id.in_(has)).order_by(Client.code)):
        try:
            out[c.code] = scan(session, c, today).found
        except Exception:  # một khách lỗi không làm hỏng lượt của khách khác và việc lập lịch
            session.rollback()
            out[c.code] = 0
    return out


def scan_now(session: Session, user: User, client_id: int) -> ScanResult:
    client = get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới quét được.", status=403)
    return scan(session, client)


def last_scan(session: Session, client_id: int) -> dict:
    st = session.get(SyncState, f"sales_opps:{client_id}")
    return dict(st.value) if st is not None else {}


def visible(user: User, o: SalesOpportunity) -> bool:
    return user.is_owner or o.kind not in OWNER_ONLY


def listing(session: Session, user: User, client_id: int) -> tuple[list[SalesOpportunity], list[SalesOpportunity]]:
    """(đề xuất mới, đã xử lý 8 tuần gần nhất) mà người này được xem."""
    get_client(session, user, client_id)
    rows = list(session.scalars(select(SalesOpportunity).where(SalesOpportunity.client_id == client_id)))
    rows = [o for o in rows if visible(user, o)]
    new = sorted((o for o in rows if o.status == "MOI"), key=lambda o: (ORDER.index(o.kind), -o.score))
    since = datetime.now(timezone.utc) - timedelta(days=DONE_DAYS)
    done = sorted((o for o in rows if o.status in ("BO_QUA", "DA_LAM", "DA_TAO_CD")
                   and o.decided_at is not None and o.decided_at >= since), key=lambda o: o.decided_at, reverse=True)
    return new, done


def get(session: Session, user: User, client_id: int, opp_id: int) -> SalesOpportunity:
    get_client(session, user, client_id)
    o = session.get(SalesOpportunity, opp_id)
    if o is None or o.client_id != client_id or not visible(user, o):
        raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
    return o


def decide(session: Session, user: User, client_id: int, opp_id: int, status: str) -> SalesOpportunity:
    if status not in ("BO_QUA", "DA_LAM"):
        raise _bad("Thao tác không hợp lệ.")
    o = get(session, user, client_id, opp_id)
    if o.status != "MOI":
        raise _bad("Đề xuất này đã được xử lý.")
    days = SKIP_DAYS if status == "BO_QUA" else DONE_DAYS
    o.status, o.snooze_until = status, today_vn() + timedelta(days=days)
    o.decided_by, o.decided_at = user.full_name, datetime.now(timezone.utc)
    audit.log(session, user.id, "sales_opps.decide", client_id, opp_id=o.id, status=status)
    session.commit()
    return o


def create_campaign(session: Session, user: User, client_id: int, opp_id: int) -> SalesOpportunity:
    """Tạo chiến dịch NHÁP từ đề xuất: đủ sản phẩm, mục tiêu, 4 tuần từ Thứ 2 tới, lý do ghi vào ghi chú.
    Kế hoạch chiến dịch vẫn phải soạn và duyệt như mọi chiến dịch, không có gì tự đăng."""
    from . import campaigns
    from .models import SALES_OPP_KINDS
    from .planner import next_monday
    o = get(session, user, client_id, opp_id)
    if o.status != "MOI":
        raise _bad("Đề xuất này đã được xử lý.")
    if o.kind not in GOALS:
        raise _bad("Loại đề xuất này không tạo chiến dịch.")
    ids = [str(i) for i in session.scalars(select(Product.id).where(
        Product.client_id == client_id, func.upper(Product.ext_code).in_([c.upper() for c in o.codes])))]
    start = next_monday(today_vn())
    form = {"name": f"{SALES_OPP_KINDS[o.kind]}: {o.title}"[:200], "goal": GOALS[o.kind],
            "start_date": start.isoformat(), "end_date": (start + timedelta(days=CAMPAIGN_DAYS)).isoformat(),
            "note": f"Tạo từ đề xuất Cơ hội bán hàng ({o.found_at:%d/%m/%Y}). {o.reason}"}
    oid = o.id
    c = campaigns.create(session, user, client_id, form, lambda k: ids if k == "product_ids" else [])
    o = session.get(SalesOpportunity, oid)
    o.status, o.campaign_id, o.snooze_until = "DA_TAO_CD", c.id, today_vn() + timedelta(days=DONE_DAYS)
    o.decided_by, o.decided_at = user.full_name, datetime.now(timezone.utc)
    audit.log(session, user.id, "sales_opps.campaign", client_id, opp_id=o.id, campaign_id=c.id)
    session.commit()
    return o
