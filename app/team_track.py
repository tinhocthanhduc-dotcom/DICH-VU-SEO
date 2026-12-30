"""Đội AI: theo dõi phiếu việc, nhận bài ngoài lịch vào đội, lưu cài đặt, giao ban tuần.

Tách từ team.py 29/12/2026, chỉ dời code. Gọi từ ngoài qua `app.team` như cũ (team.py gom lại mọi tên). Ba tên test
hay thay thế (auto, GOOGLE_POSTS, CAMPAIGN_JOBS) nằm ở team_base; tệp khác gọi qua `base.<tên>`, nên thay thế ở
team_base là có hiệu lực mọi nơi.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from . import audit, content, content_plan, opportunities, planner
from .clients import get_client
from .content import _event
from .printer_only import is_printer
from .update_guard import problem
from .errors import BusinessError
from .models import (OPPORTUNITY_KINDS, TEAM_KINDS, Client, ContentItem, ImageJob, MediaProject, ProductSheet,
                     Publication, SeoOpportunity, TeamTask, User, WebConnection, WebItem)
from .web_publish import today_vn
from . import daily_posts, team_base as base  # noqa: F401
from .team_base import (  # noqa: F401
    ACTOR, ADOPT_AHEAD_DAYS, ADOPT_DAYS, APP_CHANNELS, AUTO, AUTO_LABELS, AUTO_RANGE, CAMPAIGN_JOB_GRACE,
    FINAL, ONE_FLAG, QUOTA, QUOTA_LABELS, QUOTA_MAX, STATUS_ORDER, _fb_from_form, _task,
    quota,
)

# ---------- Theo dõi ----------

def _media_state(p: MediaProject) -> tuple[str, str]:
    from .studio import ready_to_send
    from .studio_auto import busy
    if p.status == "DONE":
        return "XONG", ""
    if any(j.status == "FAILED" for j in p.image_jobs) and not p.assets:
        return "LOI", next((j.error for j in p.image_jobs if j.status == "FAILED"), "")[:300]
    if p.ai_status == "FAILED":
        return "LOI", p.ai_error
    if p.status in ("TEAM_OK", "CLIENT_REVIEW", "CHANGES") or (ready_to_send(p) and not busy(p)):
        return "CHO_DUYET", ""
    return "GIAO", ""


def _state(session: Session, t: TeamTask) -> tuple[str, str]:
    kind, _, rid = t.ref.partition(":")
    if kind != "links" and not rid.isdigit():
        return t.status, t.note
    if kind == "content":
        i = session.get(ContentItem, int(rid))
        if i is None:
            return "BO", "Bài đã bị xóa."
        if i.status == "DROPPED":
            return "BO", "Bài đã bỏ."
        if i.status in ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"):
            return "XONG", ""
        if i.ai_status == "FAILED":
            return "LOI", i.ai_error[:300]
        qc = (i.qc or {}).get("status", "")
        if qc in ("CHO", "DANG", "VIET_LAI"):
            from .cross_check import QC_STATUSES
            return "GIAO", QC_STATUSES[qc]
        if i.status in ("DRAFT", "TEAM_OK", "CLIENT_REVIEW", "CHANGES") and i.ai_status is None:
            if qc == "KHONG_DAT":
                return "CHO_DUYET", "Chưa đạt soát chéo: " + "; ".join((i.qc.get("notes") or [])[:3])
            if qc == "DAT":
                return "CHO_DUYET", f"Đạt soát chéo, điểm SEO {i.qc.get('score')}/100"
            return "CHO_DUYET", ""
        return "GIAO", ""
    if kind == "media":
        p = session.get(MediaProject, int(rid))
        return ("BO", "Phiếu ảnh đã bị xóa.") if p is None else _media_state(p)
    if kind == "sheet":
        from .product_sets import set_projects
        sheet = session.get(ProductSheet, int(rid))
        if sheet is None:
            return "BO", "Hồ sơ đã bị xóa."
        states = [_media_state(p)[0] for p in set_projects(session, sheet).values()]
        if not states:
            return "LOI", "Chưa tạo được ảnh nào: thiếu ảnh sản phẩm trên web."
        if all(s == "XONG" for s in states):
            return "XONG", ""
        if "CHO_DUYET" in states:
            return "CHO_DUYET", ""
        if "LOI" in states:
            return "LOI", "Có ảnh trong bộ máy làm lỗi."
        return "GIAO", ""
    if kind == "review":
        from .models import ReviewReply
        r = session.get(ReviewReply, int(rid))
        if r is None:
            return "BO", "Đánh giá đã bị xóa."
        return {"CHO_MAY": ("GIAO", "Máy trên Z2 đang soạn trả lời."), "CHO_DUYET": ("CHO_DUYET", ""),
                "DA_DANG": ("XONG", ""), "BO_QUA": ("BO", "Anh chọn không trả lời đánh giá này."),
                "LOI": ("LOI", r.ai_error[:300])}.get(r.status, (t.status, t.note))
    if kind == "dup":
        from .dup_fix import task_state
        return task_state(session, t)
    if kind == "links":
        from .models import LinkSuggestion
        ids = (t.data or {}).get("ids") or []
        left = session.scalars(select(LinkSuggestion.id).where(LinkSuggestion.id.in_(ids or [0]),
                                                               LinkSuggestion.status == "NEW")).all()
        return ("CHO_DUYET", t.note) if left else ("XONG", t.note)
    return t.status, t.note


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def adopt_update(session: Session, client: Client, item: ContentItem, why: str) -> TeamTask | None:
    """Bài sửa tạo từ gợi ý "Nên tối ưu" (người bấm "Tạo bài cập nhật") vào Đội AI như bài sửa Đội AI giao:
    soát chéo, Zalo báo trước, tự đăng sau giờ chờ bài sửa, trần 3 bài sửa/ngày; giá / bảo hành / thông số vẫn duyệt tay."""
    day = item.planned_date or today_vn()
    t = _task(session, client, _monday(day), "BAI_SUA", f"content:{item.id}", item.title,
              " ".join((why or "").split())[:300] or "Gợi ý Search Console: bài cũ nên tối ưu.",
              "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console.", day,
              data={"nguon": "toi_uu"})
    if t is not None:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS['BAI_SUA'][1]} (từ gợi ý Nên tối ưu), tự đăng theo cấu hình")
    return t


def adopt_manual(session: Session, client: Client, item: ContentItem) -> TeamTask | None:
    """Bài web người tạo tay (Lịch → Thêm bài, Từ khóa → Lên lịch, Kế hoạch, Điểm SEO, dán link trang, Sản phẩm) vào
    Đội AI như bài Đội AI giao: soát chéo, Zalo báo trước, tự đăng theo cấu hình và trần mỗi ngày.
    Giá / bảo hành / thông số vẫn duyệt tay (never_reason), bài mới vẫn qua rào block_reason."""
    day = item.planned_date or today_vn()
    note = " ".join((item.request_note or "").split())[:300]
    if item.update_ref:
        kind = "BAI_SUA"
        reason = note or "Bài cũ trên web anh đưa vào sửa."
        expected = "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console."
    else:
        kind = "BAI_MOI"
        kw = item.keyword
        if kw is not None:
            reason = f"Anh tạo bài cho từ khóa \"{kw.keyword}\"" + (f" ({kw.area})" if kw.area else "") + "."
            expected = f"Có trang cho \"{kw.keyword}\"; sau 4–8 tuần xem lượt hiện trong Search Console."
        else:
            reason, expected = note or "Bài anh tạo trong app.", "Đăng đúng lịch."
    t = _task(session, client, _monday(day), kind, f"content:{item.id}", item.title, reason, expected,
              item.planned_date, data={"nguon": "tay"})
    if t is not None:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS[kind][1]} (bài tạo tay), tự đăng theo cấu hình")
    return t


def _adopt_orphans(session: Session, client_ids: list[int]) -> bool:
    """Bài web chưa có phiếu Đội AI (tạo tay, hoặc tạo lúc Đội AI đang tắt): nhận vào Đội AI để không bài nào nằm
    ngoài luồng. Bài sửa từ "Nên tối ưu" giữ lý do Search Console. Bỏ qua: bài có thể trùng (anh chọn giữ/bỏ), bản sửa
    thứ hai cho cùng bài cũ (anh chọn một), đề xuất cập nhật trang sản phẩm (chép tay wp-admin), bài cũ hơn ADOPT_DAYS."""
    from .models import SeoOpportunity
    from .opportunities import advice, pending_update
    from .product_post import is_proposal_only
    rows = session.execute(select(ContentItem, SeoOpportunity).outerjoin(
        SeoOpportunity, SeoOpportunity.content_id == ContentItem.id).join(Client, Client.id == ContentItem.client_id).where(
        ContentItem.client_id.in_(client_ids), Client.team_on, ContentItem.channel == "WEB",
        ContentItem.status.in_(("IDEA", "DRAFT", "TEAM_OK")), ContentItem.dup_note == "",
        ContentItem.created_at >= datetime.now(timezone.utc) - timedelta(days=ADOPT_DAYS),
        ~select(TeamTask.id).where(TeamTask.client_id == ContentItem.client_id,
                                   TeamTask.ref == func.concat("content:", ContentItem.id)).exists())
        .order_by(ContentItem.id)).all()
    made, seen = False, set()
    for item, o in rows:
        if item.id in seen or is_proposal_only(item):
            continue
        seen.add(item.id)
        if item.update_ref and pending_update(session, item.client_id, item.update_ref, exclude=item.id) is not None:
            continue
        client = session.get(Client, item.client_id)
        t = adopt_update(session, client, item, advice(o)) if o is not None and item.update_ref else \
            adopt_manual(session, client, item)
        made = made or t is not None
    if made:
        session.commit()
    return made


def adopt_ahead(client: Client) -> int:
    """Bài Zalo OA / Google ONE giao vào Đội AI trước ngày đăng chừng này ngày (giờ chờ + ADOPT_AHEAD_DAYS)."""
    return -(-base.auto(client)["cho_moi"] // 24) + ADOPT_AHEAD_DAYS


def _adopt_one_social(session: Session, client_ids: list[int], today: date | None = None) -> bool:
    """Bài Zalo OA / Google Business ONE giao, kênh đã bật tự đăng: thành phiếu BAI_MXH để chờ giờ, báo Zalo trước, Hoãn
    được như bài Facebook. ONE giao cả tháng một lúc nên chỉ nhận bài sắp tới ngày; bài đã qua ngày thì để người xem."""
    today, made = today or today_vn(), False
    for c in session.scalars(select(Client).where(Client.id.in_(client_ids), Client.team_on)).all():
        a = base.auto(c)
        channels = [ch for ch, (key, _) in APP_CHANNELS.items() if a["tu_dang"] and a[key]]
        if not channels:
            continue
        for item in session.scalars(select(ContentItem).where(
                ContentItem.client_id == c.id, ContentItem.channel.in_(channels), ContentItem.one_plan_id.is_not(None),
                ContentItem.status.in_(("IDEA", "DRAFT", "TEAM_OK")),
                ContentItem.planned_date.between(today, today + timedelta(days=adopt_ahead(c))),
                ~select(TeamTask.id).where(TeamTask.client_id == c.id,
                                           TeamTask.ref == func.concat("content:", ContentItem.id)).exists())
                .order_by(ContentItem.planned_date, ContentItem.id)).all():
            name = APP_CHANNELS[item.channel][1]
            t = _task(session, c, _monday(item.planned_date), "BAI_MXH", f"content:{item.id}", item.title,
                      f"ONE giao bài {name} ngày {item.planned_date:%d/%m}.", f"Có bài {name} đúng ngày trong kế hoạch.",
                      item.planned_date, data={ONE_FLAG: item.one_plan_id})
            if t is not None:
                _event(item, ACTOR, "Giao việc", f"Bài {name} ONE giao, tự đăng theo cấu hình")
                made = True
    if made:
        session.commit()
    return made


def _close_stale_jobs(session: Session, client_ids: list[int], today: date | None = None) -> bool:
    """Phiếu việc chiến dịch (người làm) quá hạn CAMPAIGN_JOB_GRACE ngày mà không ai bấm Xong: tự đóng."""
    limit = (today or today_vn()) - timedelta(days=CAMPAIGN_JOB_GRACE)
    rows = session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.kind == "VIEC_CD",
                                                  TeamTask.status.not_in(FINAL), TeamTask.due.is_not(None),
                                                  TeamTask.due <= limit)).all()
    for t in rows:
        t.status, t.done_at = "BO", datetime.now(timezone.utc)
        t.note = f"Quá hạn {CAMPAIGN_JOB_GRACE} ngày, không ai báo xong: tự đóng (anh chốt 11/12/2026)."
    return bool(rows)


def refresh(session: Session, client_ids: list[int]) -> None:
    """Cập nhật trạng thái phiếu theo bài / phiếu ảnh thật (gọi khi mở trang và khi n8n hỏi việc)."""
    if not client_ids:
        return
    from .dup_fix import advance
    advance(session, client_ids)  # bài gộp đã thay xong: sinh phiếu chuyển hướng 301 chờ anh duyệt
    _adopt_orphans(session, client_ids)
    _adopt_one_social(session, client_ids)
    changed = _close_stale_jobs(session, client_ids)
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.status.not_in(FINAL))):
        status, note = _state(session, t)
        if (status, note) != (t.status, t.note):
            if status == "CHO_DUYET" and t.status != "CHO_DUYET":
                t.ready_at, t.notified_at = datetime.now(timezone.utc), None  # bắt đầu tính giờ chờ duyệt
            elif status != "CHO_DUYET":
                t.ready_at = t.notified_at = None
            t.status, t.note = status, note
            t.done_at = datetime.now(timezone.utc) if status in FINAL else None
            changed = True
    if changed:
        session.commit()


def late(t: TeamTask, today: date) -> bool:
    return t.status in ("GIAO", "LOI") and t.due is not None and t.due < today


def tasks(session: Session, client_id: int, week: date) -> list[TeamTask]:
    return sorted(session.scalars(select(TeamTask).where(TeamTask.client_id == client_id, TeamTask.week_start == week)),
                  key=lambda t: (STATUS_ORDER.get(t.status, 9), t.due or date.max, t.id))


def weeks(session: Session, client_id: int) -> list[date]:
    return list(session.scalars(select(TeamTask.week_start).where(TeamTask.client_id == client_id).distinct()
                                .order_by(TeamTask.week_start.desc()).limit(12)))


def counts(session: Session, client_ids: list[int], today: date) -> dict[str, int]:
    """Đếm phiếu đang mở (mọi tuần) cho trang Việc hôm nay và tin Zalo."""
    out = {"CHO_DUYET": 0, "LOI": 0, "TRE": 0}
    if not client_ids:
        return out
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.status.not_in(FINAL))):
        if t.status in out:
            out[t.status] += 1
        if late(t, today):
            out["TRE"] += 1
    return out


def _auto_from_form(form: dict) -> dict:
    a = {"tu_dang": 1 if str(form.get("tu_dang", "")) in ("1", "on") else 0,
         "tu_dang_moi": 1 if str(form.get("tu_dang_moi", "")) in ("1", "on") else 0,
         "tu_dang_mxh": 1 if str(form.get("tu_dang_mxh", "")) in ("1", "on") else 0}
    for key, _ in APP_CHANNELS.values():
        a[key] = 1 if str(form.get(key, "")) in ("1", "on") else 0
    for k, label in AUTO_LABELS.items():
        raw, (lo, hi) = str(form.get(k, AUTO[k])).strip(), AUTO_RANGE[k]
        if not raw.isdigit() or not lo <= int(raw) <= hi:
            raise BusinessError("BAD_QUOTA", f"{label}: nhập số từ {lo} đến {hi}.")
        a[k] = int(raw)
    return a


def save_auto(session: Session, user: User, client_id: int, form: dict) -> Client:
    """Chính sách tự đăng của một khách (trang Tự động). Mỗi lần đổi là một phiên bản mới."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đổi cài đặt tự đăng.", status=403)
    c = get_client(session, user, client_id)
    a = _auto_from_form(form)
    from . import autopublish_policy
    autopublish_policy.save(session, user, c, bool(a["tu_dang"]), a["cho_sua"], a["cho_moi"], a["diem_moi"],
                            new_posts=bool(a["tu_dang_moi"]), social=bool(a["tu_dang_mxh"]),
                            social_oa=bool(a["tu_dang_oa"]), social_google=bool(a["tu_dang_google"]))
    session.commit()
    return c


