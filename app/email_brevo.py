"""Kênh Email qua Brevo (T2 lộ trình kênh 2027, anh Tuấn cho làm sớm 11/12/2026). Hướng dẫn: docs/EMAIL-BREVO.md.

- Mỗi khách dùng tài khoản Brevo của chính mình (gói miễn phí 300 thư/ngày). Khóa API lưu mã hóa, không hiện lại.
- Danh bạ email ở app này là gốc. Khách Thành Đức lấy từ app quản lý (cổng /marketing/v1/email-contacts, khóa riêng
  "growth-os-email"), thêm tay được. Email lấy về là email liên hệ / hóa đơn, KHÔNG phải đồng ý nhận quảng cáo: người mới
  luôn ở "Chưa hỏi"; chỉ người "Đồng ý nhận tin" (nhân viên ghi cách hỏi) mới được gửi thư quảng cáo.
- NĐ 91/2020: tiêu đề bắt đầu "[QC] ", cuối thư có tên, địa chỉ, điện thoại, email, web của người gửi rồi tới link từ chối;
  từ chối là dừng ngay và gửi một thư xác nhận (không quảng cáo); mỗi địa chỉ không quá 3 thư quảng cáo/24 giờ (app chặt
  hơn: 1 thư/24 giờ).
- Thư quảng cáo đi bằng Email Campaigns của Brevo (Brevo cấm gửi quảng cáo bằng đường thư giao dịch). Link từ chối là
  {{ unsubscribe }} của Brevo: Brevo chặn ngay địa chỉ đó, báo về app qua webhook, mỗi giờ app đối chiếu lại danh sách
  chặn. Thư xác nhận từ chối là thư thông báo nên đi đường giao dịch (/smtp/email).
- Tin gửi khách luôn duyệt tay: Nhân viên soạn → gửi duyệt → chỉ Chủ bấm "Duyệt và gửi". Ngoài 8:00–20:00 thì hẹn 8:00.
- Bản thử (staging) không bao giờ gửi thư.
"""
from __future__ import annotations

import html
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import audit, markdown, outbox
from .clients import get_client
from .config import get_settings
from .errors import BusinessError
from .models import (EMAIL_CONSENT_WAYS, Client, EmailCampaign, EmailConnection, EmailContact, SyncState, User)
from .web_publish import decrypt, encrypt

API = "https://api.brevo.com/v3"
VN = ZoneInfo("Asia/Ho_Chi_Minh")
SEND_FROM, SEND_TO = time(8, 0), time(20, 0)   # gửi trong giờ này, ngoài giờ thì hẹn 8:00 sáng
GAP = timedelta(hours=24)                      # mỗi địa chỉ tối đa 1 thư quảng cáo / 24 giờ
STATS_DAYS = 30                                # cập nhật số mở/bấm 30 ngày sau khi gửi
STATS_EVERY = timedelta(hours=1)
QC = "[QC] "
_EMAIL = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)*\.[a-z]{2,}$")
ERP_STATE = "erp:email_contacts"
WEBHOOK_EVENTS = ["unsubscribed", "hardBounce", "spam"]


class BrevoError(BusinessError):
    def __init__(self, kind: str, message: str):
        super().__init__("BREVO_" + kind, message, status=400)
        self.kind = kind


def explain(status: int, data: dict) -> BrevoError:
    code, msg = str(data.get("code", "")), str(data.get("message", ""))[:300]
    detail = f" (Brevo: {status} {code} {msg})".rstrip()
    low = msg.lower()
    if "ip" in low and ("unrecognised" in low or "unrecognized" in low or "authoris" in low or "authoriz" in low):
        return BrevoError("IP", "Brevo chặn vì máy chủ Z2 gọi từ địa chỉ IP lạ. Mở email Brevo vừa gửi (hoặc Brevo › "
                                "Settings › Security › Authorized IPs) bấm cho phép IP đó, rồi bấm Kiểm tra lại." + detail)
    if status == 401:
        return BrevoError("KEY", "Khóa API Brevo sai hoặc đã bị xóa. Tạo khóa mới ở Brevo › Settings › SMTP & API › "
                                 "API Keys rồi dán lại." + detail)
    if status == 403 and ("not activated" in low or "account" in low and "valid" in low):
        return BrevoError("ACCOUNT", "Tài khoản Brevo chưa được kích hoạt gửi chiến dịch (Brevo đang duyệt tài khoản "
                                     "mới, thường dưới 1 ngày). Chờ email của Brevo rồi thử lại." + detail)
    if status == 402 or "credit" in low:
        return BrevoError("QUOTA", "Brevo báo hết lượt gửi hôm nay (gói miễn phí 300 thư/ngày). Gửi lại vào ngày mai."
                          + detail)
    if status == 429:
        return BrevoError("RATE", "Brevo đang giới hạn số lần gọi. Thử lại sau ít phút." + detail)
    return BrevoError("OTHER", "Brevo từ chối yêu cầu." + detail)


