"""Cổng cho n8n trên Z2 (Đợt 2 rút gọn quy trình): lấy tóm tắt việc đang chờ người làm để nhắn Zalo lúc 8:00 và 16:00.

Chỉ đọc. n8n KHÔNG có quyền duyệt hay đăng bài: tin nhắn chỉ dẫn link về app, người bấm Duyệt trong app.
Xác thực bằng khóa riêng SEO_N8N_KEY (khác khóa máy viết), trống thì cổng tắt.
"""
import hmac
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import dashboard
from .config import get_settings
from .db import get_session
from .errors import BusinessError
from . import planner, scheduler, team
from .models import TEAM_ROLES, Client, ContentItem, User
from .web_publish import today_vn
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

VN = ZoneInfo("Asia/Ho_Chi_Minh")

router = APIRouter(prefix="/n8n", tags=["n8n"])

MAX_LINES = 5          # mỗi nhóm việc liệt kê tối đa chừng này bài, còn lại ghi "và N bài khác"
OLD_HOURS = 24         # bài chờ duyệt quá chừng này giờ thì ghi chú "chờ hơn 1 ngày"


def n8n_key(authorization: str = Header(default="")) -> None:
    settings = get_settings()
    if settings.is_staging:
        # Bản thử không cho n8n lấy việc, để không có tin Zalo nào gửi đi từ dữ liệu thử.
        raise BusinessError("STAGING_LOCKED", "Bản thử tắt cổng n8n.", status=404)
    key = settings.n8n_key
    if not key:
        raise BusinessError("DISABLED", "Chưa bật cổng n8n (thiếu SEO_N8N_KEY).", status=404)
    given = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), key.encode()):
        raise BusinessError("UNAUTHENTICATED", "Sai khóa n8n.", status=401)


def _lines(base: str, title: str, items: list[ContentItem], now: datetime, mark_old: bool = False) -> list[str]:
    if not items:
        return []
    out = [f"{title} ({len(items)}):"]
    for i in items[:MAX_LINES]:
        old = mark_old and i.updated_at and now - i.updated_at > timedelta(hours=OLD_HOURS)
        out.append(f"- {i.client.code} · {i.title}{' (chờ hơn 1 ngày)' if old else ''}: {base}/bai/{i.id}")
    if len(items) > MAX_LINES:
        out.append(f"- và {len(items) - MAX_LINES} bài khác")
    return out


def images_waiting(session: Session, owner: User) -> list:
    from .studio_auto import waiting_review
    return waiting_review(session, owner)


def _image_lines(base: str, session: Session, owner: User) -> list[str]:
    """Phiếu Xưởng ảnh máy đã làm xong, chờ anh xem và bấm duyệt."""
    rows = images_waiting(session, owner)
    if not rows:
        return []
    out = [f"Ảnh chờ anh duyệt ({len(rows)}):"]
    for p in rows[:MAX_LINES]:
        out.append(f"- {p.client.code} · {p.headline or p.source_title}: {base}/xuong-anh/{p.id}")
    if len(rows) > MAX_LINES:
        out.append(f"- và {len(rows) - MAX_LINES} ảnh khác: {base}/xuong-anh?trang_thai=DRAFT")
    return out


