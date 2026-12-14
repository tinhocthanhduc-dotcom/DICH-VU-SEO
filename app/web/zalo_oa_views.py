"""Trang Kết nối Zalo OA của khách (tự đăng video ngắn đã duyệt thành bài viết video trên OA), 14/12/2026.

Có thêm 2 đường công khai (không cần đăng nhập): ảnh bìa video có chữ ký cho Zalo tải về, và tệp xác thực tên miền Zalo.
"""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import video_zalo as vzl
from .. import zalo_article as zart
from ..db import get_session
from ..errors import BusinessError
from ..models import ZL_ARTICLE_KINDS, ZL_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)
# Đường "/{tên}.html" bắt rộng nên tách router riêng, gắn cuối cùng ở app/main.py để không che đường khác.
verify_router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "zalo_oa.jinja", user, http_status=http_status, client=client,
                  conn=vzl.connection(session, client.id), redirect_uri=vzl.redirect_uri(), ZL_STATUSES=ZL_STATUSES,
                  **extra)


@router.get("/khach-hang/{client_id}/zalo-oa", response_class=HTMLResponse)
def zl_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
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
        return RedirectResponse(f"/khach-hang/{client_id}/zalo-oa?ok=" + quote(res or "Đã lưu."), status_code=303)
    return handler


def _checked(s, u, c, f):
    conn = vzl.check_now(s, u, c)
    return f"Đã kiểm tra: {ZL_STATUSES.get(conn.status, conn.status)}." + (f" OA: {conn.oa_name}." if conn.oa_name else "")


router.post("/khach-hang/{client_id}/zalo-oa/app")(_guard(lambda s, u, c, f: (
    vzl.save_app(s, u, c, f.get("app_id", ""), f.get("secret", "")) and "Đã lưu ID ứng dụng. Bấm Kết nối Zalo OA.")))
router.post("/khach-hang/{client_id}/zalo-oa/xac-thuc")(_guard(lambda s, u, c, f: (
    vzl.save_verify(s, u, c, f.get("verify_file", ""), f.get("verify_body", "")) and
    "Đã lưu tệp xác thực. Quay lại Zalo bấm Xác thực.")))
router.post("/khach-hang/{client_id}/zalo-oa/dang-nhap")(_guard(lambda s, u, c, f: vzl.login_url(s, u, c)))
router.post("/khach-hang/{client_id}/zalo-oa/kiem-tra")(_guard(_checked))
router.post("/khach-hang/{client_id}/zalo-oa/ngat")(_guard(lambda s, u, c, f: (
    vzl.disconnect(s, u, c) or "Đã ngắt kết nối Zalo OA.")))


# ---------- Bài viết OA (việc #9) ----------

def _list_page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "zalo_oa_articles.jinja", user, http_status=http_status, client=client,
                  conn=vzl.connection(session, client.id), rows=zart.articles(session, user, client.id),
                  sources=zart.web_sources(session, user, client.id), last=zart.last_sync(session, client.id),
                  KINDS=ZL_ARTICLE_KINDS, **extra)


@router.get("/khach-hang/{client_id}/zalo-oa/bai-viet", response_class=HTMLResponse)
def zl_articles(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _list_page(request, session, user, client_id, message=ok[:500] or None, error=loi[:500] or None)


def _list_guard(fn):
    async def handler(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await form_data(request)
        try:  # gọi Zalo (đọc tới 20 trang danh sách): chạy ở luồng riêng, không làm treo trang người khác
            res = await run_in_threadpool(fn, session, user, client_id, form)
        except BusinessError as e:
            if e.status not in (400, 403, 404):
                raise
            session.rollback()
            return _list_page(request, session, user, client_id, http_status=e.status, error=e.message)
        if not isinstance(res, str):  # bài mới soạn từ bài web: mở trang bài
            return RedirectResponse(f"/bai/{res.id}", status_code=303)
        return RedirectResponse(f"/khach-hang/{client_id}/zalo-oa/bai-viet?ok=" + quote(res), status_code=303)
    return handler


def _num(v) -> int:
    v = str(v or "")
    if not v.isdigit():
        raise BusinessError("NOT_FOUND", "Không thấy mục này. Tải lại trang rồi thử lại.", status=404)
    return int(v)


router.post("/khach-hang/{client_id}/zalo-oa/bai-viet/dong-bo")(_list_guard(lambda s, u, c, f: zart.sync_now(s, u, c)))
router.post("/khach-hang/{client_id}/zalo-oa/bai-viet/an-hien")(_list_guard(lambda s, u, c, f: zart.set_visible(
    s, u, c, _num(f.get("id")), f.get("show") == "1")))
router.post("/khach-hang/{client_id}/zalo-oa/bai-viet/tu-bai-web")(_list_guard(lambda s, u, c, f: zart.draft_from_web(
    s, u, c, _num(f.get("web_item_id")), f.get("planned_date", ""))))


@router.get("/cong-khai/zalo-bai-bia/{item_id}/{sig}.jpg")
def article_cover(item_id: int, sig: str, session: Session = Depends(get_session)):
    p = zart.cover_path(session, item_id, sig)
    if p is None:
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/ket-noi/zalo/callback")
def zl_callback(request: Request, state: str = "", code: str = "", oa_id: str = "",
                user: User = Depends(web_user), session: Session = Depends(get_session)):
    cid = state.split(".", 1)[0]
    back = f"/khach-hang/{cid}/zalo-oa" if cid.isdigit() else "/khach-hang"
    try:
        conn = vzl.finish_login(session, user, state, code, oa_id)
    except BusinessError as e:
        if e.status not in (400, 403):
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi=" + quote(e.message), status_code=303)
    name = f" \"{conn.oa_name}\"" if conn.oa_name else ""
    return RedirectResponse(f"{back}?ok=" + quote(f"Đã nối Zalo OA{name}."), status_code=303)


@router.get("/cong-khai/video-bia/{video_id}/{sig}.jpg")
def cover(video_id: int, sig: str, session: Session = Depends(get_session)):
    p = vzl.cover_path(session, video_id, sig)
    if p is None:
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@verify_router.get("/{name}.html")
def verifier(name: str, session: Session = Depends(get_session)):
    body = vzl.verify_file(session, f"{name}.html")
    if body is None:
        return Response(status_code=404)
    return HTMLResponse(body)