class Api:
    def __init__(self, key: str, http: httpx.Client | None = None):
        self.key = key
        self.http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))

    def do(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.http.request(method, API + path, headers={"api-key": self.key, "accept": "application/json"}, **kw)
        except httpx.TimeoutException:
            raise BrevoError("NET", "Brevo không trả lời kịp. Thử lại sau ít phút.")
        except httpx.HTTPError as e:
            raise BrevoError("NET", f"Không kết nối được tới Brevo ({type(e).__name__}). Thử lại sau.")
        try:
            data = r.json() if r.content else {}
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise explain(r.status_code, data if isinstance(data, dict) else {})
        return data if isinstance(data, dict) else {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)


def normalize_email(raw: str | None) -> str:
    """Email đầu tiên hợp lệ trong chuỗi (app quản lý có khi ghi 2 email cách dấu phẩy / chấm phẩy), chữ thường."""
    for part in re.split(r"[,;\s/]+", (raw or "").strip().lower()):
        if len(part) <= 200 and _EMAIL.match(part):
            return part
    return ""


# ---------- Kết nối Brevo ----------

def connection(session: Session, client_id: int) -> EmailConnection | None:
    return session.get(EmailConnection, client_id)


def api_for(conn: EmailConnection, http: httpx.Client | None = None) -> Api:
    if not conn.api_key_enc:
        raise BrevoError("KEY", "Chưa dán khóa API Brevo.")
    return Api(decrypt(conn.api_key_enc), http)


def webhook_url(conn: EmailConnection) -> str:
    return f"{get_settings().public_url.rstrip('/')}/email/brevo/{conn.webhook_secret}"


def save_connection(session: Session, user: User, client_id: int, form: dict,
                    http: httpx.Client | None = None) -> EmailConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    key = (form.get("api_key") or "").strip()
    if key and (not key.startswith("xkeysib-") or len(key) < 30 or " " in key):
        raise BusinessError("BAD_KEY", "Khóa API Brevo có dạng xkeysib-… (Brevo › Settings › SMTP & API › API Keys). "
                                       "Không dùng khóa SMTP (xsmtpsib-…).", status=400)
    sender = normalize_email(form.get("sender_email"))
    if not sender:
        raise BusinessError("BAD_SENDER", "Nhập email người gửi đúng dạng, ví dụ info@thanhduc.vn.", status=400)
    reply = (form.get("reply_to") or "").strip()
    reply = normalize_email(reply) if reply else ""
    if (form.get("reply_to") or "").strip() and not reply:
        raise BusinessError("BAD_REPLY", "Email nhận trả lời không đúng dạng.", status=400)
    name = (form.get("sender_name") or "").strip()[:120] or client.name[:120]
    limit = (form.get("daily_limit") or "300").strip()
    if not limit.isdigit() or not 1 <= int(limit) <= 100000:
        raise BusinessError("BAD_LIMIT", "Số thư tối đa mỗi ngày là số từ 1 (gói miễn phí Brevo: 300).", status=400)
    conn = connection(session, client.id)
    if conn is None:
        if not key:
            raise BusinessError("KEY_REQUIRED", "Cần dán khóa API Brevo.", status=400)
        conn = EmailConnection(client_id=client.id, webhook_secret=secrets.token_urlsafe(24))
        session.add(conn)
    if key:
        conn.api_key_enc = encrypt(key)
        conn.webhook_id = conn.folder_id = None  # khóa mới có thể là tài khoản Brevo khác
    conn.sender_name, conn.sender_email, conn.reply_to, conn.daily_limit = name, sender, reply, int(limit)
    audit.log(session, user.id, "email.connection", client.id, sender=sender, new_key=bool(key))
    session.commit()
    check(session, conn, http=http)
    return conn


def check(session: Session, conn: EmailConnection, http: httpx.Client | None = None) -> EmailConnection:
    """Gọi Brevo: tài khoản, gói, người gửi đã kích hoạt chưa, tên miền đã xác thực chưa; tạo thư mục + webhook nếu thiếu."""
    conn.checked_at = _now()
    try:
        api = api_for(conn, http)
        acc = api.do("GET", "/account")
        conn.account_email = str(acc.get("email", ""))[:200]
        plans = acc.get("plan") or []
        conn.plan = ", ".join(f"{p.get('type', '')} · {p.get('credits', '')} {p.get('creditsType', '')}".strip()
                              for p in plans if isinstance(p, dict))[:120]
        senders = api.do("GET", "/senders").get("senders") or []
        conn.sender_ok = any(str(s.get("email", "")).lower() == conn.sender_email and s.get("active", True)
                             for s in senders if isinstance(s, dict))
        domain = conn.sender_email.split("@", 1)[-1]
        domains = api.do("GET", "/senders/domains").get("domains") or []
        conn.domain_ok = any(str(d.get("domain_name", "")).lower() == domain and d.get("authenticated")
                             for d in domains if isinstance(d, dict))
        if conn.folder_id is None:
            conn.folder_id = int(api.do("POST", "/contacts/folders", json={"name": "DVSEO"}).get("id"))
        if conn.webhook_id is None and get_settings().public_url.startswith("https://") and not get_settings().is_staging:
            hook = api.do("POST", "/webhooks", json={"url": webhook_url(conn), "type": "marketing",
                                                      "events": WEBHOOK_EVENTS,
                                                      "description": "DVSEO: từ chối nhận / email lỗi"})
            conn.webhook_id = int(hook.get("id")) if hook.get("id") is not None else None
    except BrevoError as e:
        conn.status, conn.error = "LOI", e.message
        session.commit()
        return conn
    missing = []
    if not conn.domain_ok:
        missing.append(f"tên miền {conn.sender_email.split('@', 1)[-1]} chưa xác thực ở Brevo (Senders, Domains, IPs › "
                       "Domains › Authenticate; thêm bản ghi brevo-code, DKIM, DMARC vào DNS)")
    if not conn.sender_ok:
        missing.append(f"người gửi {conn.sender_email} chưa có hoặc chưa kích hoạt ở Brevo (Senders › Add sender, "
                       "nhập mã Brevo gửi về hộp thư đó)")
    conn.status = "SAN_SANG" if not missing else "THIEU"
    conn.error = ("Còn thiếu: " + "; ".join(missing) + ".") if missing else ""
    session.commit()
    return conn


def check_now(session: Session, user: User, client_id: int, http: httpx.Client | None = None) -> EmailConnection:
    client = get_client(session, user, client_id)
    _owner(user)
    conn = connection(session, client.id)
    if conn is None:
        raise BusinessError("NO_CONN", "Dán khóa API Brevo trước.", status=400)
    return check(session, conn, http=http)


def ready(conn: EmailConnection | None) -> bool:
    return conn is not None and conn.status == "SAN_SANG" and bool(conn.api_key_enc)


# ---------- Danh bạ ----------

def contact(session: Session, client_id: int, contact_id: int) -> EmailContact:
    c = session.get(EmailContact, contact_id)
    if c is None or c.client_id != client_id:
        raise BusinessError("NOT_FOUND", "Không thấy email này trong danh bạ.", status=404)
    return c


def list_contacts(session: Session, user: User, client_id: int, consent: str = "", q: str = "") -> list[EmailContact]:
    client = get_client(session, user, client_id)
    stmt = select(EmailContact).where(EmailContact.client_id == client.id)
    if consent == "NGUNG":
        stmt = stmt.where(EmailContact.active.is_(False))
    elif consent:
        stmt = stmt.where(EmailContact.consent == consent, EmailContact.active.is_(True))
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(EmailContact.name).like(like), EmailContact.email.like(like),
                              func.lower(EmailContact.ext_code).like(like)))
    return list(session.scalars(stmt.order_by(EmailContact.updated_at.desc(), EmailContact.id.desc())))