def _auto_lines(base: str, ar) -> list[str]:
    from . import autopublish_switch as sw
    out = []
    if ar.stopped:
        out.append(f"Tự đăng đang DỪNG: {ar.stopped} Bật lại ở {base}/dieu-hanh")
    if ar.published:
        out.append(f"Đội AI đã tự đăng ({len(ar.published)}):")
        out += [f"- {t.client.code} · {team.short_kind(t)}{t.title}{_live(t)}{_link(base, t)}" for t in ar.published[:MAX_LINES]]
        out.append(f"Không ổn thì bấm Gỡ (trong {team.UNDO_DAYS} ngày) ở trang Đội AI: {base}/doi-ai")
    if ar.upcoming:
        out.append(f"Đội AI sẽ tự đăng nếu anh không bấm Hoãn ({len(ar.upcoming)}):")
        for t, at in ar.upcoming[:MAX_LINES]:
            out.append(f"- {t.client.code} · {team.short_kind(t)}{t.title}, sau {at.astimezone(VN):%H:%M %d/%m}{_live(t)}: "
                       f"{base}/doi-ai?khach={t.client_id}#phieu-{t.id}")
            out.append(f"  Hoãn việc này: {sw.hold_link(base, t.id)}")
        if len(ar.upcoming) > MAX_LINES:
            out.append(f"- và {len(ar.upcoming) - MAX_LINES} việc khác (hoãn ở): {base}/dieu-hanh")
    if ar.spec_blocked:
        out.append(f"Bài sản phẩm chờ anh duyệt vì thông số lệch web ({len(ar.spec_blocked)}):")
        out += [f"- {t.client.code} · {t.title}: {why.split(': ', 1)[-1]}{_link(base, t)}"
                for t, why in ar.spec_blocked[:MAX_LINES]]
    if ar.capped:
        out.append(f"{len(ar.capped)} việc đến hạn nhưng hôm nay đã đủ số bài tự đăng, để sang ngày sau.")
    if ar.failed:
        out.append(f"Đội AI tự đăng không được ({len(ar.failed)}), anh xem: {base}/doi-ai")
    if (ar.upcoming or ar.published) and not ar.stopped:
        out.append(f"Dừng hết tự đăng: {sw.stop_link(base)}")
    return out


def _live(t) -> str:
    text = team.goes_live(t)
    return f" ({text})" if text else ""


def _auto_waiting_lines(session: Session, base: str) -> list[str]:
    """Có khách bật tự đăng mà app chưa tự nhắn Zalo được cho Chủ: không báo, không đăng gì, chỉ nhắc cài."""
    on = [c for c in session.scalars(select(Client).where(Client.team_on, Client.status == "ACTIVE",
                                                         Client.package == "NOI_BO")) if team.auto(c)["tu_dang"]]
    if not on:
        return []
    return [f"Tự đăng đang chờ: app chưa tự nhắn Zalo được cho anh (thiếu token bot hoặc mã chat của anh), nên chưa "
            f"báo trước và chưa đăng gì. Cài ở {base}/tai-khoan"]


def _link(base: str, t) -> str:
    path = team.link(t)
    return f": {base}{path}" if path else ""


def _owner(session: Session) -> User | None:
    """n8n làm việc dưới tên tài khoản Chủ đầu tiên (thấy mọi khách)."""
    return session.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id))


def approver_messages(session: Session, base: str, now: datetime | None = None) -> list[dict]:
    """Tin nhắc riêng cho từng Người duyệt có mã chat Zalo: chỉ những bài người đó tự duyệt được (khách được giao, không
    dính giá / bảo hành / thông số). Trả [{user_id, ten, chat_id, tin, bai: [id]}]."""
    from . import permissions
    now = now or datetime.now(timezone.utc)
    out = []
    for u in session.scalars(select(User).where(User.role == "approver", User.active, User.zalo_chat_id != "")
                             .order_by(User.id)):
        t = dashboard.build(session, u, base, today=today_vn(), now=now)
        mine = [i for i in t.to_review if permissions.can_approve(session, u, f"content:{i.id}")]
        blocks = [b for b in (_lines(base, "Chờ bạn duyệt", mine, now, mark_old=True),
                              _lines(base, "Khách yêu cầu sửa", t.changes, now)) if b]
        if not blocks:
            continue
        n = len(mine) + len(t.changes)
        text = "\n\n".join([f"Marketing: {n} việc chờ {u.full_name}"] + ["\n".join(b) for b in blocks]
                           + [f"Duyệt nhanh: {base}/dieu-hanh"])
        out.append({"user_id": u.id, "ten": u.full_name, "chat_id": u.zalo_chat_id, "tin": text[:1900],
                    "bai": [i.id for i in mine]})
    return out


