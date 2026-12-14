"""Trang Kết nối TikTok của khách (gửi video ngắn đã duyệt vào hộp thư TikTok), 14/12/2026.

Link trả về /ket-noi/tiktok/callback dùng chung với TikTok Shop (marketplace_views): state bắt đầu bằng "v" là của trang
này, còn lại chuyển cho TikTok Shop.
"""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import video_tiktok as vtt
from ..db import get_session
from ..errors import BusinessError
from ..models import TT_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "tiktok.jinja", user, http_status=http_status, client=client,
                  conn=vtt.connection(session, client.id), redirect_uri=vtt.redirect_uri(), TT_STATUSES=TT_STATUSES,
                  **extra)


@router.get("/khach-hang/{client_id}/tiktok", response_class=HTMLResponse)
def tt_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
            session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok[:500] or None, error=loi[:500] or None)


def _guard(fn):
    async def handler(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await form_data(request)
        try:
            res = fn(session, user, client_id, form)
        except BusinessError as e:
            if e.status not in (400, 403):
                raise
            session.rollback()
            return _page(request, session, user, client_id, http_status=e.status, error=e.message)
        if isinstance(res, str) and res.startswith("https://"):
            return RedirectResponse(res, status_code=303)
        return RedirectResponse(f"/khach-hang/{client_id}/tiktok?ok=" + quote(res or "Đã lưu."), status_code=303)
    return handler


def _checked(s, u, c, f):
    conn = vtt.check_now(s, u, c)
    return f"Đã kiểm tra: {TT_STATUSES.get(conn.status, conn.status)}." + (
        f" Tài khoản: {conn.display_name}." if conn.display_name else "")


router.post("/khach-hang/{client_id}/tiktok/app")(_guard(lambda s, u, c, f: (
    vtt.save_app(s, u, c, f.get("client_key", ""), f.get("client_secret", "")) and
    "Đã lưu Client key. Bấm Kết nối TikTok.")))
router.post("/khach-hang/{client_id}/tiktok/dang-nhap")(_guard(lambda s, u, c, f: vtt.login_url(s, u, c)))
router.post("/khach-hang/{client_id}/tiktok/kiem-tra")(_guard(_checked))
router.post("/khach-hang/{client_id}/tiktok/ten")(_guard(lambda s, u, c, f: (
    vtt.set_username(s, u, c, f.get("username", "")) and "Đã lưu tên TikTok.")))
router.post("/khach-hang/{client_id}/tiktok/ngat")(_guard(lambda s, u, c, f: (
    vtt.disconnect(s, u, c) or "Đã ngắt kết nối TikTok.")))


def video_callback(request: Request, state: str, code: str, error: str, user: User, session: Session):
    cid = state[len(vtt.STATE_MARK):].split(".", 1)[0]
    back = f"/khach-hang/{cid}/tiktok" if cid.isdigit() else "/khach-hang"
    try:
        conn = vtt.finish_login(session, user, state, code, error)
    except BusinessError as e:
        if e.status not in (400, 403):
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi=" + quote(e.message), status_code=303)
    name = f" \"{conn.display_name}\"" if conn.display_name else ""
    return RedirectResponse(f"{back}?ok=" + quote(f"Đã nối tài khoản TikTok{name}."), status_code=303)