def save_settings(session: Session, user: User, client_id: int, form: dict) -> Client:
    """Hạn mức tuần của Đội AI. Cài đặt tự đăng nằm ở trang Tự động (save_auto); form cũ còn gửi kèm
    các ô tự đăng (có "cho_sua") thì vẫn lưu như trước."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đổi cài đặt Đội AI.", status=403)
    c = get_client(session, user, client_id)
    q = {}
    cur = quota(c)
    for k in QUOTA:
        raw = str(form.get(k, cur[k])).strip()
        if not raw.isdigit() or int(raw) > QUOTA_MAX[k]:
            raise BusinessError("BAD_QUOTA", f"{QUOTA_LABELS[k]}: nhập số từ 0 đến {QUOTA_MAX[k]}.")
        q[k] = int(raw)
    a = _auto_from_form(form) if "cho_sua" in form else None
    fb = {**(_fb_from_form(form) if "fb_time" in form else {}), **daily_posts.from_form(form)}
    weekly = str(form.get("weekly_posts", "")).strip()
    if not weekly.isdigit() or int(weekly) > 14:
        raise BusinessError("BAD_QUOTA", "Bài web mỗi tuần: nhập số từ 0 đến 14.")
    c.team_quota = {**{k: v for k, v in (c.team_quota or {}).items() if k not in AUTO}, **q, **fb}
    c.weekly_posts = int(weekly)
    if a is not None:
        from . import autopublish_policy
        autopublish_policy.save(session, user, c, bool(a["tu_dang"]), a["cho_sua"], a["cho_moi"], a["diem_moi"],
                                new_posts=bool(a["tu_dang_moi"]), social=bool(a["tu_dang_mxh"]),
                                social_oa=bool(a["tu_dang_oa"]), social_google=bool(a["tu_dang_google"]))
    audit.log(session, user.id, "team.settings", c.id, quota=q, weekly_posts=c.weekly_posts, **fb)
    session.commit()
    return c


def set_on(session: Session, user: User, client_id: int, on: bool) -> Client:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bật/tạm dừng Đội AI.", status=403)
    c = get_client(session, user, client_id)
    c.team_on = on
    audit.log(session, user.id, "team.on" if on else "team.pause", c.id)
    session.commit()
    return c


def skip(session: Session, user: User, task_id: int) -> TeamTask:
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    t.status, t.note, t.done_at = "BO", f"{user.full_name} bỏ phiếu.", datetime.now(timezone.utc)
    session.commit()
    return t


def link(t: TeamTask) -> str:
    kind, _, rid = t.ref.partition(":")
    return {"content": f"/bai/{rid}", "media": f"/xuong-anh/{rid}", "sheet": f"/xuong-anh/bo/{rid}",
            "links": f"/khach-hang/{t.client_id}/lien-ket", "review": f"/khach-hang/{t.client_id}/danh-gia",
            "cd": f"/chien-dich/{rid.partition(':')[0]}", "dup": f"/khach-hang/{t.client_id}/bai-trung"}.get(kind, "")


# ---------- Giao ban tuần ----------

def brief(session: Session, client: Client, week: date) -> list[str]:
    """Bản giao ban ngắn: tuần trước đội làm được gì, anh duyệt bao nhiêu, soát chéo ra sao; tuần này giao gì."""
    from .models import TEAM_ROLES
    prev = list(session.scalars(select(TeamTask).where(TeamTask.client_id == client.id,
                                                       TeamTask.week_start == week - timedelta(days=7))))
    cur = list(session.scalars(select(TeamTask).where(TeamTask.client_id == client.id, TeamTask.week_start == week)))
    lines = []
    if prev:
        done = [t for t in prev if t.status == "XONG"]
        auto_n = sum(1 for t in done if (t.data or {}).get("auto"))
        lines.append(f"Tuần {week - timedelta(days=7):%d/%m}: {len(done)}/{len(prev)} việc xong"
                     + (f" ({auto_n} tự đăng, {len(done) - auto_n} anh duyệt)" if auto_n else "") + ".")
        waiting = sum(1 for t in prev if t.status == "CHO_DUYET")
        bad = sum(1 for t in prev if t.status == "LOI")
        if waiting or bad:
            lines.append(f"Còn {waiting} việc chờ duyệt, {bad} việc lỗi từ tuần trước.")
        items = [session.get(ContentItem, int(t.ref.split(":")[1])) for t in prev if t.ref.startswith("content:")]
        qcs = [(i.qc or {}).get("status") for i in items if i is not None and (i.qc or {}).get("status")]
        if qcs:
            first = sum(1 for i in items if i is not None and (i.qc or {}).get("status") == "DAT"
                        and not (i.qc or {}).get("tries"))
            lines.append(f"Soát chéo: {qcs.count('DAT')}/{len(qcs)} bài đạt ({first} bài đạt ngay lần đầu), "
                         f"{qcs.count('KHONG_DAT')} bài cần anh xem.")
    if cur:
        by = {}
        for t in cur:
            by[TEAM_ROLES[t.role]] = by.get(TEAM_ROLES[t.role], 0) + 1
        lines.append(f"Tuần {week:%d/%m}: giao {len(cur)} việc (" + ", ".join(f"{n} {k}" for k, n in by.items()) + ").")
    a = base.auto(client)
    new = (f"bài mới sau {a['cho_moi']} giờ khi đạt soát chéo và từ {a['diem_moi']} điểm" if a.get("tu_dang_moi", 1)
           else "bài mới vẫn chờ anh duyệt")
    lines.append("Tự đăng: " + (f"bật (bài sửa/ảnh/link sau {a['cho_sua']} giờ, {new})." if a["tu_dang"] and client.package == "NOI_BO"
                                else "tắt, mọi việc chờ anh duyệt."))
    return lines