def counts(session: Session, client_id: int) -> dict:
    rows = session.execute(select(EmailContact.consent, func.count()).where(
        EmailContact.client_id == client_id, EmailContact.active.is_(True)).group_by(EmailContact.consent)).all()
    out = {k: v for k, v in rows}
    out["NGUNG"] = session.scalar(select(func.count()).select_from(EmailContact).where(
        EmailContact.client_id == client_id, EmailContact.active.is_(False))) or 0
    return out


def _consent(c: EmailContact, value: str, way: str, note: str, by: str) -> None:
    c.consent, c.consent_way, c.consent_note, c.consent_by, c.consent_at = value, way, note[:300], by[:120], _now()


def add_contact(session: Session, user: User, client_id: int, form: dict) -> EmailContact:
    client = get_client(session, user, client_id)
    email = normalize_email(form.get("email"))
    if not email:
        raise BusinessError("BAD_EMAIL", "Email không đúng dạng.", status=400)
    if session.scalar(select(EmailContact).where(EmailContact.client_id == client.id, EmailContact.email == email)):
        raise BusinessError("DUP_EMAIL", "Email này đã có trong danh bạ, tìm rồi ghi đồng ý ở dòng đó.", status=400)
    c = EmailContact(client_id=client.id, email=email, name=(form.get("name") or "").strip()[:300], source="TAY")
    session.add(c)
    way = form.get("consent_way") or ""
    if way:
        if way not in EMAIL_CONSENT_WAYS:
            raise BusinessError("BAD_WAY", "Chọn cách khách đồng ý.", status=400)
        _consent(c, "DONG_Y", way, (form.get("consent_note") or "").strip(), user.full_name)
    session.flush()
    audit.log(session, user.id, "email.contact_add", client.id, contact=c.id, consent=c.consent)
    session.commit()
    return c


