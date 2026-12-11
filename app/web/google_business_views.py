"""Trang Kết nối Google Business của khách và chỗ Google trả về sau khi cấp quyền."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import google_business as gbp
from ..db import get_session
from ..errors import BusinessError
from ..models import GBP_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, locations=None, **extra):
    client = client_svc.get_client(session, user, client_id)
    conn = gbp.connection(session, client.id)
    if locations is None and user.is_owner and conn is not None and conn.status == "CHON_DIA_DIEM":
        try:
            locations = gbp.check_now(session, user, client.id)
        except BusinessError as e:
            extra.setdefault("error", e.message)
    return render(request, "google_business.jinja", user, http_status=http_status, client=client, conn=conn,
                  locations=locations or [], redirect_uri=gbp.redirect_uri(), APIS=gbp.APIS,
                  GBP_STATUSES=GBP_STATUSES, **extra)


@router.get("/khach-hang/{client_id}/google-business", response_class=HTMLResponse)
def gbp_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok or None, error=loi or None)


def _guard(fn):
    async def handler(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await form_data(request)
        try:
            res = fn(session, user, client_id, form)
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return _page(request, session, user, client_id, http_status=400, error=e.message)
        if isinstance(res, str) and res.startswith("https://"):
            return RedirectResponse(res, status_code=303)
        return RedirectResponse(f"/khach-hang/{client_id}/google-business?ok=" + quote(res or "Đã lưu."), status_code=303)
    return handler


def _checked(s, u, c, f):
    gbp.check_now(s, u, c)
    conn = gbp.connection(s, c)
    return f"Đã kiểm tra: {GBP_STATUSES.get(conn.status, conn.status)}."


router.post("/khach-hang/{client_id}/google-business/app")(_guard(lambda s, u, c, f: (
    gbp.save_app(s, u, c, f.get("oauth_client_id", ""), f.get("oauth_secret", ""))
    and "Đã lưu Client ID. Bấm Kết nối Google.")))
router.post("/khach-hang/{client_id}/google-business/dang-nhap")(_guard(lambda s, u, c, f: gbp.login_url(s, u, c)))
router.post("/khach-hang/{client_id}/google-business/kiem-tra")(_guard(_checked))
router.post("/khach-hang/{client_id}/google-business/chon")(_guard(lambda s, u, c, f: (
    gbp.choose_location(s, u, c, f.get("location", "")) and "Đã chọn địa điểm.")))
router.post("/khach-hang/{client_id}/google-business/ngat")(_guard(lambda s, u, c, f: (
    gbp.disconnect(s, u, c) or "Đã ngắt Google Business.")))


@router.get("/ket-noi/google-business/callback")
def gbp_callback(request: Request, state: str = "", code: str = "", error: str = "",
                 user: User = Depends(web_user), session: Session = Depends(get_session)):
    cid = state.split(".", 1)[0]
    back = f"/khach-hang/{cid}/google-business" if cid.isdigit() else "/khach-hang"
    try:
        conn = gbp.finish_login(session, user, state, code, error)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi=" + quote(e.message), status_code=303)
    return RedirectResponse(f"{back}?ok=" + quote(f"Đã đăng nhập Google. Trạng thái: {GBP_STATUSES[conn.status]}."),
                            status_code=303)
