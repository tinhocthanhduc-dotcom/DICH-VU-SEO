"""Trang Kết nối Facebook của khách, chỗ Facebook trả về sau khi cấp quyền, và nút Đăng lên Facebook ở trang bài."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import facebook, facebook_comments, facebook_messages, facebook_share
from ..models import FB_COMMENT_STATUSES, FB_MESSAGE_STATUSES
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from . import Page, form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    conn = facebook.connection(session, client.id)
    pages = []
    if user.is_owner and conn is not None and conn.user_token_enc and not conn.page_id:
        try:
            pages = facebook.list_pages(session, user, client.id)
            if not pages:
                extra["error"] = facebook.NO_PAGES
        except BusinessError as e:
            extra.setdefault("error", e.message)
    return render(request, "facebook.jinja", user, http_status=http_status, client=client, conn=conn,
                  ready=facebook.ready(conn), pages=pages, redirect_uri=facebook.redirect_uri(),
                  scopes=facebook.SCOPES, posts=Page(request, facebook.recent(session, client.id, limit=None), 20, param="trang_bai"),
                  shares=facebook_share.share_texts(session, facebook.recent(session, client.id, limit=200)),
                  comments=Page(request, facebook_comments.list_for(session, client.id, limit=None), 20, param="trang_bl"), FB_COMMENT_STATUSES=FB_COMMENT_STATUSES,
                  COMMENT_KINDS=facebook_comments.KINDS, max_hour=facebook_comments.MAX_PER_HOUR,
                  max_day=facebook_comments.MAX_PER_DAY,
                  messages=Page(request, facebook_messages.list_for(session, client.id, limit=None), 20, param="trang_tn"),
                  FB_MESSAGE_STATUSES=FB_MESSAGE_STATUSES, MESSAGE_KINDS=facebook_messages.KINDS,
                  in_window=facebook_messages.in_window, **extra)


@router.get("/khach-hang/{client_id}/facebook", response_class=HTMLResponse)
def facebook_page(request: Request, client_id: int, ok: str = "", loi: str = "", goi_y: str = "",
                  user: User = Depends(web_user), session: Session = Depends(get_session)):
    ads = facebook_share.ad_suggestions(session, client_id) if goi_y else None
    return _page(request, session, user, client_id, message=ok or None, error=loi or None, ads=ads)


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
        return RedirectResponse(f"/khach-hang/{client_id}/facebook?ok={res or 'Đã lưu.'}", status_code=303)
    return handler


router.post("/khach-hang/{client_id}/facebook/app")(_guard(lambda s, u, c, f: (
    facebook.save_app(s, u, c, f.get("app_id", ""), f.get("app_secret", "")) and "Đã lưu App ID. Bấm Kết nối Facebook.")))
router.post("/khach-hang/{client_id}/facebook/dang-nhap")(_guard(lambda s, u, c, f: facebook.login_url(s, u, c)))
router.post("/khach-hang/{client_id}/facebook/chon-trang")(_guard(lambda s, u, c, f: (
    facebook.choose_page(s, u, c, f.get("page_id", "")) and "Đã nối Page.")))
router.post("/khach-hang/{client_id}/facebook/ngat")(_guard(lambda s, u, c, f: (
    facebook.disconnect(s, u, c) or "Đã ngắt Facebook. App không đăng được nữa cho tới khi kết nối lại.")))


router.post("/khach-hang/{client_id}/facebook/tu-tra-loi")(_guard(lambda s, u, c, f: (
    facebook_comments.set_auto(s, u, c, f.get("on") == "1")
    or ("Đã bật tự trả lời bình luận." if f.get("on") == "1" else "Đã tắt tự trả lời: máy vẫn soạn, anh bấm Gửi."))))


router.post("/khach-hang/{client_id}/facebook/tu-tra-loi-tin")(_guard(lambda s, u, c, f: (
    facebook_messages.set_auto(s, u, c, f.get("on") == "1")
    or ("Đã bật tự trả lời tin nhắn." if f.get("on") == "1" else "Đã tắt tự trả lời tin nhắn: máy vẫn soạn, anh bấm Gửi."))))


@router.post("/khach-hang/{client_id}/facebook/tin-nhan/{message_id}/{action}")
async def message_act(request: Request, client_id: int, message_id: int, action: str, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        facebook_messages.act(session, user, message_id, action, form.get("reply", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, http_status=400, error=e.message)
    return RedirectResponse(f"/khach-hang/{client_id}/facebook?ok=Đã xong.#tin-nhan", status_code=303)


@router.post("/khach-hang/{client_id}/facebook/binh-luan/{comment_id}/{action}")
async def comment_act(request: Request, client_id: int, comment_id: int, action: str, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        facebook_comments.act(session, user, comment_id, action, form.get("reply", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, http_status=400, error=e.message)
    return RedirectResponse(f"/khach-hang/{client_id}/facebook?ok=Đã xong.#binh-luan", status_code=303)


@router.get("/ket-noi/facebook/callback")
def facebook_callback(request: Request, state: str = "", code: str = "", error: str = "",
                      user: User = Depends(web_user), session: Session = Depends(get_session)):
    cid = state.split(".", 1)[0]
    back = f"/khach-hang/{cid}/facebook" if cid.isdigit() else "/khach-hang"
    try:
        conn = facebook.finish_login(session, user, state, code, error)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi={e.message}", status_code=303)
    msg = f"Đã nối Page {conn.page_name}." if conn.page_id else "Đã đăng nhập Facebook."
    return RedirectResponse(f"{back}?ok={msg}", status_code=303)