def set_consent(session: Session, user: User, client_id: int, contact_id: int, value: str, way: str = "",
                note: str = "") -> EmailContact:
    client = get_client(session, user, client_id)
    c = contact(session, client.id, contact_id)
    if value not in ("DONG_Y", "TU_CHOI", "CHUA_HOI"):
        raise BusinessError("BAD_CONSENT", "Trạng thái không hợp lệ.", status=400)
    if c.consent in ("HUY_NHAN", "LOI") and value == "DONG_Y":
        raise BusinessError("OPTED_OUT", "Địa chỉ này đã bấm từ chối trong thư hoặc bị Brevo chặn (email lỗi). Không ghi "
                                         "đồng ý lại được ở đây; khách muốn nhận lại thì tự đăng ký lại.", status=400)
    if value == "DONG_Y" and way not in EMAIL_CONSENT_WAYS:
        raise BusinessError("BAD_WAY", "Chọn cách khách đồng ý (gọi điện, Zalo, tại cửa hàng…).", status=400)
    if not c.active and value == "DONG_Y":
        raise BusinessError("INACTIVE", "Email này đã ngừng dùng bên app quản lý.", status=400)
    _consent(c, value, way if value == "DONG_Y" else "", note.strip(), user.full_name)
    audit.log(session, user.id, "email.consent", client.id, contact=c.id, consent=value, way=way)
    session.commit()
    return c


# ---------- Lấy email khách từ app quản lý ----------

def erp_enabled() -> bool:
    s = get_settings()
    return bool(s.erp_email_api_key) and not s.is_staging


def _erp_client(session: Session) -> Client | None:
    return session.scalar(select(Client).where(Client.code == get_settings().erp_client_code))


def _apply_erp(session: Session, client: Client, item: dict) -> str:
    code = str(item.get("code") or "").strip()[:20]
    if not code:
        return ""
    email = normalize_email(item.get("email"))
    active = bool(item.get("active", True)) and bool(email)
    row = session.scalar(select(EmailContact).where(EmailContact.client_id == client.id, EmailContact.source == "ERP",
                                                    EmailContact.ext_code == code, EmailContact.active.is_(True)))
    if row is None:
        row = session.scalar(select(EmailContact).where(EmailContact.client_id == client.id, EmailContact.source == "ERP",
                                                        EmailContact.ext_code == code)
                             .order_by(EmailContact.id.desc()))
    name, kind = str(item.get("name") or "")[:300], str(item.get("kind") or "")[:10]
    if row is not None and (not email or row.email == email):
        row.name, row.kind, row.active = name or row.name, kind, active
        return "sua"
    if not email:
        return ""
    if row is not None:  # đổi email: địa chỉ cũ thôi dùng, địa chỉ mới phải hỏi lại (đồng ý gắn với từng địa chỉ)
        row.active = False
    same = session.scalar(select(EmailContact).where(EmailContact.client_id == client.id, EmailContact.email == email))
    if same is not None:  # đã thêm tay trước đó: gắn mã khách, giữ trạng thái đồng ý
        same.source, same.ext_code, same.name, same.kind, same.active = "ERP", code, name or same.name, kind, active
        return "gan"
    session.add(EmailContact(client_id=client.id, email=email, name=name, kind=kind, source="ERP", ext_code=code,
                             active=active))
    return "moi"


def sync_erp(session: Session, http: httpx.Client | None = None) -> dict:
    """Lượt mỗi giờ: lấy khách có email đổi từ lần trước. Lỗi thì ghi lên kết nối email để hiện ở trang Email."""
    if not erp_enabled():
        return {"bo_qua": True}
    client = _erp_client(session)
    if client is None:
        return {"bo_qua": True}
    s = get_settings()
    st = session.get(SyncState, ERP_STATE)
    if st is None:
        st = SyncState(key=ERP_STATE, value={})
        session.add(st)
    since = (st.value or {}).get("since")
    out = {"moi": 0, "sua": 0, "gan": 0}
    conn = connection(session, client.id)
    owns = http is None
    http = http or httpx.Client(base_url=s.erp_api_url.rstrip("/"), timeout=30)
    try:
        cursor, as_of = None, None
        for _ in range(50):
            params = {"limit": 500, **({"changed_since": since} if since else {}), **({"cursor": cursor} if cursor else {})}
            try:
                r = http.get("/marketing/v1/email-contacts", params=params,
                             headers={"Authorization": f"Bearer {s.erp_email_api_key}"})
            except httpx.HTTPError as e:
                raise BusinessError("ERP_DOWN", f"Không gọi được app quản lý ({type(e).__name__}).", status=502)
            if r.status_code != 200:
                msg = {401: "Khóa ERP_EMAIL_API_KEY sai hoặc đã thu hồi.", 403: "App quản lý từ chối khóa email "
                       "(sai phạm vi hoặc gọi từ ngoài Z2).", 423: "Giám đốc đang tạm dừng khóa email bên app quản lý."}
                raise BusinessError("ERP_REFUSED", msg.get(r.status_code, f"App quản lý trả lỗi {r.status_code}."), status=502)
            data = r.json()
            as_of = as_of or data.get("as_of")
            for item in data.get("items") or []:
                k = _apply_erp(session, client, item)
                if k:
                    out[k] += 1
                session.flush()
            cursor = data.get("next_cursor")
            if not cursor:
                break
        if as_of:  # lùi 5 phút cho giao dịch dài (giống đồng bộ đơn)
            st.value = {"since": (datetime.fromisoformat(as_of) - timedelta(minutes=5)).isoformat()}
        if conn is not None:
            conn.erp_synced_at, conn.erp_error = _now(), ""
        session.commit()
    except BusinessError as e:
        session.rollback()
        if conn is not None:
            conn.erp_error = e.message
            session.commit()
        raise
    finally:
        if owns:
            http.close()
    return out


