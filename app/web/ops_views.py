"""Trung tâm điều hành (Growth OS Đợt 4, D4-4): thẻ chiến dịch, hàng chờ duyệt chung, cảnh báo, chi phí AI."""
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import campaigns, content, ops_center, team
from ..db import get_session
from ..errors import BusinessError
from ..models import CAMPAIGN_STATUSES, PLAN_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


@router.get("/dieu-hanh", response_class=HTMLResponse)
def page(request: Request, ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    from ..dashboard import REMIND_AFTER_DAYS
    from ..models import CHANNELS, CONTENT_STATUSES, MEDIA_STATUSES
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    o = ops_center.build(session, user, now=now, base_url=str(request.base_url).rstrip("/"))
    from .. import don_dep, one_sync
    don_n = o.decide_count + sum(g.total for g in don_dep.groups(session, don_dep._clients(session, user), now))
    return render(request, "ops.jinja", user, o=o, t=o.today, now=now, one_on=one_sync.enabled(), don_n=don_n,
                  monday=now.astimezone(don_dep.VN).weekday() == 0,
                  CAMPAIGN_STATUSES=CAMPAIGN_STATUSES, PLAN_STATUSES=PLAN_STATUSES, message=ok, error=loi,
                  CONTENT_STATUSES=CONTENT_STATUSES, CHANNELS=CHANNELS, MEDIA_STATUSES=MEDIA_STATUSES,
                  remind_after=REMIND_AFTER_DAYS, quick_min=ops_center.QUICK_MIN_SEO,
                  last_month=(now.date().replace(day=1) - timedelta(days=1)).strftime("%Y-%m"))


@router.post("/dieu-hanh/{kind}/{item_id}/{action}")
async def act(kind: str, item_id: int, action: str, request: Request, user: User = Depends(web_user),
              session: Session = Depends(get_session)):
    """Nút trên thẻ hàng chờ: gọi đúng hàm nghiệp vụ của từng loại (kiểm quyền, kiểm trạng thái như trang gốc)."""
    form = await form_data(request)
    try:
        if kind == "bai" and action == "duyet":
            item = content.get_item(session, user, item_id)
            from ..seo_score import score_draft
            scored = score_draft(item)
            if scored and scored[0] < ops_center.QUICK_MIN_SEO:
                raise BusinessError("LOW_SEO", f"\"{item.title}\" mới {scored[0]}/100 điểm SEO: mở bài sửa trước "
                                    "(hoặc duyệt ở trang bài nếu anh vẫn muốn đăng).")
            if item.client.package == "NOI_BO":
                content.approve_and_publish(session, user, item_id, manual=True)
                msg = f"Đã duyệt và đăng \"{item.title}\"."
            else:
                content.team_approve(session, user, item_id, manual=True)
                msg = f"Nhóm đã duyệt \"{item.title}\", chờ gửi khách."
        elif kind == "google" and action == "da-dang":
            msg = _google_posted(session, user, item_id)
        elif kind == "google" and action == "dang-api":
            from .. import google_posts
            msg = google_posts.post(session, user, item_id)
        elif kind == "phieu" and action in ("hoan", "bo-hoan"):
            team.set_hold(session, user, item_id, action == "hoan")
            msg = "Đã hoãn: việc này không tự đăng." if action == "hoan" else "Đã bỏ hoãn: Zalo sẽ báo lại trước khi tự đăng."
        elif kind == "phieu" and action == "tu-choi":
            team.skip(session, user, item_id)
            msg = "Đã bỏ phiếu."
        elif kind == "phieu" and action == "duyet-301":
            from .. import dup_fix
            from ..models import TeamTask
            t = session.get(TeamTask, item_id)
            if t is None or t.kind != "CHUYEN_301" or not t.ref.startswith("dup:"):
                raise BusinessError("NOT_FOUND", "Không thấy phiếu gộp bài này.", status=404)
            r = dup_fix.approve_redirect(session, user, int(t.ref.split(":")[1]))
            msg = f"Đã chuyển hướng 301 {r.redirect['tu']} → {r.redirect['den']}, bài yếu về nháp (có Hoàn tác ở trang Bài trùng)."
        elif kind == "nhap-cd" and action == "chay":
            from .. import auto_campaigns
            msg = " ".join(auto_campaigns.run(session, user, item_id))
        elif kind == "ke-hoach" and action == "duyet":
            p = campaigns.approve_plan(session, user, item_id)
            msg = f"Đã duyệt kế hoạch phiên bản {p.version}."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status not in (400, 403, 409):
            raise
        session.rollback()
        return RedirectResponse(_back(form) + "?loi=" + quote(e.message), status_code=303)
    return RedirectResponse(_back(form) + "?ok=" + quote(msg), status_code=303)


def _back(form: dict) -> str:
    """Thẻ bấm từ màn Dọn 15 phút thì quay về đó, còn lại về Điều hành."""
    from .. import don_dep
    return don_dep.URL if form.get("ve") == "don" else "/dieu-hanh"


# ---------- Dọn 15 phút (anh chốt 11/12/2026): một màn gom mọi việc chờ anh, sáng Thứ 2 Zalo nhắc ----------

@router.get("/dieu-hanh/don-15-phut", response_class=HTMLResponse)
def don_page(request: Request, ok: str = "", loi: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    from .. import don_dep
    now = datetime.now(timezone.utc)
    d = don_dep.build(session, user, now=now)
    return render(request, "don.jinja", user, d=d, now=now, message=ok, error=loi, ve="don",
                  quick_min=ops_center.QUICK_MIN_SEO)


@router.post("/dieu-hanh/don/nhom/{key}/bo")
async def don_bulk(key: str, request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import don_dep
    await form_data(request)
    try:
        msg = don_dep.bulk(session, user, key)
    except BusinessError as e:
        if e.status not in (400, 409):  # 403 (không đủ quyền) về trang lỗi, như mọi đường khác
            raise
        session.rollback()
        return RedirectResponse(don_dep.URL + "?loi=" + quote(e.message), status_code=303)
    return RedirectResponse(don_dep.URL + "?ok=" + quote(msg), status_code=303)


@router.post("/dieu-hanh/don/{kind}/{item_id}/{action}")
async def don_act(kind: str, item_id: int, action: str, request: Request, user: User = Depends(web_user),
                  session: Session = Depends(get_session)):
    from .. import don_dep
    await form_data(request)
    try:
        msg = don_dep.act(session, user, kind, item_id, action)
    except BusinessError as e:
        if e.status not in (400, 409):  # 403 (không đủ quyền) về trang lỗi, như mọi đường khác
            raise
        session.rollback()
        return RedirectResponse(don_dep.URL + "?loi=" + quote(e.message) + f"#d-{kind}-{item_id}", status_code=303)
    return RedirectResponse(don_dep.URL + "?ok=" + quote(msg), status_code=303)


def _google_posted(session, user, item_id: int) -> str:
    """Bài Google Business anh đã chép lên Google Maps: duyệt (nếu còn nháp) rồi ghi Đã đăng tay."""
    item = content.get_item(session, user, item_id)
    if item.channel != "GOOGLE":
        raise BusinessError("NOT_FOUND", "Không phải bài Google Business.", status=404)
    if item.status == "DRAFT":
        if item.client.package != "NOI_BO":
            raise BusinessError("NOT_INTERNAL", "Bài của khách ngoài: duyệt ở trang bài (Nhóm duyệt rồi khách duyệt).")
        content.approve_and_publish(session, user, item_id, post_social=False, manual=True)
    content.mark_published(session, user, item_id, "Đăng tay lên Google Business")
    return f"Đã ghi đã đăng \"{item.title}\" lên Google."


# ---------- Tự đăng hoàn toàn, Đợt 1: công tắc Dừng + link Hoãn từ tin Zalo ----------

@router.post("/dieu-hanh/tu-dang/{action}")
async def switch(action: str, request: Request, user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    from .. import autopublish_switch as sw
    await form_data(request)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ dừng / bật lại tự đăng.", status=403)
    if action == "dung":
        sw.stop(session, user, f"{user.full_name} bấm Dừng ở trang Điều hành.")
        msg = "Đã DỪNG tự đăng: không báo trước, không đăng gì cho tới khi anh bấm Bật lại."
    elif action == "bat":
        sw.resume(session, user)
        msg = "Đã bật lại tự đăng theo chính sách từng khách. Việc nào cũng được Zalo báo trước rồi mới đăng."
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    return RedirectResponse("/dieu-hanh?ok=" + quote(msg), status_code=303)


def _link_page(request: Request, title: str, text: str, action: str = "", button: str = "", done: bool = False,
               http_status: int = 200) -> HTMLResponse:
    return render(request, "tu_dang_link.jinja", None, http_status=http_status, title=title, text=text,
                  action=action, button=button, done=done)


def _bad_link(request: Request) -> HTMLResponse:
    return _link_page(request, "Link không đúng", "Link này không đúng hoặc đã bị sửa. Anh mở app để hoãn / dừng.",
                      http_status=403)


@router.get("/hoan/{task_id}", response_class=HTMLResponse)
def hold_page(task_id: int, request: Request, k: str = "", session: Session = Depends(get_session)):
    """Mở từ tin Zalo: hỏi lại một lần (để máy xem trước link của Zalo không tự bấm), không cần đăng nhập."""
    from .. import autopublish_switch as sw
    from ..models import TeamTask
    if not sw.check("hoan", task_id, k):
        return _bad_link(request)
    t = session.get(TeamTask, task_id)
    if t is None:
        return _link_page(request, "Không thấy việc", "Việc này không còn nữa.")
    if t.hold or t.status != "CHO_DUYET":
        return _link_page(request, "Đã xong", f"\"{t.title}\" đã hoãn hoặc không còn chờ tự đăng.", done=True)
    return _link_page(request, "Hoãn tự đăng", f"Hoãn \"{t.title}\"? Việc này sẽ không tự đăng, chờ anh duyệt tay "
                      "trong app.", action=f"/hoan/{task_id}?k={k}", button="Hoãn, không tự đăng")


@router.post("/hoan/{task_id}", response_class=HTMLResponse)
def hold_do(task_id: int, request: Request, k: str = "", session: Session = Depends(get_session)):
    from .. import audit, autopublish_switch as sw
    from ..models import TeamTask
    if not sw.check("hoan", task_id, k):
        return _bad_link(request)
    t = session.get(TeamTask, task_id)
    if t is None:
        return _link_page(request, "Không thấy việc", "Việc này không còn nữa.")
    t.hold = True
    audit.log(session, None, "team.hold", t.client_id, task_id=t.id, via="zalo_link")
    session.commit()
    return _link_page(request, "Đã hoãn", f"Đã hoãn \"{t.title}\": không tự đăng. Khi nào muốn đăng, anh duyệt tay "
                      "trong app.", done=True)


@router.get("/hoan-chien-dich/{campaign_id}", response_class=HTMLResponse)
def hold_campaign_page(campaign_id: int, request: Request, k: str = "", session: Session = Depends(get_session)):
    """Mở từ tin Zalo "máy sẽ tự Chạy": hỏi lại một lần rồi mới hoãn, không cần đăng nhập."""
    from .. import auto_campaigns
    from ..models import Campaign
    if not auto_campaigns.check_hold_link(campaign_id, k):
        return _bad_link(request)
    c = session.get(Campaign, campaign_id)
    if c is None or c.status != "NHAP":
        return _link_page(request, "Không còn nháp", "Nháp này đã chạy hoặc đã bỏ.", done=True)
    if (c.auto or {}).get("hold"):
        return _link_page(request, "Đã hoãn", f"\"{c.name}\" đã hoãn rồi, máy không tự Chạy.", done=True)
    return _link_page(request, "Hoãn tự chạy", f"Hoãn \"{c.name}\"? Máy sẽ không tự Chạy nháp này, anh mở app bấm "
                      "Chạy tay khi muốn.", action=f"/hoan-chien-dich/{campaign_id}?k={k}", button="Hoãn, không tự chạy")


@router.post("/hoan-chien-dich/{campaign_id}", response_class=HTMLResponse)
def hold_campaign_do(campaign_id: int, request: Request, k: str = "", session: Session = Depends(get_session)):
    from .. import auto_campaigns
    from ..errors import BusinessError
    if not auto_campaigns.check_hold_link(campaign_id, k):
        return _bad_link(request)
    try:
        c = auto_campaigns.set_hold(session, None, campaign_id, True, via="zalo_link")
    except BusinessError:
        session.rollback()
        return _link_page(request, "Không còn nháp", "Nháp này đã chạy hoặc đã bỏ.", done=True)
    return _link_page(request, "Đã hoãn", f"Đã hoãn \"{c.name}\": máy không tự Chạy. Khi nào muốn chạy, anh bấm "
                      "Chạy trong app.", done=True)


@router.get("/dung-tu-dang", response_class=HTMLResponse)
def stop_page(request: Request, k: str = "", session: Session = Depends(get_session)):
    from .. import autopublish_switch as sw
    if not sw.check("dung", "", k):
        return _bad_link(request)
    if sw.stopped(session):
        return _link_page(request, "Đang dừng", "Tự đăng đang dừng rồi. Bật lại ở trang Điều hành.", done=True)
    return _link_page(request, "Dừng hết tự đăng", "Dừng toàn bộ tự đăng? App sẽ không báo trước, không đăng gì cho "
                      "tới khi anh bấm Bật lại ở trang Điều hành.", action=f"/dung-tu-dang?k={k}",
                      button="Dừng hết tự đăng")


@router.post("/dung-tu-dang", response_class=HTMLResponse)
def stop_do(request: Request, k: str = "", session: Session = Depends(get_session)):
    from .. import autopublish_switch as sw
    if not sw.check("dung", "", k):
        return _bad_link(request)
    if not sw.stopped(session):
        sw.stop(session, None, "Anh bấm Dừng từ tin Zalo.")
    return _link_page(request, "Đã dừng", "Đã DỪNG tự đăng. Bật lại ở trang Điều hành khi anh muốn.", done=True)
