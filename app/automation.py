"""Trang Tự động (rà soát màn hình Đợt 2, 17/11/2026): mọi công tắc máy tự làm ở một chỗ.

Trước đây công tắc nằm rải 6 nơi (Đội AI, Điều hành, Cơ hội bán, Facebook, Tài khoản, form khách). Trang này chỉ đọc
trạng thái và gọi lại đúng các hàm nghiệp vụ đã có (team.save_auto, auto_campaigns.save_settings,
facebook_comments.set_auto, team.set_on, autopublish_switch), không có đường tắt mới qua quyền.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .clients import _visible, get_client
from .errors import BusinessError
from .models import AuditLog, Client, ContentItem, FacebookComment, OutboxEvent, TeamTask, User


@dataclass
class Switch:
    key: str            # tu_dang / nhap_cd / tra_loi_fb / tu_viet / doi_ai
    name: str
    does: str           # máy làm gì khi bật
    on: bool | None     # None = chưa dùng được (thiếu kết nối, khách ngoài...)
    detail: str = ""    # giới hạn, giờ chạy
    last: str = ""      # lần chạy gần nhất
    error: str = ""     # lỗi gần nhất còn đáng xem
    why_off: str = ""   # vì sao chưa dùng được


@dataclass
class ClientAuto:
    client: Client
    switches: list[Switch] = field(default_factory=list)
    auto: dict = field(default_factory=dict)        # chính sách tự đăng đang áp (để điền form)
    nhap_cd: dict = field(default_factory=dict)     # {on, per_week}
    fb_time: str = "19:30"                          # giờ đăng bài Facebook (chọn ở trang Đội AI)
    levels: list = field(default_factory=list)      # mức tự động từng kênh M0–M4 (app/kenh.py)


@dataclass
class Overview:
    stopped: str = ""          # công tắc chung tự đăng đang Dừng: lý do
    fails: int = 0             # số lần tự đăng lỗi liên tiếp
    zalo_on: bool = False
    zalo_chat: bool = False
    outbox_stuck: int = 0
    clients: list[ClientAuto] = field(default_factory=list)

    @property
    def outward_on(self) -> int:
        """Số công tắc đang cho máy tự đưa thứ gì ra ngoài (đăng web/Facebook, trả lời bình luận)."""
        return sum(1 for c in self.clients for s in c.switches if s.key in ("tu_dang", "tra_loi_fb") and s.on)


def _vn(dt: datetime | None) -> str:
    return dt.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m %H:%M") if dt else ""


def _last_audit(session: Session, client_id: int, action: str) -> AuditLog | None:
    return session.scalar(select(AuditLog).where(AuditLog.client_id == client_id, AuditLog.action == action)
                          .order_by(AuditLog.at.desc()).limit(1))


def for_client(session: Session, c: Client) -> ClientAuto:
    from . import auto_campaigns, facebook, team
    out = ClientAuto(c, auto=team.auto(c), nhap_cd=auto_campaigns.settings(session, c.id),
                     fb_time=facebook.post_time_text(c))
    a = out.auto
    internal = c.package == "NOI_BO"

    # 1. Tự đăng (Đội AI)
    last = _last_audit(session, c.id, "team.autopublish")
    parts = [f"bài sửa, ảnh, link nội bộ sau {a['cho_sua']} giờ"]
    parts.append(f"bài web mới sau {a['cho_moi']} giờ khi từ {a['diem_moi']} điểm" if a.get("tu_dang_moi")
                 else "bài web mới luôn chờ anh duyệt")
    parts.append(f"bài Facebook lên Page {facebook.post_time_text(c)}" if a.get("tu_dang_mxh") else "bài Facebook chờ anh duyệt")
    for key, name in team.APP_CHANNELS.values():
        parts.append(f"bài {name} tự lên đúng ngày trong lịch, {facebook.post_time_text(c)}" if a.get(key)
                     else f"bài {name} chờ anh duyệt")
    out.switches.append(Switch(
        "tu_dang", "Tự đăng khi anh chưa duyệt kịp",
        "Việc Đội AI làm xong mà anh chưa duyệt thì tự đăng sau số giờ chờ. Zalo báo trước từng việc kèm link Hoãn.",
        bool(a["tu_dang"]) if internal else None, "; ".join(parts) + f". Tối đa mỗi ngày 1 bài mới, {team.DAILY_CAP['BAI_SUA']} bài sửa, {team.DAILY_CAP['BAI_MXH']} bài Facebook (mỗi tuần tối đa {team.fb_cap(c)} bài Facebook, tính cả bài ONE giao); bài ONE giao theo số ONE đặt.",
        f"Lần tự đăng gần nhất {_vn(last.at)}" if last else "Chưa tự đăng lần nào",
        why_off="" if internal else "Chỉ khách nội bộ. Khách ngoài luôn qua nhóm duyệt và khách duyệt."))

    # 2. Tự tạo nháp chiến dịch từ Cơ hội bán
    last = _last_audit(session, c.id, "auto_campaigns.draft")
    nc = out.nhap_cd
    out.switches.append(Switch(
        "nhap_cd", "Tự tạo nháp chiến dịch",
        "Sáng Thứ 2, sau lượt quét Cơ hội bán, máy làm nháp chiến dịch (kế hoạch, landing, bài Facebook, bộ ảnh). "
        "Anh mở nháp bấm Chạy hoặc Bỏ.",
        nc["on"] and nc["per_week"] > 0, f"Tối đa {nc['per_week']} nháp mỗi tuần.",
        f"Nháp gần nhất {_vn(last.at)}" if last else "Chưa tạo nháp nào"))

    # 3. Tự trả lời bình luận Facebook
    conn = facebook.connection(session, c.id)
    if facebook.ready(conn):
        n = session.scalar(select(func.count()).select_from(FacebookComment).where(
            FacebookComment.client_id == c.id, FacebookComment.replied_by == "Máy tự trả lời",
            FacebookComment.replied_at >= datetime.now(timezone.utc) - timedelta(days=7))) or 0
        out.switches.append(Switch(
            "tra_loi_fb", "Tự trả lời bình luận Facebook",
            "Bình luận thường thì máy tự trả lời. Hỏi giá, khiếu nại, chê thì không trả lời, Zalo báo anh.",
            bool(conn.auto_reply), f"7 ngày qua máy tự trả lời {n} bình luận.",
            f"Lấy bình luận lần cuối {_vn(conn.comments_checked_at)}" if conn.comments_checked_at else "Chưa lấy bình luận",
            error=conn.comments_error or ""))
    else:
        out.switches.append(Switch("tra_loi_fb", "Tự trả lời bình luận Facebook",
                                   "Bình luận thường thì máy tự trả lời; hỏi giá, khiếu nại thì báo anh.", None,
                                   why_off="Chưa nối Facebook Page."))

    # 4. Tự viết bài
    failed = session.scalar(select(ContentItem).where(ContentItem.client_id == c.id, ContentItem.ai_status == "FAILED")
                            .order_by(ContentItem.ai_changed_at.desc().nulls_last()).limit(1))
    out.switches.append(Switch(
        "tu_viet", "Tự viết bài mới trong lịch",
        "Bài mới vào lịch là máy trên Z2 tự viết theo hồ sơ thương hiệu. Tắt thì chỉ viết khi bấm.",
        bool(c.auto_write), f"Tự lập lịch: {c.weekly_posts} bài web mỗi tuần." if c.weekly_posts
        else "Tự lập lịch đang tắt (0 bài/tuần, đặt ở Đội AI).",
        error=f"Bài \"{failed.title}\" viết lỗi: {failed.ai_error}" if failed else ""))

    # 5. Đội AI giao việc
    lt = session.scalar(select(func.max(TeamTask.created_at)).where(TeamTask.client_id == c.id))
    out.switches.append(Switch(
        "doi_ai", "Đội AI giao việc hằng tuần",
        "Sáng Thứ 2, 6:00 Trưởng nhóm AI đọc số liệu rồi giao việc tuần cho từng vai (theo hạn mức ở trang Đội AI).",
        bool(c.team_on), "", f"Giao việc gần nhất {_vn(lt)}" if lt else "Chưa giao việc lần nào"))
    from . import kenh
    out.levels = kenh.levels(session, c)
    return out


def build(session: Session, user: User) -> Overview:
    from . import autopublish_switch, zalo
    out = Overview(stopped=autopublish_switch.stopped(session),
                   fails=int(autopublish_switch.state(session).get("loi_lien_tiep", 0) or 0),
                   zalo_on=zalo.enabled(session), zalo_chat=bool(zalo.owner_chat(session)))
    out.outbox_stuck = session.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.status == "CHO", OutboxEvent.created_at < datetime.now(timezone.utc) - timedelta(minutes=90))) or 0
    clients = session.scalars(_visible(user).where(Client.status != "ENDED").order_by(Client.code)).all()
    out.clients = [for_client(session, c) for c in clients]
    return out


# ---------- Công tắc ----------

def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bật / tắt việc máy tự làm.", status=403)


def set_auto_write(session: Session, user: User, client_id: int, on: bool) -> Client:
    _owner(user)
    c = get_client(session, user, client_id)
    c.auto_write = on
    audit.log(session, user.id, "client.auto_write", c.id, on=on)
    session.commit()
    return c


def stop_all(session: Session, user: User) -> list[str]:
    """Nút khẩn: dừng mọi việc máy tự đưa ra ngoài (tự đăng web / Facebook, tự trả lời bình luận). Máy vẫn viết,
    vẽ, soạn nháp như thường; anh duyệt tay. Bật lại từng cái ở trang Tự động."""
    _owner(user)
    from . import autopublish_switch, facebook
    done = []
    if not autopublish_switch.stopped(session):
        autopublish_switch.stop(session, user, f"{user.full_name} bấm Dừng tất cả ở trang Tự động.")
        done.append("Đã dừng tự đăng.")
    n = 0
    for c in session.scalars(_visible(user).where(Client.status != "ENDED")).all():
        conn = facebook.connection(session, c.id)
        if conn is not None and conn.auto_reply:
            conn.auto_reply = False
            audit.log(session, user.id, "facebook.auto_reply", c.id, on=False)
            n += 1
    session.commit()
    if n:
        done.append(f"Đã tắt tự trả lời bình luận Facebook ({n} khách).")
    return done or ["Không có gì đang tự đưa ra ngoài."]
