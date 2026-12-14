"""Trang Kết nối YouTube của khách (tự đăng video ngắn đã duyệt) và chỗ Google trả về sau khi cấp quyền, 14/12/2026."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import video_youtube as vyt
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import YT_PRIVACY, YT_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "youtube.jinja", user, http_status=http_status, client=client,
                  conn=vyt.connection(session, client.id), gbp=vyt.gbp_app(session, client.id),
                  redirect_uri=vyt.redirect_uri(), YT_STATUSES=YT_STATUSES, YT_PRIVACY=YT_PRIVACY,
                  has_key=bool(get_settings().youtube_api_key), **extra)


@router.get("/khach-hang/{client_id}/youtube", response_class=HTMLResponse)
def yt_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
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
        return RedirectResponse(f"/khach-hang/{client_id}/youtube?ok=" + quote(res or "Đã lưu."), status_code=303)
    return handler


def _checked(s, u, c, f):
    conn = vyt.check_now(s, u, c)
    return f"Đã kiểm tra: {YT_STATUSES.get(conn.status, conn.status)}." + (f" Kênh: {conn.channel_title}." if
                                                                          conn.channel_title else "")


router.post("/khach-hang/{client_id}/youtube/app")(_guard(lambda s, u, c, f: (
    vyt.save_app(s, u, c, f.get("oauth_client_id", ""), f.get("oauth_secret", ""), from_gbp=bool(f.get("dung_chung")))
    and "Đã lưu Client ID. Bấm Kết nối YouTube.")))
router.post("/khach-hang/{client_id}/youtube/dang-nhap")(_guard(lambda s, u, c, f: vyt.login_url(s, u, c)))
router.post("/khach-hang/{client_id}/youtube/kiem-tra")(_guard(_checked))
router.post("/khach-hang/{client_id}/youtube/che-do")(_guard(lambda s, u, c, f: (
    vyt.set_privacy(s, u, c, f.get("privacy", "")) and "Đã đổi chế độ hiển thị video đăng lên.")))
router.post("/khach-hang/{client_id}/youtube/ngat")(_guard(lambda s, u, c, f: (
    vyt.disconnect(s, u, c) or "Đã ngắt kết nối YouTube.")))


@router.get("/ket-noi/youtube/callback")
def yt_callback(request: Request, state: str = "", code: str = "", error: str = "",
                user: User = Depends(web_user), session: Session = Depends(get_session)):
    cid = state.split(".", 1)[0]
    back = f"/khach-hang/{cid}/youtube" if cid.isdigit() else "/khach-hang"
    try:
        conn = vyt.finish_login(session, user, state, code, error)
    except BusinessError as e:
        if e.status not in (400, 403):
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi=" + quote(e.message), status_code=303)
    if conn.status != "SAN_SANG":
        return RedirectResponse(f"{back}?loi=" + quote(conn.error), status_code=303)
    return RedirectResponse(f"{back}?ok=" + quote(f"Đã nối kênh YouTube \"{conn.channel_title}\"."), status_code=303)