def summary(session: Session, base: str, now: datetime | None = None, handed: dict[int, str] | None = None,
            allow_auto: bool = True) -> dict:
    """Việc chờ người làm của mọi khách (nhìn như tài khoản Chủ), kèm tin Zalo soạn sẵn. Không có việc thì tin rỗng.
    `handed` = {id bài: tên Người duyệt đã được nhắn}: các bài này không liệt kê lại cho Chủ, chỉ ghi một dòng tổng.
    `allow_auto` = False khi app chưa tự nhắn Zalo được: không chạy tự đăng (không báo, không đăng).
    Khóa "_moi_bao" = phiếu lượt này mới ghi "đã báo"; người gọi xóa mốc đó nếu Zalo không gửi được."""
    now = now or datetime.now(timezone.utc)
    handed = handed or {}
    owner = _owner(session)
    if owner is None:
        return {"so_viec": 0, "co_tin": False, "tin": ""}
    # đăng việc đã báo trước và đến hạn, báo trước việc sắp đến hạn
    ar = team.autopublish(session, owner, now) if allow_auto else None
    t = dashboard.build(session, owner, base, today=today_vn(), now=now)
    given = [i for i in t.to_review if i.id in handed]
    blocks = [
        _lines(base, "Chờ anh duyệt", [i for i in t.to_review if i.id not in handed], now, mark_old=True),
        _lines(base, "Khách yêu cầu sửa", t.changes, now),
        _lines(base, "Đã duyệt, chưa lên web", t.to_publish, now),
        _lines(base, "Có thể trùng, máy chưa viết", t.dup_held, now),
        _lines(base, "Máy viết bị lỗi", t.ai_failed, now),
        _lines(base, "Quá ngày đăng mà chưa duyệt xong", t.overdue, now),
        _image_lines(base, session, owner),
        _auto_lines(base, ar) if ar is not None else _auto_waiting_lines(session, base),
    ]
    extra = []
    if given:
        names = ", ".join(dict.fromkeys(handed[i.id] for i in given))
        extra.append(f"- {len(given)} bài đã nhắn Người duyệt lo ({names})")
    if t.to_send:
        extra.append(f"- {len(t.to_send)} bài nhóm đã duyệt, chờ gửi khách")
    if t.remind_count:
        extra.append(f"- {t.remind_count} bài khách chưa duyệt quá {dashboard.REMIND_AFTER_DAYS} ngày (có tin nhắc soạn sẵn)")
    if t.image_failed:
        extra.append(f"- {len(t.image_failed)} việc vẽ ảnh bị lỗi")
    late = [m.name for m in t.machines if m.late]
    if late:
        extra.append(f"- Máy {', '.join(late)} trên Z2 không hỏi việc quá {dashboard.WORKER_LATE_MINUTES} phút")
    team_ids = [c.id for c in session.scalars(select(Client).where(Client.team_on))]
    team.refresh(session, team_ids)
    tc = team.counts(session, team_ids, today_vn())
    if any(tc.values()):
        parts = [f"{n} {label}" for n, label in ((tc["CHO_DUYET"], "việc chờ duyệt"), (tc["LOI"], "việc lỗi"),
                                                 (tc["TRE"], "việc trễ hạn")) if n]
        extra.append(f"- Đội AI: {', '.join(parts)}: {base}/doi-ai")
    if t.reports_due:
        extra.append(f"- {len(t.reports_due)} khách chưa được gửi báo cáo tháng trước")
    if extra:
        blocks.append(["Việc khác:"] + extra)
    blocks = [b for b in blocks if b]
    from . import don_dep
    monday = don_dep.monday_line(session, owner, base, now)  # sáng Thứ 2: mời anh mở màn Dọn 15 phút (11/12/2026)
    if not blocks and not monday:
        return {"so_viec": 0, "co_tin": False, "tin": ""}
    total = t.total + len(images_waiting(session, owner)) + (len(ar.upcoming) if ar else 0)
    head = f"Marketing: {total} việc đang chờ"
    if monday:
        head = monday + ("\n\n" + head if blocks else "")
    text = "\n\n".join([head] + ["\n".join(b) for b in blocks] + [f"Mở app: {base}/"])
    return {"so_viec": total, "co_tin": True, "tin": text[:1900], "_moi_bao": ar.newly_notified if ar else []}


@router.get("/viec-cho", dependencies=[Depends(n8n_key)])
def waiting_route(session: Session = Depends(get_session)):
    """n8n gọi: chạy qua bộ hẹn giờ để ghi sổ; app vừa chạy bù lượt này thì trả "đã chạy", không chạy lần hai."""
    return scheduler.run("viec_cho", session, "n8n")


def waiting(session: Session = Depends(get_session)):
    return notify(session, get_settings().public_url.rstrip("/"))