# ---------- Từ chối nhận / email lỗi ----------

def _confirm_html(client: Client, at: datetime) -> str:
    t = at.astimezone(VN).strftime("%H:%M ngày %d/%m/%Y")
    return (f"<p>Chào anh/chị,</p><p>{html.escape(client.name)} đã nhận yêu cầu từ chối nhận thư quảng cáo của anh/chị "
            f"lúc {t} và đã ngừng gửi thư quảng cáo tới địa chỉ này từ lúc {t}.</p>"
            f"<p>Thư này chỉ để xác nhận, không chứa quảng cáo. Anh/chị không cần trả lời.</p>"
            f"<p>{html.escape(client.name)}</p>")


def send_confirmation(session: Session, conn: EmailConnection, c: EmailContact, http: httpx.Client | None = None) -> bool:
    if c.confirm_sent_at is not None or c.consent != "HUY_NHAN" or get_settings().is_staging:
        return False
    client = session.get(Client, c.client_id)
    at = c.opt_out_at or _now()
    api_for(conn, http).do("POST", "/smtp/email", json={
        "sender": {"name": conn.sender_name, "email": conn.sender_email}, "to": [{"email": c.email}],
        "subject": f"Xác nhận ngừng gửi thư quảng cáo của {client.name}"[:200], "htmlContent": _confirm_html(client, at),
        "tags": ["dvseo-xac-nhan-tu-choi"]})
    c.confirm_sent_at = _now()
    return True


def _parse_time(raw) -> datetime | None:
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=VN)


def opt_out(session: Session, client_id: int, email: str, kind: str, at: datetime | None = None) -> EmailContact | None:
    """kind: unsubscribe / spam → HUY_NHAN; hard_bounce → LOI. Không có trong danh bạ thì bỏ qua."""
    email = normalize_email(email)
    c = session.scalar(select(EmailContact).where(EmailContact.client_id == client_id, EmailContact.email == email))
    if c is None:
        return None
    new = "LOI" if kind in ("hard_bounce", "hardBounce", "LOI") else "HUY_NHAN"
    if c.consent == new or c.consent == "HUY_NHAN":
        return c
    c.consent, c.opt_out_at = new, at or _now()
    c.consent_by, c.consent_way = ("Brevo: email lỗi" if new == "LOI" else "Khách bấm từ chối trong thư"), ""
    audit.log(session, None, "email.opt_out", client_id, contact=c.id, kind=kind)
    return c


def handle_webhook(session: Session, secret: str, payload, http: httpx.Client | None = None) -> int:
    if not secret or len(secret) < 20:
        raise BusinessError("NOT_FOUND", "Không có.", status=404)
    conn = session.scalar(select(EmailConnection).where(EmailConnection.webhook_secret == secret))
    if conn is None or not secrets.compare_digest(conn.webhook_secret, secret):
        raise BusinessError("NOT_FOUND", "Không có.", status=404)
    items = payload if isinstance(payload, list) else [payload]
    n = 0
    for p in items:
        if not isinstance(p, dict):
            continue
        ev = str(p.get("event", ""))
        if ev not in ("unsubscribe", "unsubscribed", "spam", "hard_bounce", "hardBounce"):
            continue
        c = opt_out(session, conn.client_id, str(p.get("email", "")), ev, _parse_time(p.get("date_event")))
        if c is not None:
            n += 1
            session.commit()
            try:
                send_confirmation(session, conn, c, http)
                session.commit()
            except BusinessError:
                session.rollback()  # lượt mỗi giờ gửi lại
    return n


def sync_blocklist(session: Session, conn: EmailConnection, http: httpx.Client | None = None) -> int:
    """Phòng khi webhook trượt: đọc các liên hệ Brevo đổi từ lần trước, địa chỉ bị chặn thì ghi Đã bấm từ chối."""
    api = api_for(conn, http)
    since = conn.blocklist_synced_at or (_now() - timedelta(days=60))
    started, n, offset = _now(), 0, 0
    for _ in range(20):
        data = api.do("GET", "/contacts", params={"limit": 1000, "offset": offset,
                                                   "modifiedSince": since.astimezone(timezone.utc).strftime(
                                                       "%Y-%m-%dT%H:%M:%S.000Z")})
        rows = data.get("contacts") or []
        for r in rows:
            if isinstance(r, dict) and r.get("emailBlacklisted"):
                if opt_out(session, conn.client_id, str(r.get("email", "")), "unsubscribe",
                           _parse_time(r.get("modifiedAt"))) is not None:
                    n += 1
        offset += len(rows)
        if len(rows) < 1000:
            break
    conn.blocklist_synced_at = started - timedelta(minutes=5)
    session.commit()
    return n


