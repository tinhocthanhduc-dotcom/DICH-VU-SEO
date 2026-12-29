"""Đọc khách hỏi từ ONE (Office AI ONE) qua cổng chỉ đọc /feeds/inquiries (anh Tuấn chốt 11/12/2026).

- Khách hỏi nhân viên ghi ở ONE (có SĐT/MST để ONE tự tìm đơn đầu): app này đọc lại mỗi giờ, cùng lượt n8n đọc app quản
  lý, rồi ghi vào bảng leads (source_system = "ONE", ext_id = id bên ONE).
- ONE chỉ gửi: lúc hỏi, nguồn, mã khách đọc, giai đoạn, id đơn đầu bên app quản lý. Không có tên, SĐT, MST, nhu cầu,
  số tiền: app này vẫn không lưu thông tin cá nhân của khách.
- Mã khách đọc khớp chiến dịch thì gắn chiến dịch (bằng chứng "khách đọc mã", mức A). Đơn đầu ONE tìm được thì ghi
  số đơn vào khách hỏi để đơn đó quy về chiến dịch; đơn chưa đồng bộ về thì giữ "DON:<id>" và lượt sau gắn tiếp.
- App chạy độc lập với ONE (anh Tuấn 29/12/2026): form ghi khách hỏi trong app luôn mở, ONE tắt vẫn ghi được. Khỏi đếm đôi:
  app chỉ TỰ gộp khi có dấu hiệu chắc: cùng cuộc Messenger (hai bên cùng lấy giờ khách nhắn), hoặc cùng kênh, gần giờ và cùng mã
  chiến dịch khách đọc. Còn lại giữ hai dòng, màn Khách hỏi ghi "Có thể trùng" để người bấm Gộp: gộp nhầm là mất một khách. Khóa đọc nằm trong deploy/.env (ONE_FEED_KEY),
  không lưu vào database. App không ghi gì sang ONE.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from . import audit, leads, orders
from .config import get_settings
from .errors import BusinessError
from .models import Client, ErpOrder, FacebookMessage, Lead, SyncState, User

CHANNELS = {"phone_call": "DIEN_THOAI", "zalo": "ZALO", "facebook": "FACEBOOK", "website": "WEB",
            "google_maps": "MAPS", "google_ads": "ADS", "referral": "GIOI_THIEU", "walk_in": "KHAC",
            "field_visit": "KHAC", "new_business": "KHAC", "other": "KHAC",
            # ONE-162: nguồn kênh nội dung riêng (zalo bên ONE = Zalo cá nhân, zalo_oa = Zalo OA; app gộp một kênh ZALO)
            "zalo_oa": "ZALO", "tiktok": "TIKTOK", "youtube": "YOUTUBE"}
STATUSES = {"new": "MOI", "replied": "MOI", "quoted": "DA_BAO_GIA", "won": "DA_MUA", "lost": "KHONG_MUA"}
ERP_KINDS = ("postgres_ro",)  # nguồn đơn bên ONE là app quản lý (đọc PostgreSQL chỉ đọc)
PENDING = "DON:"              # đơn đầu chưa đồng bộ về app này: giữ id ERP, lượt sau đổi thành số đơn
MAX_PAGES = 20
SAME_MINUTES = 15            # ghi cùng một khách ở cả app và ONE thường cách nhau vài phút
MESSENGER_MINUTES = 5        # cùng một cuộc Messenger: máy hai bên đều ghi giờ khách nhắn
MESSENGER_EXT = "fbm:"       # khách hỏi app tự ghi từ tin Messenger (facebook_messages._lead)
HINT_DAYS = 7                # chỉ nhắc "Có thể trùng" với khách hỏi mới chừng này ngày
RANK = {"MOI": 0, "DA_BAO_GIA": 1, "KHONG_MUA": 2, "DA_MUA": 3}   # ONE thấy đơn thật thì thắng "Không mua"
PAGE = 500
STATE = "one:inquiries"
LOCK = 0x4F4E4531  # khóa tư vấn Postgres: mỗi lúc chỉ một lượt đọc ONE (n8n mỗi giờ và nút bấm tay, review #183 L1)
ERRORS = {401: "Khóa ONE sai, đã ngắt hoặc thiếu quyền đọc khách hỏi. Tạo khóa ở ONE › Thiết lập › App kết nối "
               "(hoặc lấy INQUIRY_FEED_KEY trong .env của ONE), dán vào deploy/.env (ONE_FEED_KEY).",
          404: "Cổng khách hỏi bên ONE đang tắt (thiếu INQUIRY_FEED_ORG_ID / INQUIRY_FEED_KEY trong .env của ONE).",
          429: "ONE báo gọi quá nhiều lần, lượt sau đọc tiếp."}


@dataclass
class SyncResult:
    new: int = 0
    updated: int = 0
    linked: int = 0

    def summary(self) -> str:
        return f"Khách hỏi từ ONE: mới {self.new}, cập nhật {self.updated}, gắn đơn đầu {self.linked}."


def enabled() -> bool:
    s = get_settings()
    return bool(s.one_feed_key) and not s.is_staging


def linked(client: Client) -> bool:
    """Khách này đang nối ONE (chỉ để ghi chú trên màn hình; không tắt việc nào của app)."""
    return enabled() and client.code == get_settings().erp_client_code


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.one_feed_url.rstrip("/"), timeout=30,
                        headers={"Authorization": f"Bearer {s.one_feed_key}"})


def _get(http: httpx.Client, params: dict) -> dict:
    try:
        r = http.get("/feeds/inquiries", params={k: v for k, v in params.items() if v not in (None, "")})
    except httpx.HTTPError as e:
        raise BusinessError("ONE_DOWN", f"Không gọi được ONE ({type(e).__name__}).", status=502) from None
    if r.status_code in ERRORS:
        raise BusinessError("ONE_REFUSED", ERRORS[r.status_code], status=502)
    if r.status_code != 200:
        raise BusinessError("ONE_ERROR", f"ONE trả lỗi {r.status_code}.", status=502)
    try:
        data = r.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("inquiries"), list) or \
            not isinstance(data.get("next") or {}, dict):
        raise _broken()
    return data


def _broken() -> BusinessError:
    return BusinessError("ONE_ERROR", "ONE trả dữ liệu không đọc được, lượt sau đọc lại.", status=502)


def _state(session: Session) -> SyncState:
    st = session.get(SyncState, STATE)
    if st is None:
        st = SyncState(key=STATE, value={})
        session.add(st)
    return st


def _order_number(session: Session, client_id: int, first: dict | None) -> str:
    """Số đơn (ext_id) của đơn đầu, hoặc "DON:<id ERP>" khi đơn chưa đồng bộ về; "" khi không phải đơn ERP."""
    if not isinstance(first, dict) or first.get("source_kind") not in ERP_KINDS or not first.get("external_id"):
        return ""
    key = PENDING + str(first["external_id"])[:30]
    o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client_id, ErpOrder.erp_key == key))
    return o.ext_id if o is not None else key


def _heard(item: dict) -> str:
    return "".join(ch for ch in str(item.get("campaign_code") or "").upper() if ch.isalnum() or ch == "-")[:24]


def _near(session: Session, client_id: int, at: datetime, minutes: int, *where) -> Lead | None:
    gap = timedelta(minutes=minutes)
    rows = session.scalars(select(Lead).where(Lead.client_id == client_id, Lead.at >= at - gap, Lead.at <= at + gap, *where)).all()
    return min(rows, key=lambda x: (abs(x.at - at), x.id), default=None)


def _same_in_app(session: Session, client: Client, channel: str, at: datetime, heard: str) -> Lead | None:
    """Dòng app đã ghi mà chắc là cùng khách với dòng ONE vừa gửi."""
    if channel == "FACEBOOK":
        lead = _near(session, client.id, at, MESSENGER_MINUTES, Lead.channel == "MESSENGER", Lead.source_system != "ONE",
                     Lead.ext_id.startswith(MESSENGER_EXT))
        if lead is not None:
            return lead
    if not heard:
        return None
    return _near(session, client.id, at, SAME_MINUTES, Lead.source_system != "ONE", Lead.ext_id == "", Lead.channel == channel,
                 Lead.code_heard == heard)


def one_messenger(session: Session, client_id: int, at: datetime) -> Lead | None:
    """ONE đã gửi về trước cuộc Messenger app đang ghi: dùng luôn dòng đó, không ghi thêm."""
    return _near(session, client_id, at, MESSENGER_MINUTES, Lead.channel == "FACEBOOK", Lead.source_system == "ONE",
                 Lead.taken_by == "ONE", Lead.id.not_in(select(FacebookMessage.lead_id).where(
                     FacebookMessage.client_id == client_id, FacebookMessage.lead_id.is_not(None))))   # của cuộc khác rồi


def merge(session: Session, user: User, mine: Lead, one: Lead) -> None:
    """Gộp dòng ONE (one) vào dòng app ghi (mine): giữ điều người đã ghi, lấy thêm chiến dịch, đơn, giai đoạn từ ONE."""
    if one.source_system != "ONE" or one.taken_by != "ONE" or mine.source_system == "ONE" or mine.client_id != one.client_id:
        raise BusinessError("BAD_MERGE", "Hai dòng này không gộp được (đã gộp rồi hoặc không phải một dòng app và một dòng ONE).")
    if mine.campaign_id is None and one.campaign_id is not None:
        mine.campaign_id, mine.evidence, mine.code_heard = one.campaign_id, one.evidence, one.code_heard
    if one.erp_order_id and not mine.erp_order_id:
        mine.erp_order_id = one.erp_order_id
    if RANK[one.status] > RANK[mine.status]:
        mine.status = one.status
    mine.source_system, mine.ext_id = "ONE", one.ext_id
    # Cuộc Messenger đang gắn dòng ONE đi theo dòng giữ lại: khách nhắn tiếp vẫn là khách hỏi này.
    session.execute(update(FacebookMessage).where(FacebookMessage.client_id == one.client_id, FacebookMessage.lead_id == one.id)
                    .values(lead_id=mine.id))
    audit.log(session, user.id, "lead.merge", mine.client_id, lead_id=mine.id, gop_tu=one.code, one_id=one.ext_id)
    session.delete(one)
    session.flush()


def _alike(one: Lead, mine: Lead) -> bool:
    """Dòng ONE và dòng app có thể là một khách: cùng kênh (Messenger bên ONE là Facebook), gần giờ, chưa gộp với ai."""
    if one.source_system != "ONE" or one.taken_by != "ONE" or mine.source_system == "ONE":
        return False
    messenger = mine.ext_id.startswith(MESSENGER_EXT)
    if (mine.ext_id and not messenger) or one.channel != ("FACEBOOK" if messenger else mine.channel):
        return False
    return abs(mine.at - one.at) <= timedelta(minutes=SAME_MINUTES)


def merge_recorded(session: Session, user: User, lead: Lead) -> None:
    """Chiều ngược: ONE về trước, người ghi app sau, cùng kênh, gần giờ, cùng mã khách đọc."""
    if not lead.code_heard:
        return
    one = _near(session, lead.client_id, lead.at, SAME_MINUTES, Lead.source_system == "ONE", Lead.taken_by == "ONE",
                Lead.channel == lead.channel, Lead.code_heard == lead.code_heard)
    if one is not None:
        merge(session, user, lead, one)


def maybe_same(session: Session, client: Client, now: datetime | None = None) -> dict[int, Lead]:
    """Dòng ONE gửi về → dòng app ghi cùng kênh, gần giờ, chưa gộp: người xem rồi bấm Gộp nếu đúng là một khách."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=HINT_DAYS)
    rows = session.scalars(select(Lead).where(Lead.client_id == client.id, Lead.at >= since).order_by(Lead.id)).all()
    out = {}
    for one in rows:
        same = [x for x in rows if _alike(one, x)]
        if same:
            out[one.id] = min(same, key=lambda x: (abs(x.at - one.at), x.id))
    return out


