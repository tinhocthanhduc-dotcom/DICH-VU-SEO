"""Trang Đội AI: phiếu Trưởng nhóm giao theo vai, bật/tạm dừng, hạn mức tuần, nút giao việc ngay."""
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import daily_posts, facebook, team
from ..db import get_session
from ..errors import BusinessError
from ..models import TEAM_KINDS, TEAM_ROLES, TEAM_STATUSES, User
from ..web_publish import today_vn
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)

LATER = {"MXH": "Tuần này chưa có bài web mới, sản phẩm cần quảng bá hay đánh giá chờ trả lời.",
         "VIDEO": "Làm khi có clip thật (Xưởng video)."}


def _page(request, session, user, khach: int | None, tuan: str = "", nguon: str = "", http_status: int = 200, **extra):
    rows = [c for c in client_svc.list_clients(session, user) if c.status != "ENDED"]
    client = next((c for c in rows if c.id == khach), None) if khach else None
    if client is None:
        client = next((c for c in rows if c.team_on), rows[0] if rows else None)
    ctx = dict(clients=rows, client=client, ROLES=TEAM_ROLES, KINDS=TEAM_KINDS, STATUSES=TEAM_STATUSES, LATER=LATER,
               QUOTA_LABELS=team.QUOTA_LABELS, today=today_vn(), late=team.late, link=team.link, can_undo=team.can_undo,
               from_one=team.from_one, **extra)
    if client is not None:
        team.refresh(session, [client.id])
        weeks = team.weeks(session, client.id)
        try:
            week = date.fromisoformat(tuan) if tuan else (weeks[0] if weeks else team.plan_week_of(today_vn()))
        except ValueError:
            week = weeks[0] if weeks else team.plan_week_of(today_vn())
        tasks = team.tasks(session, client.id, week)
        one_ids = {t.id for t in tasks if team.from_one(t)}
        nguon = nguon if nguon in ("one", "app") else ""
        shown = [t for t in tasks if not nguon or (t.id in one_ids) == (nguon == "one")]
        ctx.update(auto=team.auto(client), AUTO_LABELS=team.AUTO_LABELS, brief=team.brief(session, client, week),
                   due=lambda t: team.due_at(session, t, client) if team.auto(client)["tu_dang"]
                   and client.package == "NOI_BO" else None, AUTO_KINDS=team.AUTO_KINDS,
                   fb_days=team.fb_days(client), fb_time=facebook.post_time_text(client),
                   fb_week=team.fb_per_week(client), fb_cap=team.fb_cap(client), FB_WEEK_MAX=team.FB_WEEK_MAX,
                   DAILY=[(k, daily_posts.LABELS[ch], daily_posts.per_week(client, ch),
                           daily_posts.connected(session, client.id, ch)) for ch, k in daily_posts.KEYS.items()],
                   fb_extra=len(team.fb_extra(session, client)), WEEKDAYS=team.WEEKDAYS, QUOTA_MAX=team.QUOTA_MAX,
                   week=week, weeks=weeks, quota=team.quota(client), next_week=team.plan_week_of(today_vn()),
                   nguon=nguon, n_one=len(one_ids), n_all=len(tasks), by_role={r: [t for t in shown if t.role == r] for r in TEAM_ROLES},
                   count={s: sum(1 for t in tasks if t.status == s) for s in TEAM_STATUSES})
    return render(request, "team.jinja", user, http_status=http_status, **ctx)


@router.get("/doi-ai", response_class=HTMLResponse)
def team_page(request: Request, khach: int | None = None, tuan: str = "", ok: str = "", loi: str = "", nguon: str = "",
              user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _page(request, session, user, khach, tuan, nguon, message=ok, error=loi)


@router.post("/doi-ai/{client_id}/{action}")
async def team_action(request: Request, client_id: int, action: str, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        if action == "bat":
            team.set_on(session, user, client_id, True)
            msg = "Đã bật Đội AI. Sáng Thứ 2 Trưởng nhóm tự giao việc, hoặc bấm Giao việc ngay."
        elif action == "tam-dung":
            team.set_on(session, user, client_id, False)
            msg = "Đã tạm dừng Đội AI: Trưởng nhóm không giao việc mới. Việc đang làm vẫn chạy tiếp."
        elif action == "cai-dat":
            team.save_settings(session, user, client_id, form)
            msg = "Đã lưu hạn mức tuần."
        elif action == "bo-fb-du":
            n = team.drop_fb_extra(session, user, client_id)
            msg = f"Đã bỏ {n} bài Facebook dư. Cần lại bài nào thì bấm Lấy lại ở Lịch nội dung."
        elif action == "giao-viec":
            if not user.is_owner:
                raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ cho Trưởng nhóm giao việc.", status=403)
            r = team.run_client(session, user, client_id, force=True)
            msg = f"Trưởng nhóm đã giao {len(r.made)} việc mới cho tuần {r.week:%d/%m}." + (
                " " + " ".join(r.notes) if r.notes else "")
        elif action in ("hoan", "bo-hoan"):
            team.set_hold(session, user, int(form.get("id", "0") or 0), action == "hoan")
            msg = ("Đã hoãn: việc này không tự đăng, chờ anh duyệt tay." if action == "hoan"
                   else "Đã bỏ hoãn: Zalo sẽ báo lại trước khi tự đăng.")
        elif action == "go-bai":
            t = team.undo_auto(session, user, int(form.get("id", "0") or 0))
            msg = f"Đã gỡ \"{t.title}\". Bài về Nháp, chờ anh duyệt tay nếu muốn đăng lại."
        elif action == "xong-phieu":
            team.finish(session, user, int(form.get("id", "0") or 0))
            msg = "Đã ghi xong việc."
        elif action == "bo-phieu":
            team.skip(session, user, int(form.get("id", "0") or 0))
            msg = "Đã bỏ phiếu."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return RedirectResponse(f"/doi-ai?khach={client_id}&loi=" + quote(e.message), status_code=303)
    week = form.get("tuan", "")
    return RedirectResponse(f"/doi-ai?khach={client_id}" + (f"&tuan={week}" if week and action in ("bo-phieu", "xong-phieu", "hoan", "bo-hoan") else "")
                            + "&ok=" + quote(msg), status_code=303)