# ---------- Thư (chiến dịch email) ----------

def campaign(session: Session, client_id: int, campaign_id: int) -> EmailCampaign:
    c = session.get(EmailCampaign, campaign_id)
    if c is None or c.client_id != client_id:
        raise BusinessError("NOT_FOUND", "Không thấy thư này.", status=404)
    return c


def list_campaigns(session: Session, user: User, client_id: int) -> list[EmailCampaign]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(EmailCampaign).where(EmailCampaign.client_id == client.id)
                                .order_by(EmailCampaign.id.desc())))


def save_campaign(session: Session, user: User, client_id: int, campaign_id: int | None, form: dict) -> EmailCampaign:
    client = get_client(session, user, client_id)
    if campaign_id:
        c = campaign(session, client.id, campaign_id)
        if c.status not in ("NHAP", "CHO_DUYET"):
            raise BusinessError("LOCKED", "Thư đã gửi / đã hẹn gửi thì không sửa được. Tạo thư mới.", status=400)
    else:
        c = EmailCampaign(client_id=client.id, created_by=user.full_name[:120])
        session.add(c)
    subject = (form.get("subject") or "").strip()
    if subject.upper().startswith("[QC]"):
        subject = subject[4:].strip()
    url = (form.get("button_url") or "").strip()
    if url and not url.startswith(("https://", "http://")):
        raise BusinessError("BAD_URL", "Link nút phải bắt đầu bằng https://", status=400)
    c.title = ((form.get("title") or "").strip() or subject or "Thư mới")[:200]
    c.subject, c.preheader = subject[:190], (form.get("preheader") or "").strip()[:200]
    c.body_md = (form.get("body_md") or "").strip()
    c.button_text, c.button_url = (form.get("button_text") or "").strip()[:60], url[:500]
    if c.status == "CHO_DUYET":  # sửa sau khi gửi duyệt: về nháp, gửi duyệt lại
        c.status = "NHAP"
    session.flush()
    audit.log(session, user.id, "email.campaign_save", client.id, campaign=c.id)
    session.commit()
    return c


def _need_content(c: EmailCampaign) -> None:
    if not c.subject or not c.body_md:
        raise BusinessError("EMPTY", "Thư cần có tiêu đề và nội dung.", status=400)
    if bool(c.button_text) != bool(c.button_url):
        raise BusinessError("BUTTON", "Nút bấm cần cả chữ trên nút và link.", status=400)


def submit(session: Session, user: User, client_id: int, campaign_id: int) -> EmailCampaign:
    client = get_client(session, user, client_id)
    c = campaign(session, client.id, campaign_id)
    if c.status != "NHAP":
        raise BusinessError("STATE", "Chỉ thư nháp mới gửi duyệt được.", status=400)
    _need_content(c)
    c.status, c.note = "CHO_DUYET", ""
    audit.log(session, user.id, "email.campaign_submit", client.id, campaign=c.id)
    outbox.add(session, "EMAIL", {"loi": f"Thư email \"{c.title[:80]}\" chờ anh duyệt: "
                                         f"{get_settings().public_url.rstrip('/')}/khach-hang/{client.id}/email/thu/{c.id}"},
               client_id=client.id, dedupe_key=f"email-duyet-{c.id}-{int(_now().timestamp()) // 3600}")
    session.commit()
    return c


def back_to_draft(session: Session, user: User, client_id: int, campaign_id: int, note: str) -> EmailCampaign:
    client = get_client(session, user, client_id)
    _owner(user)
    c = campaign(session, client.id, campaign_id)
    if c.status not in ("CHO_DUYET", "LOI"):
        raise BusinessError("STATE", "Chỉ thư đang chờ duyệt / gửi lỗi mới trả về được.", status=400)
    c.status, c.note = "NHAP", note.strip()[:1000]
    audit.log(session, user.id, "email.campaign_back", client.id, campaign=c.id)
    session.commit()
    return c


def cancel(session: Session, user: User, client_id: int, campaign_id: int) -> EmailCampaign:
    client = get_client(session, user, client_id)
    c = campaign(session, client.id, campaign_id)
    if c.status not in ("NHAP", "CHO_DUYET", "LOI"):
        raise BusinessError("STATE", "Thư đã gửi / đã hẹn gửi thì hủy ở Brevo › Campaigns.", status=400)
    c.status = "HUY"
    audit.log(session, user.id, "email.campaign_cancel", client.id, campaign=c.id)
    session.commit()
    return c


def recipients(session: Session, client_id: int, now: datetime | None = None) -> list[EmailContact]:
    """Người nhận: đã đồng ý, còn dùng, không nhận thư nào của app trong 24 giờ qua."""
    now = now or _now()
    return list(session.scalars(select(EmailContact).where(
        EmailContact.client_id == client_id, EmailContact.consent == "DONG_Y", EmailContact.active.is_(True),
        or_(EmailContact.last_sent_at.is_(None), EmailContact.last_sent_at <= now - GAP)).order_by(EmailContact.id)))