def merge_by_hand(session: Session, user: User, one_id: int, mine_id: int) -> Lead:
    one, mine = leads.get_lead(session, user, one_id), leads.get_lead(session, user, mine_id)
    if not _alike(one, mine):
        raise BusinessError("BAD_MERGE", f"Chỉ gộp được dòng ONE với dòng app cùng kênh, cách nhau không quá {SAME_MINUTES} phút.")
    merge(session, user, mine, one)
    orders.reattribute(session, mine.client_id, [x for x in (mine.erp_order_id,) if x and not x.startswith(PENDING)])
    session.commit()
    return mine


def _apply(session: Session, client: Client, item: dict, res: SyncResult) -> list[str]:
    if not isinstance(item, dict) or not item.get("id"):
        raise _broken()
    ext = str(item.get("id") or "")[:60]
    channel = CHANNELS.get(str(item.get("source") or ""), "KHAC")
    try:
        at = datetime.fromisoformat(str(item.get("received_at")))
    except ValueError:
        raise _broken() from None
    if at.tzinfo is None:
        raise _broken()
    lead = session.scalar(select(Lead).where(Lead.client_id == client.id, Lead.source_system == "ONE",
                                             Lead.ext_id == ext))
    if lead is None and (lead := _same_in_app(session, client, channel, at, _heard(item))) is not None:
        lead.source_system, lead.ext_id = "ONE", ext
        heard = _heard(item)
        if lead.campaign_id is None and heard:
            campaign, evidence = leads.match_campaign(session, client.id, heard, at)
            if campaign is not None:
                lead.campaign_id, lead.evidence, lead.code_heard = campaign.id, evidence, heard
    if lead is None:
        heard = _heard(item)
        campaign, evidence = leads.match_campaign(session, client.id, heard, at)
        lead = leads.add(session, client.id, at, channel=channel, campaign_id=campaign.id if campaign else None,
                         evidence=evidence, code_heard=heard, need="", source_system="ONE", ext_id=ext, taken_by="ONE")
        res.new += 1
    else:
        res.updated += 1
    by_hand = lead.taken_by != "ONE"  # dòng người ghi trong app rồi gộp: giữ điều người đã ghi, ONE chỉ bổ sung
    if not by_hand:
        lead.channel = channel
    status = STATUSES.get(str(item.get("stage") or ""), lead.status)
    if not by_hand or RANK[status] > RANK[lead.status]:   # người đã ghi "Đã mua" thì ONE không kéo lùi
        lead.status = status
    number = _order_number(session, client.id, item.get("first_order"))
    if by_hand and lead.erp_order_id and not lead.erp_order_id.startswith(PENDING):
        number = ""
    touched = []
    if number and number != lead.erp_order_id:
        touched = [lead.erp_order_id, number]
        lead.erp_order_id = number
        if not number.startswith(PENDING):
            res.linked += 1
    session.flush()
    return touched


