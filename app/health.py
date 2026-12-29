"""Trang Sức khỏe kết nối (Marketing 2.0 Đợt 4, 29/12/2026): mọi kết nối và lượt chạy định kỳ ở một chỗ, cái nào hỏng
thì hiện đỏ kèm chỗ sửa. Chỉ đọc trạng thái đã lưu trong app, không gọi ra ngoài, không hiện khóa hay mật khẩu."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import publish_flow, scheduler
from .models import Client, User, WebConnection


@dataclass
class Check:
    name: str
    state: str          # ok / off (chưa nối, không bắt buộc) / bad (hỏng, cần sửa)
    note: str = ""
    url: str = ""


@dataclass
class ClientHealth:
    client: Client
    checks: list[Check] = field(default_factory=list)


@dataclass
class Health:
    system: list[Check]
    jobs: list[scheduler.Row]
    flow: list[publish_flow.Row]
    clients: list[ClientHealth]
    scheduler_on: bool
    scheduler_why: str
    bad: int


def _system(session: Session, now: datetime) -> list[Check]:
    from . import dashboard, google_api, one_work, zalo
    from .config import get_settings
    s = get_settings()
    out = []
    bot = zalo.enabled(session)
    chat = bool(zalo.owner_chat(session)) if bot else False
    out.append(Check("Zalo nhắc việc", "ok" if bot and chat else "bad",
                     "App tự nhắn anh qua bot Zalo." if bot and chat else
                     "Chưa đủ token bot và mã chat của Chủ: app không tự nhắn được, tự đăng cũng không chạy.", "/tai-khoan"))
    out.append(Check("Cổng n8n", "ok" if s.n8n_key else "off",
                     "Đã có khóa cho n8n gọi vào." if s.n8n_key else "Chưa đặt khóa n8n; app vẫn tự chạy lượt định kỳ."))
    out.append(Check("App quản lý (đơn, sản phẩm, tồn)", "ok" if s.erp_api_key else "bad",
                     "Đã có khóa đọc app quản lý." if s.erp_api_key else "Thiếu khóa ERP_API_KEY: không đọc được đơn và sản phẩm."))
    out.append(Check("ONE (kế hoạch và việc giao)", "ok" if one_work.enabled() else "off",
                     "Đã nối ONE." if one_work.enabled() else "Chưa nối ONE."))
    key = google_api.load_key(session) is not None
    out.append(Check("Khóa Google (Search Console, GA4)", "ok" if key else "bad",
                     "Đã có khóa tài khoản dịch vụ." if key else "Chưa có khóa: không có số Google.", "/cai-dat/google"))
    for m in dashboard.machines(session, now):
        out.append(Check(f"Máy AI {m.name}", "bad" if m.late else "ok",
                         (f"Không hỏi việc từ lâu, còn {m.queued} việc chờ." if m.late else
                          f"Đang hoạt động, {m.queued} việc chờ, {m.running} việc đang làm.")))
    return out


def _client(session: Session, c: Client) -> ClientHealth:
    from . import facebook, google_business
    from . import video_tiktok as tt
    from . import video_youtube as yt
    from . import video_zalo as vzl
    base = f"/khach-hang/{c.id}"
    web = session.get(WebConnection, c.id)
    rows = [Check("Web (WordPress)", "ok" if web else "bad",
                  f"Đã nối {web.wp_url}." if web else "Chưa nối: không đăng thẳng lên web được.", f"{base}/ket-noi"),
            Check("Search Console", "ok" if c.gsc_site else "off", "" if c.gsc_site else "Chưa điền.", f"{base}/bao-cao"),
            Check("GA4", "ok" if c.ga4_property else "off", "" if c.ga4_property else "Chưa điền.", f"{base}/bao-cao")]
    for name, tail, conn, ok in (
            ("Facebook Page", "/facebook", facebook.connection(session, c.id), None),
            ("Google Business", "/google-business", google_business.connection(session, c.id),
             google_business.ready(session, c.id) is not None),
            ("Zalo OA", "/zalo-oa", vzl.connection(session, c.id), None),
            ("YouTube", "/youtube", yt.connection(session, c.id), None),
            ("TikTok", "/tiktok", tt.connection(session, c.id), None)):
        if ok is None:
            ok = {"Facebook Page": facebook.ready, "Zalo OA": vzl.ready, "YouTube": yt.ready, "TikTok": tt.ready}[name](conn)
        if conn is None:
            rows.append(Check(name, "off", "Chưa nối.", base + tail))
        elif ok:
            rows.append(Check(name, "ok", "", base + tail))
        else:   # đã từng nối mà nay không sẵn sàng: token hỏng / hết hạn, phải Kết nối lại
            rows.append(Check(name, "bad", "Đã nối nhưng đang không dùng được: mở trang bấm Kết nối lại.", base + tail))
    return ClientHealth(c, rows)


def build(session: Session, user: User, now: datetime | None = None) -> Health:
    from .clients import _visible as visible
    now = now or datetime.now(timezone.utc)
    clients = [c for c in session.scalars(visible(user).where(Client.status == "ACTIVE").order_by(Client.code))]
    system = _system(session, now)
    per = [_client(session, c) for c in clients]
    jobs, flow = scheduler.status(session, now), publish_flow.status(session)
    bad = (sum(1 for x in system if x.state == "bad") + sum(1 for h in per for x in h.checks if x.state == "bad")
           + sum(1 for j in jobs if j.late or (j.at and not j.ok)) + sum(1 for r in flow if r.at and not r.ok))
    why = scheduler.can_run(session)
    return Health(system, jobs, flow, per, scheduler.enabled(session), why, bad)