def sent_today(session: Session, client_id: int, now: datetime | None = None) -> int:
    now = (now or _now()).astimezone(VN)
    start = datetime.combine(now.date(), time(0), tzinfo=VN)
    return session.scalar(select(func.coalesce(func.sum(EmailCampaign.recipients), 0)).where(
        EmailCampaign.client_id == client_id, EmailCampaign.status.in_(("DA_GUI", "DA_LEN_LICH")),
        EmailCampaign.sent_at >= start)) or 0


def send_slot(now: datetime | None = None) -> datetime | None:
    """None = gửi ngay (trong 8:00–20:00 giờ VN); ngoài giờ thì hẹn 8:00 gần nhất."""
    local = (now or _now()).astimezone(VN)
    if SEND_FROM <= local.time() < SEND_TO:
        return None
    day = local.date() if local.time() < SEND_FROM else local.date() + timedelta(days=1)
    return datetime.combine(day, SEND_FROM, tzinfo=VN)


def footer_html(client: Client, conn: EmailConnection | None) -> str:
    bits = [html.escape(client.name)]
    if client.address:
        bits.append("Địa chỉ: " + html.escape(client.address))
    if client.phone:
        bits.append("Điện thoại: " + html.escape(client.phone))
    email = (conn.reply_to or conn.sender_email) if conn else client.email
    if email:
        bits.append("Email: " + html.escape(email))
    if client.website:
        bits.append("Web: " + html.escape(client.website))
    return ('<p style="font-size:12px;color:#666;line-height:1.5;margin:0 0 8px">' + "<br>".join(bits) + "</p>"
            '<p style="font-size:12px;color:#666;line-height:1.5;margin:0">Anh/chị nhận thư này vì đã đồng ý nhận tin từ '
            f'{html.escape(client.name)}. Anh/chị có quyền từ chối nhận mọi thư quảng cáo của chúng tôi: '
            '<a href="{{ unsubscribe }}" style="color:#666">Từ chối nhận thư</a>.</p>')


def render_html(client: Client, conn: EmailConnection | None, c: EmailCampaign) -> str:
    color = (client.brand.colors[0] if client.brand and client.brand.colors else "#E31B23")
    color = color if re.fullmatch(r"#[0-9A-Fa-f]{6}", color or "") else "#E31B23"
    body = markdown.to_html(c.body_md)
    button = ""
    if c.button_text and c.button_url:
        button = (f'<p style="text-align:center;margin:24px 0"><a href="{html.escape(c.button_url, quote=True)}" '
                  f'style="background:{color};color:#fff;text-decoration:none;padding:12px 24px;border-radius:6px;'
                  f'display:inline-block;font-weight:bold">{html.escape(c.button_text)}</a></p>')
    pre = (f'<div style="display:none;max-height:0;overflow:hidden">{html.escape(c.preheader)}</div>'
           if c.preheader else "")
    return ('<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            '<body style="margin:0;background:#f4f4f4;font-family:Arial,Helvetica,sans-serif">' + pre +
            '<div style="max-width:600px;margin:0 auto;background:#fff">'
            f'<div style="background:{color};color:#fff;padding:16px 20px;font-size:18px;font-weight:bold">'
            f'{html.escape(client.name)}</div>'
            f'<div style="padding:20px;font-size:15px;line-height:1.6;color:#222">{body}{button}</div>'
            f'<div style="padding:16px 20px;border-top:1px solid #eee">{footer_html(client, conn)}</div>'
            '</div></body></html>')


