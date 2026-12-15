"""Ảnh trong nội dung bài (chèn từ Thư viện hoặc tải lên) và nút chọn ảnh đại diện."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .. import content as content_svc
from .. import inline_images
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from . import checked_form, web_user
from .content_views import _item_page
from .image_views import _file, _image_response

router = APIRouter(include_in_schema=False)


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


def _back(item_id: int, fields) -> str:
    """Quay về đúng khung vừa bấm: khung "Ảnh bìa Zalo" (bài Zalo OA) hoặc "Ảnh trong bài" (bài web)."""
    return f"/bai/{item_id}#anh-bia" if fields.get("back") == "anh-bia" else f"/bai/{item_id}#anh-trong-bai"


@router.post("/bai/{item_id}/chen-anh")
async def insert_image(request: Request, item_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    """Một form, hai nút: Chèn vào bài, hoặc Làm ảnh đại diện (cùng ảnh đã chọn / tải lên)."""
    form = await checked_form(request)
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    upload = await _file(form, "photo")
    asset_id = _int(fields.get("asset_id"))
    try:
        if fields.get("action") == "dai-dien":
            if not (asset_id or upload):  # không chọn ảnh mà bấm nút: báo lỗi, không lặng lẽ về "app tự chọn"
                raise BusinessError("NO_IMAGE", "Chọn một ảnh trong Thư viện hoặc tải ảnh lên.")
            inline_images.set_featured(session, user, item_id, asset_id=asset_id, upload=upload,
                                       alt=fields.get("alt", ""))
        else:
            inline_images.insert(session, user, item_id, asset_id, upload, fields.get("alt", ""),
                                 fields.get("position", inline_images.AUTO))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _item_page(request, session, user, item_id, http_status=400, inline_error=e.message,
                          inline_form=fields)
    return RedirectResponse(_back(item_id, fields), status_code=303)


@router.post("/bai/{item_id}/bo-anh")
async def remove_image(request: Request, item_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await checked_form(request)
    inline_images.remove(session, user, item_id, _int(form.get("asset_id")) or 0)
    return RedirectResponse(f"/bai/{item_id}#anh-trong-bai", status_code=303)


@router.post("/bai/{item_id}/ve-lai-anh")
async def redraw_image(request: Request, item_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await checked_form(request)
    try:
        inline_images.redraw(session, user, item_id, _int(form.get("asset_id")) or 0)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _item_page(request, session, user, item_id, http_status=400, inline_error=e.message)
    return RedirectResponse(f"/bai/{item_id}#anh-trong-bai", status_code=303)


@router.post("/bai/{item_id}/tu-chen-anh")
async def auto_fill_images(request: Request, item_id: int, user: User = Depends(web_user),
                           session: Session = Depends(get_session)):
    await checked_form(request)
    try:
        inline_images.fill_now(session, user, item_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _item_page(request, session, user, item_id, http_status=400, inline_error=e.message)
    return RedirectResponse(f"/bai/{item_id}#anh-trong-bai", status_code=303)


@router.post("/bai/{item_id}/dai-dien")
async def choose_featured(request: Request, item_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    form = await checked_form(request)
    try:
        inline_images.set_featured(session, user, item_id, ref=str(form.get("ref", "")))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _item_page(request, session, user, item_id, http_status=400, inline_error=e.message)
    return RedirectResponse(_back(item_id, form), status_code=303)


@router.get("/duyet/{token}/thu-vien/{asset_id}")
def review_body_image(request: Request, token: str, asset_id: int, session: Session = Depends(get_session)):
    """Ảnh trong bài trên trang khách duyệt (không cần đăng nhập): chỉ ảnh nằm trong bài đó."""
    request.state.web = True
    item = content_svc.item_by_token(session, token)
    a = inline_images.body_asset_ok(session, item, asset_id)
    if a is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy ảnh.", status=404)
    return _image_response(a.file)
