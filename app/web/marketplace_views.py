"""Trang Sàn TMĐT (Shopee, TikTok Shop) chỉ đọc: tải file đơn, kết nối API, danh sách sản phẩm sàn so với app quản lý."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import clients as client_svc
from .. import marketplace as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import MARKETPLACES, User
from . import Page, checked_form, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    conns = {ch: svc.connection(session, client.id, ch) for ch in MARKETPLACES}
    rows = svc.products_for(session, client.id)
    return render(request, "marketplace.jinja", user, http_status=http_status, client=client, conns=conns,
                  ready={ch: svc.ready(c) for ch, c in conns.items()}, MARKETPLACES=MARKETPLACES,
                  redirect={ch: svc.redirect_uri(ch) for ch in MARKETPLACES}, stats=svc.summary(session, client.id),
                  products=Page(request, rows, 50), mismatch=svc.mismatch,
                  n_mismatch=sum(1 for r in rows if svc.mismatch(r)), **extra)


@router.get("/khach-hang/{client_id}/san", response_class=HTMLResponse)
def market_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok or None, error=loi or None)


@router.post("/khach-hang/{client_id}/san/{channel}/{action}")
async def market_action(request: Request, client_id: int, channel: str, action: str, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    client_svc.get_client(session, user, client_id)
    form = await checked_form(request)
    f = {k: v for k, v in form.items() if isinstance(v, str)}
    ch = channel.upper()
    try:
        if action == "app":
            svc.save_app(session, user, client_id, ch, f.get("app_id", ""), f.get("app_secret", ""), f.get("service_id", ""))
            msg = "Đã lưu. Bấm Kết nối shop."
        elif action == "dang-nhap":
            return RedirectResponse(svc.login_url(session, user, client_id, ch), status_code=303)
        elif action == "doc":
            msg = f"Đã đọc {MARKETPLACES.get(ch, ch)}. " + svc.sync_now(session, user, client_id, ch)
        elif action == "ngat":
            svc.disconnect(session, user, client_id, ch)
            msg = "Đã ngắt. App không đọc đơn sàn này nữa cho tới khi kết nối lại."
        elif action == "file":
            up = form.get("file")
            if not isinstance(up, UploadFile) or not up.filename:
                raise BusinessError("NO_FILE", "Chưa chọn file.", status=400)
            r = svc.import_file(session, user, client_id, ch, up.filename, await up.read())
            msg = (f"Đã đọc {r['tong']} đơn {MARKETPLACES[ch]}: {r['moi']} mới, {r['cap_nhat']} cập nhật"
                   + (f", {r['erp']} đơn app quản lý đã có (không đếm đôi)" if r["erp"] else "") + ".")
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, http_status=400, error=e.message)
    return RedirectResponse(f"/khach-hang/{client_id}/san?ok=" + quote(msg), status_code=303)


def _callback(channel: str):
    def handler(request: Request, state: str = "", code: str = "", shop_id: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
        cid = state.split(".", 1)[0]
        back = f"/khach-hang/{cid}/san" if cid.isdigit() else "/khach-hang"
        try:
            conn = svc.finish_login(session, user, channel, state, code, shop_id)
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return RedirectResponse(f"{back}?loi=" + quote(e.message), status_code=303)
        return RedirectResponse(f"{back}?ok=" + quote(f"Đã nối shop {conn.shop_name or conn.shop_id}. Bấm Đọc ngay để "
                                                      "lấy đơn 30 ngày gần nhất."), status_code=303)
    return handler


router.get("/ket-noi/shopee/callback")(_callback("SHOPEE"))
_shop_tiktok = _callback("TIKTOK")


@router.get("/ket-noi/tiktok/callback")
def tiktok_callback(request: Request, state: str = "", code: str = "", shop_id: str = "", error: str = "",
                    user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Dùng chung với kết nối TikTok đăng video (state bắt đầu bằng "v", app/web/tiktok_views.py), 14/12/2026."""
    from ..video_tiktok import is_video_state
    if is_video_state(state):
        from .tiktok_views import video_callback
        return video_callback(request, state, code, error, user, session)
    return _shop_tiktok(request, state=state, code=code, shop_id=shop_id, user=user, session=session)