def _resolve_pending(session: Session, client: Client, res: SyncResult) -> list[str]:
    """Đơn đầu ONE đã báo nhưng lúc đó chưa đồng bộ về: giờ có thì đổi sang số đơn."""
    out = []
    for lead in session.scalars(select(Lead).where(Lead.client_id == client.id, Lead.source_system == "ONE",
                                                   Lead.erp_order_id.like(PENDING + "%"))):
        o = session.scalar(select(ErpOrder).where(ErpOrder.client_id == client.id,
                                                  ErpOrder.erp_key == lead.erp_order_id))
        if o is not None:
            lead.erp_order_id = o.ext_id
            out.append(o.ext_id)
            res.linked += 1
    session.flush()
    return out


def run(session: Session, http: httpx.Client | None = None) -> SyncResult:
    """Một lượt đọc. Lỗi giữa chừng thì không ghi gì (giữ mốc cũ, lượt sau đọc lại)."""
    if not get_settings().one_feed_key:
        raise BusinessError("DISABLED", "Chưa nối ONE: thiếu ONE_FEED_KEY trong deploy/.env.", status=400)
    if get_settings().is_staging:
        raise BusinessError("DISABLED", "Bản thử không đọc ONE.", status=400)
    client = session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))
    if client is None:
        raise BusinessError("NOT_FOUND", f"Không có khách {get_settings().erp_client_code} để nhận khách hỏi.",
                            status=400)
    if not session.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": LOCK}):
        session.rollback()
        raise BusinessError("BUSY", "Đang có một lượt đọc khách hỏi từ ONE khác, chờ chút rồi bấm lại.", status=409)
    own = http is None
    http = http or _client()
    res = SyncResult()
    try:
        st = _state(session)
        cursor = {"since": st.value.get("since"), "after": st.value.get("after")}
        touched: list[str] = []
        for _ in range(MAX_PAGES):
            data = _get(http, {**cursor, "limit": PAGE})
            for item in data.get("inquiries") or []:
                touched += _apply(session, client, item, res)
            if data.get("next"):
                cursor = {"since": data["next"].get("since"), "after": data["next"].get("after")}
            if not data.get("more"):
                break
        touched += _resolve_pending(session, client, res)
        st.value = {**st.value, **cursor, "at": datetime.now(timezone.utc).isoformat(), "summary": res.summary()}
        orders.reattribute(session, client.id, [x for x in touched if x and not x.startswith(PENDING)])
    except BusinessError:
        session.rollback()
        raise
    except (TypeError, ValueError, KeyError, AttributeError):  # dữ liệu ONE sai kiểu: báo lỗi gọn, không 500
        session.rollback()
        raise _broken() from None
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            http.close()
    audit.log(session, None, "one.inquiries", client.id, new=res.new, updated=res.updated, linked=res.linked)
    session.commit()
    return res


def last_run(session: Session) -> dict:
    st = session.get(SyncState, STATE)
    return dict(st.value) if st is not None else {}
