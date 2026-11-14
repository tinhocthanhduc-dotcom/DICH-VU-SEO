"""Đội AI, đợt 1: Trưởng nhóm theo luật giao việc cho các vai, theo dõi tiến độ, gom về hàng chờ anh duyệt.

Trưởng nhóm KHÔNG tự viết, không tự vẽ, không có quyền duyệt hay đăng. Nó chỉ chọn việc dựa trên số liệu đã có trong app,
gọi đúng các phần đã có (lập lịch, Search Console, Xưởng ảnh, Bộ ảnh sản phẩm) rồi ghi một phiếu cho mỗi việc: vì sao chọn,
kết quả kỳ vọng. Máy Codex/Claude trên Z2 làm như cũ; xong việc nào cũng dừng ở bản nháp chờ người duyệt.

Chạy sáng Thứ 2 cùng n8n lập lịch (POST /n8n/lap-lich) cho tuần kế hoạch, hoặc bấm "Giao việc ngay" ở trang Đội AI.
Mỗi khách phải bật Đội AI; hạn mức tuần chặn việc sinh quá nhiều bản nháp. Chạy lại cùng tuần không tạo thêm phiếu.

Luật chọn việc (đợt 1):
- Nghiên cứu: quét Search Console 28 ngày nếu lần quét trước cũ hơn 20 giờ, báo số gợi ý tối ưu đang có.
- SEO: gợi ý Search Console (từ khóa sát trang 1, ít bấm, bài không hiện) có bài trên web thì chiếm suất "sửa bài cũ" của
  tuần trước tiên; phần còn lại do bộ lập lịch lấp (từ khóa Đã chọn chưa có bài, bài điểm SEO thấp). Số bài theo
  "Bài web mỗi tuần" của khách.
- Thiết kế: bài trên web thiếu ảnh đại diện → AI vẽ ảnh đại diện (tối đa anh_dd/tuần); sản phẩm chưa có bộ ảnh, nhiều
  lượt hiện Google trước → làm Bộ ảnh sản phẩm (tối đa bo_anh/tuần).
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, content_plan, opportunities, planner
from .clients import get_client
from .content import _event
from .errors import BusinessError
from .models import (OPPORTUNITY_KINDS, TEAM_KINDS, Client, ContentItem, ImageJob, MediaProject, ProductSheet,
                     SeoOpportunity, TeamTask, User, WebConnection, WebItem)
from .web_publish import today_vn

ACTOR = "Trưởng nhóm AI"
QUOTA = {"anh_dd": 3, "bo_anh": 2}           # mặc định mỗi tuần, anh sửa ở trang Đội AI
QUOTA_LABELS = {"anh_dd": "Ảnh đại diện cho bài trên web", "bo_anh": "Bộ ảnh sản phẩm"}
QUOTA_MAX = 10
RESCAN_HOURS = 20
FINAL = ("XONG", "BO")
DESIGN_DAYS = 3                               # việc ảnh: hạn 3 ngày sau khi giao
STATUS_ORDER = {"LOI": 0, "CHO_DUYET": 1, "GIAO": 2, "XONG": 3, "BO": 4}


def quota(client: Client) -> dict[str, int]:
    q = dict(QUOTA)
    for k, v in (client.team_quota or {}).items():
        if k in q and isinstance(v, int):
            q[k] = v
    return q


def plan_week_of(today: date) -> date:
    """Tuần kế hoạch: giống bộ lập lịch, sáng Thứ 2 xếp cho tuần sau."""
    return planner.next_monday(today)


@dataclass
class Run:
    client: Client
    week: date
    made: list[TeamTask] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    gsc: dict[int, SeoOpportunity] = field(default_factory=dict)  # bài sửa tạo từ gợi ý Search Console


def _task(session: Session, client: Client, week: date, kind: str, ref: str, title: str, reason: str = "",
          expected: str = "", due: date | None = None, status: str = "GIAO", note: str = "") -> TeamTask | None:
    """Ghi phiếu; đã có phiếu cùng việc trong tuần thì trả về None (chạy lại không tạo thừa)."""
    have = session.scalar(select(TeamTask).where(TeamTask.client_id == client.id, TeamTask.week_start == week,
                                                 TeamTask.kind == kind, TeamTask.ref == ref))
    if have is not None:
        return None
    t = TeamTask(client_id=client.id, week_start=week, role=TEAM_KINDS[kind][0], kind=kind, ref=ref,
                 title=title[:300], reason=reason, expected=expected, due=due, status=status, note=note)
    if status in FINAL:
        t.done_at = datetime.now(timezone.utc)
    session.add(t)
    session.flush()
    return t


# ---------- Nghiên cứu ----------

def _research(session: Session, run: Run, today: date) -> None:
    c = run.client
    if not c.gsc_site:
        run.notes.append("Chưa nối Search Console nên vai Nghiên cứu chưa có số liệu Google.")
        return
    fresh = c.gsc_scanned_at and datetime.now(timezone.utc) - c.gsc_scanned_at < timedelta(hours=RESCAN_HOURS)
    if not fresh:
        opportunities.scan(session, c, today=today)
    n = len(opportunities.listing(session, c.id, limit=100))
    status, note = ("LOI", c.gsc_scan_error) if c.gsc_scan_error else ("XONG", f"Đang có {n} gợi ý tối ưu.")
    t = _task(session, c, run.week, "QUET_GSC", "", "Quét Search Console 28 ngày",
              "Mỗi tuần xem lại từ khóa và trang nào đang lên/xuống để giao việc sửa bài.",
              "Danh sách gợi ý tối ưu mới cho SEO.", today, status, note)
    if t:
        run.made.append(t)


# ---------- SEO ----------

def _gsc_reason(o: SeoOpportunity) -> str:
    what = OPPORTUNITY_KINDS.get(o.kind, o.kind)
    what = what[0] if isinstance(what, tuple) else what
    return (f"Search Console 28 ngày: \"{o.query}\" vị trí {o.position:.0f}, {o.impressions} lượt hiện, "
            f"{o.clicks} lượt bấm ({what}).")


def _gsc_update(session: Session, user: User, run: Run) -> None:
    """Gợi ý Search Console có bài trên web chiếm suất sửa bài cũ của tuần (nếu tuần chưa có bài sửa)."""
    c = run.client
    n = c.weekly_posts or 0
    if content_plan.updates_per_week(n) == 0 or session.get(WebConnection, c.id) is None:
        return
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    week_items = list(session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.channel == "WEB",
        ContentItem.planned_date >= run.week, ContentItem.planned_date <= end)))
    if len(week_items) >= n or any(i.update_ref for i in week_items):
        return
    busy = {i.update_ref for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED"))}
    for o in sorted(opportunities.listing(session, c.id, limit=100), key=lambda o: -o.impressions):
        if not o.wp_ref or o.wp_ref in busy:
            continue
        kind, wp_id = o.wp_ref.split(":")
        w = session.scalar(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == kind,
                                                 WebItem.wp_id == int(wp_id)))
        if w is None or kind not in content_plan.UPDATABLE:
            continue
        slots = planner._slots(run.week, n, {i.planned_date for i in week_items})
        day = slots[len(slots) // 2]
        item = content_plan.create_update_from_web(session, user, c, w, opportunities._keyword_for(session, c.id, o.query),
                                                   opportunities.advice(o), day)
        o.status, o.content_id = "DONE", item.id
        run.gsc[item.id] = o
        session.commit()
        return


def _content_task(session: Session, run: Run, item: ContentItem) -> None:
    o = run.gsc.get(item.id)
    if item.update_ref:
        kind = "BAI_SUA"
        if o is not None:
            reason = _gsc_reason(o)
            expected = (f"Sau 4 tuần: vị trí tốt hơn {o.position:.0f}, nhiều hơn {o.clicks} lượt bấm/28 ngày "
                        f"cho \"{o.query}\".")
        else:
            reason = " ".join(item.request_note.split())[:300] or "Bài cũ trên web cần chuẩn SEO."
            expected = "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console."
    else:
        kind = "BAI_MOI"
        kw = item.keyword
        if kw is not None:
            area = f" ({kw.area})" if kw.area else ""
            reason = f"Từ khóa Đã chọn \"{kw.keyword}\"{area}, web chưa có bài cho từ khóa này."
            expected = f"Có trang cho \"{kw.keyword}\"; sau 4–8 tuần xem lượt hiện trong Search Console."
        else:
            reason, expected = "Bài đã có trong app, chưa xếp ngày.", "Đăng đúng lịch tuần."
    t = _task(session, run.client, run.week, kind, f"content:{item.id}", item.title, reason, expected,
              item.planned_date)
    if t:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS[kind][1]}: {reason}")
        run.made.append(t)


def _seo(session: Session, user: User, run: Run) -> None:
    c = run.client
    if not c.weekly_posts:
        run.notes.append("Khách chưa đặt số bài web mỗi tuần nên vai SEO không có việc.")
        return
    _gsc_update(session, user, run)
    planned = planner.plan_week(session, user, c.id, run.week)
    if planned.missing:
        run.notes.append(f"Thiếu {planned.missing} chủ đề: hết từ khóa Đã chọn, anh vào Từ khóa chọn thêm.")
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    for item in session.scalars(select(ContentItem).where(
            ContentItem.client_id == c.id, ContentItem.channel == "WEB",
            ContentItem.planned_date >= run.week, ContentItem.planned_date <= end).order_by(ContentItem.planned_date)):
        _content_task(session, run, item)
    session.commit()


# ---------- Thiết kế ----------

def _featured(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import studio
    c = run.client
    if n <= 0:
        return
    picks, total = studio.picks_missing_featured(session, user, c.id, "post")
    if not picks:
        return
    try:
        _batch, made, skipped = studio.create_batch_from_web(session, user, c.id, picks[:n], "AI", "MEO")
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        run.notes.append(f"Ảnh đại diện: {e.message}")
        return
    for p in made:
        t = _task(session, c, run.week, "ANH_DD", f"media:{p.id}", p.source_title,
                  f"Bài trên web chưa có ảnh đại diện (còn {total} bài thiếu).",
                  "Bài có ảnh đại diện đúng khung thương hiệu, hiện đẹp khi chia sẻ và trên Google.",
                  today + timedelta(days=DESIGN_DAYS))
        if t:
            run.made.append(t)
    if skipped:
        run.notes.append("Ảnh đại diện bỏ qua: " + "; ".join(skipped[:3]))
    session.commit()


def product_dict(w: WebItem) -> dict:
    """Sản phẩm trên web (đã lấy về) thành dữ liệu Làm bộ ảnh, không gọi web lại."""
    return {"id": str(w.wp_id), "name": w.title, "text": w.content or w.excerpt, "image": w.featured_image,
            "gallery": "\n".join(w.gallery or []), "url": w.link,
            "specs": "\n".join(f"{v} | {lab}" for v, lab in (w.specs or []) if v)}


def _product_sets(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import product_sets
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    have = set(session.scalars(select(ProductSheet.product_ref).where(ProductSheet.client_id == c.id)))
    rows = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "product"))
            if str(w.wp_id) not in have and w.featured_image]
    rows.sort(key=lambda w: (-int((w.gsc or {}).get("impr") or 0), -(w.modified_at or datetime.min.replace(
        tzinfo=timezone.utc)).timestamp()))
    for w in rows[:n]:
        impr = int((w.gsc or {}).get("impr") or 0)
        reason = (f"Sản phẩm có {impr} lượt hiện Google 28 ngày, chưa có bộ ảnh." if impr
                  else "Sản phẩm mới cập nhật trên web, chưa có bộ ảnh.")
        try:
            sheet = product_sets.create_set(session, user, c.id, product_dict(w))
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            run.notes.append(f"Bộ ảnh {w.title[:60]}: {e.message}")
            continue
        note = ""
        if not sheet.rows:  # bản đã lấy về chưa có thông số: hỏi lại trang sản phẩm trên web
            try:
                product_sets.refill_from_web(session, user, sheet.id)
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                note = e.message
        if sheet.rows:
            reason += f" Đã điền {len(sheet.rows)} dòng thông số từ web, anh đối chiếu rồi tick Đã xác nhận."
        t = _task(session, c, run.week, "BO_ANH", f"sheet:{sheet.id}", w.title, reason,
                  "Trang sản phẩm đủ ảnh sản phẩm + thông số; anh tick thông số đã xác nhận rồi duyệt.",
                  today + timedelta(days=DESIGN_DAYS), note=note)
        if t:
            run.made.append(t)
        session.commit()


# ---------- Chạy ----------

def run_client(session: Session, user: User, client_id: int, today: date | None = None, force: bool = False) -> Run:
    """Trưởng nhóm giao việc tuần kế hoạch cho một khách. Đội AI tắt thì không làm gì (trừ khi bấm tay, force)."""
    c = get_client(session, user, client_id)
    today = today or today_vn()
    run = Run(c, plan_week_of(today))
    if not (c.team_on or force):
        return run
    q = quota(c)
    _research(session, run, today)
    _seo(session, user, run)
    _featured(session, user, run, q["anh_dd"] - _count(session, c, run.week, "ANH_DD"), today)
    _product_sets(session, user, run, q["bo_anh"] - _count(session, c, run.week, "BO_ANH"), today)
    audit.log(session, user.id, "team.run", c.id, week=run.week.isoformat(), tasks=[t.id for t in run.made])
    session.commit()
    return run


def _count(session: Session, c: Client, week: date, kind: str) -> int:
    return len(session.scalars(select(TeamTask.id).where(TeamTask.client_id == c.id, TeamTask.week_start == week,
                                                         TeamTask.kind == kind)).all())


def run_all(session: Session, owner: User, today: date | None = None) -> list[Run]:
    ids = list(session.scalars(select(Client.id).where(Client.status == "ACTIVE", Client.team_on).order_by(Client.code)))
    return [run_client(session, owner, cid, today) for cid in ids]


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
    if not rid.isdigit():
        return t.status, t.note
    if kind == "content":
        i = session.get(ContentItem, int(rid))
        if i is None:
            return "BO", "Bài đã bị xóa."
        if i.status in ("APPROVED", "ON_WEB_DRAFT", "PUBLISHED"):
            return "XONG", ""
        if i.ai_status == "FAILED":
            return "LOI", i.ai_error[:300]
        if i.status in ("DRAFT", "TEAM_OK", "CLIENT_REVIEW", "CHANGES") and i.ai_status is None:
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
    return t.status, t.note


def refresh(session: Session, client_ids: list[int]) -> None:
    """Cập nhật trạng thái phiếu theo bài / phiếu ảnh thật (gọi khi mở trang và khi n8n hỏi việc)."""
    if not client_ids:
        return
    changed = False
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id.in_(client_ids), TeamTask.status.not_in(FINAL))):
        status, note = _state(session, t)
        if (status, note) != (t.status, t.note):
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


def save_settings(session: Session, user: User, client_id: int, form: dict) -> Client:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ đổi cài đặt Đội AI.", status=403)
    c = get_client(session, user, client_id)
    q = {}
    for k in QUOTA:
        raw = str(form.get(k, "")).strip()
        if not raw.isdigit() or int(raw) > QUOTA_MAX:
            raise BusinessError("BAD_QUOTA", f"{QUOTA_LABELS[k]}: nhập số từ 0 đến {QUOTA_MAX}.")
        q[k] = int(raw)
    weekly = str(form.get("weekly_posts", "")).strip()
    if not weekly.isdigit() or int(weekly) > 14:
        raise BusinessError("BAD_QUOTA", "Bài web mỗi tuần: nhập số từ 0 đến 14.")
    c.team_quota, c.weekly_posts = q, int(weekly)
    audit.log(session, user.id, "team.settings", c.id, quota=q, weekly_posts=c.weekly_posts)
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
    return {"content": f"/bai/{rid}", "media": f"/xuong-anh/{rid}", "sheet": f"/xuong-anh/bo/{rid}"}.get(kind, "")