def refresh_gsc(session: Session, now: datetime | None = None) -> list[str]:
    """Quét lại Search Console mỗi ngày (n8n gọi /viec-cho lúc 8:00 và 16:00): khách nào quét đã quá 20 giờ thì quét,
    để điểm SEO và thứ tự bài cần sửa theo số liệu Google mới. Chỉ đọc Google, không tốn tiền; lỗi không chặn tin nhắn."""
    from . import opportunities
    now = now or datetime.now(timezone.utc)
    done = []
    for c in session.scalars(select(Client).where(Client.status == "ACTIVE", Client.gsc_site != "").order_by(Client.code)):
        if c.gsc_scanned_at and now - c.gsc_scanned_at < timedelta(hours=team.RESCAN_HOURS):
            continue
        try:
            opportunities.scan(session, c)
            done.append(c.code)
        except Exception:  # noqa: BLE001 - quét lỗi bất ngờ không được làm mất tin Zalo
            session.rollback()
            log.exception("Quét Search Console tự động lỗi: %s", c.code)
    return done


def notify(session: Session, base: str, now: datetime | None = None, http=None) -> dict:
    """Đã cài Zalo trong app: nhắn từng Người duyệt việc của họ, rồi nhắn Chủ phần còn lại; n8n khỏi nhắn.
    Chưa cài: trả tin cho n8n nhắn Chủ như cũ."""
    from . import zalo
    refresh_gsc(session, now)
    zalo.flush_outbox(session, base, http)
    handed: dict[int, str] = {}
    if zalo.enabled(session):
        for m in approver_messages(session, base, now):
            if zalo.send(session, m["chat_id"], m["tin"], http):
                handed.update({i: m["ten"] for i in m["bai"]})
    # Tự đăng chỉ chạy khi app tự nhắn Zalo được cho Chủ: phải biết chắc tin báo trước đã tới anh.
    zalo_ok = zalo.enabled(session) and bool(zalo.owner_chat(session))
    res = summary(session, base, now, handed, allow_auto=zalo_ok)
    fresh = res.pop("_moi_bao", [])
    out = zalo.deliver(session, res, http)
    if fresh and not out.get("app_da_nhan"):
        team.unnotify(session, fresh)  # Zalo không gửi được: coi như chưa báo, chưa được tự đăng
    return out