def approve_and_send(session: Session, user: User, client_id: int, campaign_id: int,
                     http: httpx.Client | None = None, now: datetime | None = None) -> EmailCampaign:
    client = get_client(session, user, client_id)
    _owner(user)
    c = campaign(session, client.id, campaign_id)
    if c.status != "CHO_DUYET":
        raise BusinessError("STATE", "Chỉ thư đang chờ duyệt mới gửi được (nháp thì bấm Gửi duyệt trước).", status=400)
    _need_content(c)
    if get_settings().is_staging:
        raise BusinessError("STAGING", "Bản thử không gửi thư thật.", status=400)
    conn = connection(session, client.id)
    if not ready(conn):
        raise BusinessError("NOT_READY", "Kết nối Brevo chưa sẵn sàng (xem mục Kết nối Brevo).", status=400)
    now = now or _now()
    people = recipients(session, client.id, now)
    if not people:
        raise BusinessError("NO_RECIPIENTS", "Chưa có ai đồng ý nhận tin (hoặc mọi người vừa nhận thư trong 24 giờ qua).",
                            status=400)
    left = conn.daily_limit - sent_today(session, client.id, now)
    if len(people) > left:
        raise BusinessError("OVER_LIMIT", f"Thư này gửi {len(people)} người nhưng hôm nay chỉ còn {max(left, 0)} lượt "
                                          f"(trần {conn.daily_limit} thư/ngày của Brevo). Gửi vào ngày mai.", status=400)
    api = api_for(conn, http)
    try:
        if c.brevo_list_id is None:
            c.brevo_list_id = int(api.do("POST", "/contacts/lists", json={
                "name": f"DVSEO thư #{c.id} {now.astimezone(VN):%d/%m %H:%M}", "folderId": conn.folder_id}).get("id"))
            session.commit()
        for p in people:
            api.do("POST", "/contacts", json={"email": p.email, "listIds": [c.brevo_list_id], "updateEnabled": True})
        slot = send_slot(now)
        body = {"name": f"DVSEO #{c.id} · {c.title}"[:200], "subject": QC + c.subject,
                "sender": {"name": conn.sender_name, "email": conn.sender_email},
                "htmlContent": render_html(client, conn, c), "recipients": {"listIds": [c.brevo_list_id]},
                "tag": "dvseo", **({"replyTo": conn.reply_to} if conn.reply_to else {}),
                **({"previewText": c.preheader} if c.preheader else {}),
                **({"scheduledAt": slot.isoformat()} if slot else {})}
        if c.brevo_campaign_id is None:
            c.brevo_campaign_id = int(api.do("POST", "/emailCampaigns", json=body).get("id"))
            session.commit()
        if slot is None:
            api.do("POST", f"/emailCampaigns/{c.brevo_campaign_id}/sendNow")
    except BrevoError as e:
        c.note = e.message
        session.commit()
        raise
    c.status = "DA_GUI" if slot is None else "DA_LEN_LICH"
    c.scheduled_at, c.sent_at, c.recipients = slot, now, len(people)
    c.approved_by, c.note = user.full_name[:120], ""
    for p in people:
        p.last_sent_at = slot or now
    audit.log(session, user.id, "email.campaign_send", client.id, campaign=c.id, recipients=len(people),
              scheduled=slot.isoformat() if slot else "")
    session.commit()
    return c


STAT_KEYS = ("sent", "delivered", "uniqueViews", "uniqueClicks", "unsubscriptions", "hardBounces", "softBounces",
             "complaints")


def refresh_stats(session: Session, conn: EmailConnection, c: EmailCampaign, http: httpx.Client | None = None) -> dict:
    data = api_for(conn, http).do("GET", f"/emailCampaigns/{c.brevo_campaign_id}", params={"statistics": "globalStats"})
    g = ((data.get("statistics") or {}).get("globalStats") or {})
    c.stats = {k: int(g.get(k) or 0) for k in STAT_KEYS}
    c.stats_at = _now()
    if c.status == "DA_LEN_LICH" and str(data.get("status", "")) == "sent":
        c.status = "DA_GUI"
    session.commit()
    return c.stats


def rates(c: EmailCampaign) -> dict:
    s = c.stats or {}
    base = s.get("delivered") or 0
    pct = (lambda v: round(100 * v / base, 1) if base else None)
    return {"mo": pct(s.get("uniqueViews") or 0), "bam": pct(s.get("uniqueClicks") or 0)}


def hourly(session: Session, http: httpx.Client | None = None, erp_http: httpx.Client | None = None) -> dict:
    """Lượt mỗi giờ (n8n /dong-bo-erp): lấy email khách từ app quản lý, đối chiếu danh sách chặn, gửi thư xác nhận từ
    chối còn sót, cập nhật số mở/bấm. Lỗi một phần không chặn phần khác."""
    out = {"erp": None, "chan": 0, "xac_nhan": 0, "so_lieu": 0}
    try:
        out["erp"] = sync_erp(session, erp_http)
    except BusinessError as e:
        out["erp"] = {"loi": e.message}
    if get_settings().is_staging:
        return out
    now = _now()
    for conn in session.scalars(select(EmailConnection).where(EmailConnection.api_key_enc != "")).all():
        try:
            out["chan"] += sync_blocklist(session, conn, http)
            for ct in session.scalars(select(EmailContact).where(
                    EmailContact.client_id == conn.client_id, EmailContact.consent == "HUY_NHAN",
                    EmailContact.confirm_sent_at.is_(None))).all():
                out["xac_nhan"] += send_confirmation(session, conn, ct, http)
                session.commit()
            for c in session.scalars(select(EmailCampaign).where(
                    EmailCampaign.client_id == conn.client_id, EmailCampaign.brevo_campaign_id.isnot(None),
                    EmailCampaign.status.in_(("DA_GUI", "DA_LEN_LICH")),
                    EmailCampaign.sent_at >= now - timedelta(days=STATS_DAYS))).all():
                if c.stats_at is None or now - c.stats_at >= STATS_EVERY:
                    refresh_stats(session, conn, c, http)
                    out["so_lieu"] += 1
        except BusinessError as e:
            session.rollback()
            conn.error = e.message
            if isinstance(e, BrevoError) and e.kind in ("KEY", "IP"):
                conn.status = "LOI"
                outbox.add(session, "EMAIL", {"loi": f"Kết nối Brevo lỗi: {e.message[:300]}"}, client_id=conn.client_id,
                           dedupe_key=f"email-loi-{conn.client_id}-{now.astimezone(VN):%Y%m%d}")
            session.commit()
    return out
