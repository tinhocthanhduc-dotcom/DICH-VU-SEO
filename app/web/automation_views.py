"""Trang Tự động: mọi công tắc máy tự làm ở một chỗ (rà soát màn hình Đợt 2)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import automation, health, publish_flow, scheduler, team
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


@router.get("/tu-dong", response_class=HTMLResponse)
def page(request: Request, ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    return render(request, "automation.jinja", user, o=automation.build(session, user), message=ok, error=loi,
                  AUTO_LABELS=team.AUTO_LABELS, AUTO_RANGE=team.AUTO_RANGE,
                  flow=publish_flow.status(session), FLOW_ALERT=publish_flow.ALERT_AFTER)


@router.get("/suc-khoe", response_class=HTMLResponse)
def health_page(request: Request, ok: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    return render(request, "health.jinja", user, h=health.build(session, user), message=ok, GRACE=scheduler.GRACE)


@router.post("/suc-khoe/hen-gio")
async def health_scheduler(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    on = form.get("bat") == "1"
    scheduler.set_enabled(session, user, on)
    msg = "Đã bật hẹn giờ trong app." if on else "Đã tắt hẹn giờ trong app: các lượt định kỳ chỉ chạy khi n8n gọi."
    return RedirectResponse("/suc-khoe?ok=" + quote(msg), status_code=303)


def _back(msg: str = "", err: str = "", client_id: int | None = None) -> RedirectResponse:
    anchor = f"#khach-{client_id}" if client_id else ""
    q = ("ok=" + quote(msg)) if msg else ("loi=" + quote(err))
    return RedirectResponse(f"/tu-dong?{q}{anchor}", status_code=303)


@router.post("/tu-dong/dung-het")
async def stop_all(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    if form.get("chac") != "1":
        return _back(err="Tick \"Tôi chắc chắn\" rồi bấm Dừng tất cả.")
    return _back(" ".join(automation.stop_all(session, user)))


@router.post("/tu-dong/{client_id}/{key}")
async def toggle(request: Request, client_id: int, key: str, user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    form = await form_data(request)
    on = form.get("on") == "1"
    try:
        if key == "tu-dang":
            team.save_auto(session, user, client_id, form)
            msg = "Đã lưu cài đặt tự đăng (phiên bản mới)."
        elif key == "nhap-cd":
            from .. import auto_campaigns
            s = auto_campaigns.save_settings(session, user, client_id, form.get("bat") == "1", form.get("so", "2"))
            msg = f"Đã bật tự tạo nháp chiến dịch, tối đa {s['per_week']} nháp/tuần." if s["on"] else "Đã tắt tự tạo nháp chiến dịch."
        elif key == "tra-loi-fb":
            from .. import facebook_comments
            facebook_comments.set_auto(session, user, client_id, on)
            msg = "Đã bật tự trả lời bình luận." if on else "Đã tắt tự trả lời: máy vẫn soạn, anh bấm Gửi."
        elif key == "tu-viet":
            automation.set_auto_write(session, user, client_id, on)
            msg = "Đã bật tự viết bài mới." if on else "Đã tắt tự viết: máy chỉ viết khi anh bấm."
        elif key == "doi-ai":
            team.set_on(session, user, client_id, on)
            msg = "Đã bật Đội AI giao việc hằng tuần." if on else "Đã tạm dừng Đội AI: không giao việc mới."
        else:
            raise BusinessError("NOT_FOUND", "Không có công tắc này.", status=404)
    except BusinessError as e:
        if e.status not in (400, 409):
            raise
        session.rollback()
        return _back(err=e.message, client_id=client_id)
    return _back(msg, client_id=client_id)