def plan(session: Session, base: str) -> dict:
    """Sáng Thứ 2: lập lịch tuần sau cho các khách bật tự lập lịch, kèm tin Zalo báo đã xếp bài nào."""
    owner = _owner(session)
    if owner is None:
        return {"so_bai": 0, "co_tin": False, "tin": ""}
    runs = team.run_all(session, owner, today_vn())  # Đội AI giao việc trước: gợi ý Google được ưu tiên suất sửa bài
    results = planner.plan_all(session, owner, today_vn())
    from .opportunities import scan_all
    found = scan_all(session)  # tìm việc tối ưu từ Search Console, lỗi Google không làm hỏng việc lập lịch
    from . import sales_opps
    sales = sales_opps.scan_all(session)  # cơ hội bán hàng từ số app quản lý, chỉ đề xuất
    from . import auto_campaigns
    drafts = auto_campaigns.run_all(session, owner)  # tự làm nháp chiến dịch từ đề xuất vừa quét, anh bấm Chạy
    from . import analyst, campaign_review
    graded = campaign_review.run_all(session)  # đóng chiến dịch hết hạn + chấm chốt phiếu đủ ngày chờ
    recs = analyst.run_all(session)  # Trợ lý phân tích: đề xuất tuần (sau khi đã quét gợi ý Google mới)
    total = sum(len(r.items) for r in results)
    blocks = []
    for r in results:
        if not r.items and not r.missing:
            continue
        lines = [f"{r.client_code} · {r.client_name}: xếp {len(r.items)} bài"]
        lines += [f"- {i.planned_date:%d/%m} {i.title}: {base}/bai/{i.id}" for i in r.items]
        if r.missing:
            lines.append(f"- Thiếu {r.missing} chủ đề: hết từ khóa Đã chọn, anh vào Từ khóa chọn thêm")
        blocks.append("\n".join(lines))
    for r in runs:
        if not r.made and not r.notes:
            continue
        roles = Counter(TEAM_ROLES[t.role] for t in r.made)
        lines = [f"Đội AI {r.client.code}: giao {len(r.made)} việc"
                 + (" (" + ", ".join(f"{n} {k}" for k, n in roles.items()) + ")" if roles else "")
                 + f": {base}/doi-ai?khach={r.client.id}"]
        lines += [f"- {n}" for n in r.notes]
        blocks.append("\n".join(lines))
    opt = sum(found.values())
    if opt:
        blocks.append(f"Có {opt} gợi ý tối ưu mới từ số liệu Google: mở Tổng quan khách, mục Nên tối ưu.")
    codes = {c.code: c.id for c in session.scalars(select(Client).where(Client.code.in_(list(sales))))}
    for code, n in sales.items():
        if n:
            blocks.append(f"Cơ hội bán hàng {code}: {n} đề xuất tuần này: {base}/khach-hang/{codes[code]}/co-hoi-ban")
    for r in drafts:
        if r.made:
            lines = [f"Nháp chiến dịch mới {r.client.code}: {len(r.made)} nháp. Bật Tự chạy thì app báo riêng từng nháp "
                     "kèm link Hoãn, 24 giờ sau tự Chạy; tắt thì anh mở xem rồi bấm Chạy hoặc Bỏ"]
            lines += [f"- {c.name}: {base}/chien-dich/{c.id}#nhap-tu-dong" for c in r.made]
            blocks.append("\n".join(lines))
    codes = {c.code: c.id for c in session.scalars(select(Client).where(Client.code.in_(list(recs))))}
    for code, n in recs.items():
        if n:
            blocks.append(f"Trợ lý phân tích {code}: {n} đề xuất tuần này: {base}/khach-hang/{codes[code]}/tro-ly")
    for key, label in (("ket_thuc", "đã hết hạn, có phiếu chấm tạm"), ("chot", "đã chấm chốt, chờ anh chọn Tiếp tục / Sửa / Dừng")):
        for c in graded[key]:
            blocks.append(f"Chiến dịch {c.code} {label}: {base}/chien-dich/{c.id}#danh-gia")
    if not blocks:
        return {"so_bai": 0, "co_tin": False, "tin": ""}
    week = planner.next_monday(today_vn())
    head = f"Marketing: đã lập lịch tuần {week:%d/%m}, {total} bài. Máy đang viết, xong sẽ báo chờ duyệt."
    return {"so_bai": total, "co_tin": True, "tin": "\n\n".join([head] + blocks)[:1900]}


@router.post("/lap-lich", dependencies=[Depends(n8n_key)])
def plan_week_route(session: Session = Depends(get_session)):
    """n8n gọi: chạy qua bộ hẹn giờ để ghi sổ; app vừa chạy bù lượt này thì trả "đã chạy", không chạy lần hai."""
    return scheduler.run("lap_lich", session, "n8n")


def plan_week(session: Session = Depends(get_session)):
    from . import zalo
    return zalo.deliver(session, plan(session, get_settings().public_url.rstrip("/")))


@router.post("/dong-bo-erp", dependencies=[Depends(n8n_key)])
def erp_sync_route(session: Session = Depends(get_session)):
    """n8n gọi: chạy qua bộ hẹn giờ để ghi sổ; app vừa chạy bù lượt này thì trả "đã chạy", không chạy lần hai."""
    return scheduler.run("dong_bo_erp", session, "n8n")


def erp_sync(session: Session = Depends(get_session)):
    """n8n gọi mỗi giờ: đọc sản phẩm, tồn, nhóm biên, đơn + báo giá từ app quản lý (chỉ đọc). Lỗi thì báo để nhắn Zalo."""
    from . import erp_sync as svc
    from . import zalo
    try:  # đi nhờ lượt mỗi giờ: đợt ảnh sản phẩm tải dở quá 30 phút thì chốt (không chắc mã thì vào hộp thư ra)
        from . import product_intake
        product_intake.sweep(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: phiếu ảnh sản phẩm gửi sang Đăng web app quản lý + theo dõi tới khi lên web
        from . import intake_publish
        intake_publish.run(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: phiếu web đã có / vừa đăng thì tự làm Bộ 5 ảnh từ ảnh chụp, đưa lên album
        from . import intake_photos
        intake_photos.run(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: AI trên Z2 tự đối chiếu + tick "Đã xác nhận" thông số (bộ ảnh, hồ sơ sản phẩm)
        from . import spec_confirm
        from . import printer_only
        printer_only.stop_others(session)  # anh 29/12/2026: bộ ảnh chỉ làm cho máy in
        spec_confirm.sweep(session)
        owner = _owner(session)
        if owner is not None:  # bộ ảnh Đội AI đã đối chiếu xong: AI tự duyệt + đưa lên trang sản phẩm
            spec_confirm.auto_sets(session, owner)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: gửi hộp thư ra bằng Zalo của app (khỏi cần workflow n8n "hộp thư ra")
        zalo.flush_outbox(session, get_settings().public_url.rstrip("/"))
    except Exception:  # noqa: BLE001
        session.rollback()
    # Lượt đăng của mọi kênh (bài Facebook, video 4 kênh, bài Zalo OA, bài Google, lượt xem) đi qua một đường chung:
    # kênh nào lỗi cũng không chặn kênh khác, và lỗi được ghi lại để Điều hành báo (publish_flow, 29/12/2026).
    from . import publish_flow
    publish_flow.run(session)
    try:  # đi nhờ lượt mỗi giờ: kênh Email Brevo (email khách từ app quản lý, danh sách chặn, số mở/bấm), 11/12/2026
        from . import email_brevo
        email_brevo.hourly(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: đọc đơn + sản phẩm Shopee / TikTok Shop (chỉ đọc), 11/12/2026
        from . import marketplace
        marketplace.hourly(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: kết nối Google Business đang chờ Google duyệt quyền API thì 12 giờ kiểm lại một lần
        from . import google_business
        google_business.recheck_due(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: đánh giá Google mới tự về app, không qua ONE (30/12/2026)
        from . import google_reviews
        google_reviews.run(session)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: Codex tự sửa bài kẹt (soát chéo không đạt, thông số web đổi, câu bảo hành), 09/12/2026
        from . import stuck_fix
        owner = _owner(session)
        if owner is not None:
            stuck_fix.run(session, owner)
    except Exception:  # noqa: BLE001
        session.rollback()
    try:  # đi nhờ lượt mỗi giờ: nháp chiến dịch đã bấm Chạy, máy làm xong bài / bộ ảnh thì tự duyệt và đăng nốt
        from . import auto_campaigns
        owner = _owner(session)
        if owner is not None:
            auto_campaigns.follow_up(session, owner)
            auto_campaigns.run_due(session, owner, get_settings().public_url.rstrip("/"))  # tự chạy nháp đủ 24h
    except Exception:  # noqa: BLE001
        session.rollback()
    if not get_settings().erp_api_key:
        return {"ok": False, "co_tin": False, "tin": "Chưa nối app quản lý."}
    try:
        res = svc.run(session)
    except BusinessError as e:
        from . import zalo
        return zalo.deliver(session, {"ok": False, "co_tin": True,
                                      "tin": f"Marketing: chưa đọc được app quản lý. {e.message}"})
    from . import profit
    lai, note = 0, ""
    try:
        lai = profit.refresh_due(session)
    except BusinessError as e:  # lỗi tính lãi không làm hỏng lượt đồng bộ
        note = f" Chưa tính được lãi: {e.message}"
    from . import one_sync
    one_errors = []
    if one_sync.enabled():  # sau đơn ERP: khách hỏi từ ONE gắn được đơn đầu vừa đồng bộ (11/12/2026)
        try:
            one_sync.run(session)
        except BusinessError as e:  # lỗi đọc ONE không làm hỏng lượt đồng bộ ERP
            one_errors.append(f"Chưa đọc được khách hỏi từ ONE: {e.message}")
        from . import one_inquiries
        try:  # khách hỏi mới ở kênh app nối (bình luận hỏi giá) thành khách hỏi bên ONE (12/12/2026)
            one_inquiries.run(session)
        except BusinessError as e:  # không ghi gì trước khi ONE trả lời: không cần rollback
            one_errors.append(f"Chưa gửi được khách hỏi sang ONE: {e.message}")
        from . import one_tasks
        try:  # hàng việc chờ thành Việc bên ONE; lượt 10 phút ở hộp thư im lặng, lượt mỗi giờ này báo lỗi qua Zalo
            one_tasks.run(session)
        except BusinessError as e:  # one_tasks không ghi gì trước khi ONE trả lời: không cần rollback
            one_errors.append(f"Chưa gửi được việc chờ sang ONE: {e.message}")
        from . import one_work
        try:  # nhận việc ONE giao (chiến dịch nháp), gửi kết quả tháng về ONE (12/12/2026)
            one_work.run(session, _owner(session))
        except BusinessError as e:
            session.rollback()
            one_errors.append(e.message)
        from . import one_reviews
        try:  # đánh giá Google về ONE, đăng trả lời anh đã duyệt ở ONE (15/12/2026, ONE-160)
            one_reviews.send_reviews(session)
        except BusinessError as e:
            session.rollback()
            if e.code != "GBP_READ":  # lỗi Google đã có google_reviews theo dõi và nhắn
                one_errors.append(e.message)
        try:
            one_reviews.post_replies(session)
        except BusinessError as e:
            session.rollback()
            one_errors.append(f"Chưa đăng được trả lời đánh giá: {e.message}")
    from . import one_notice
    note += one_notice.daily(session, one_errors)  # mỗi ngày tối đa một tin, ONE tắt không làm phiền mỗi giờ (30/12/2026)
    from . import zalo
    return zalo.deliver(session, {"ok": True, "co_tin": bool(note),
                                  "tin": (f"Marketing:{note}" if note else res.summary()),
                                  "don": res.orders, "san_pham": res.products, "lai_chien_dich": lai})


# ---------- Hộp thư ra (Đợt 4, D4-1): tin ghi cùng giao dịch với thay đổi nghiệp vụ ----------

class OutboxAck(BaseModel):
    ma: list[int] = []


@router.get("/hop-thu", dependencies=[Depends(n8n_key)])
def outbox_take_route(session: Session = Depends(get_session)):
    """n8n gọi: chạy qua bộ hẹn giờ để ghi sổ; app vừa chạy bù lượt này thì trả "đã chạy", không chạy lần hai."""
    return scheduler.run("hop_thu", session, "n8n")


def outbox_take(session: Session = Depends(get_session)):
    """n8n hỏi mỗi 10 phút: các tin đang chờ gửi, gộp sẵn thành một tin Zalo, kèm danh sách mã để báo đã gửi."""
    from . import one_inquiries, one_tasks, outbox, zalo
    try:  # đi nhờ lượt 10 phút: khách hỏi mới sang ONE trước (12/12/2026), lỗi im lặng, lượt mỗi giờ báo Zalo
        one_inquiries.run(session)
    except BusinessError:
        pass
    try:  # đi nhờ lượt 10 phút: gửi hàng việc chờ sang ONE (11/12/2026). Lỗi im lặng ở đây, lượt mỗi giờ báo Zalo.
        one_tasks.run(session)
    except BusinessError:
        pass
    from . import one_reviews
    try:  # đi nhờ lượt 10 phút: đăng trả lời đánh giá anh vừa duyệt ở ONE (15/12/2026). Lỗi im lặng, lượt giờ báo.
        one_reviews.post_replies(session)
    except BusinessError:
        session.rollback()
    res = zalo.deliver(session, outbox.take(session, get_settings().public_url.rstrip("/")))
    if res.get("app_da_nhan"):  # app đã nhắn Chủ: tự ghi đã gửi, n8n không còn gì để báo lại
        outbox.ack(session, res.get("ma", []))
        res = {**res, "ma": []}
    return res


@router.post("/hop-thu/da-gui", dependencies=[Depends(n8n_key)])
def outbox_ack(body: OutboxAck, session: Session = Depends(get_session)):
    """n8n gửi Zalo xong thì báo lại; chưa báo thì lần sau tin vẫn còn (gửi ít nhất một lần)."""
    from . import outbox
    return {"ok": True, "da_gui": outbox.ack(session, body.ma)}


# Bốn lượt định kỳ đăng ký với bộ hẹn giờ trong app (app/scheduler.py): n8n gọi hay app tự chạy bù đều qua một chỗ.
scheduler.register("viec_cho", waiting)
scheduler.register("lap_lich", plan_week)
scheduler.register("dong_bo_erp", erp_sync)
scheduler.register("hop_thu", outbox_take)
