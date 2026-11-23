"""Trang làm ảnh: ghép ảnh cho bài, xem, tải về (chỉ khi đã duyệt), logo khách, ảnh trên trang khách duyệt."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from .. import clients as client_svc
from .. import content as content_svc
from .. import image_jobs as job_svc
from .. import images as image_svc
from ..db import get_session
from ..errors import BusinessError
from ..models import ContentImage, User
from . import checked_form, templates, web_user
from .content_views import _item_page

router = APIRouter(include_in_schema=False)
templates.env.globals.update(IMAGE_TEMPLATES=image_svc.TEMPLATES, IMAGE_PICK=image_svc.PICKABLE, IMAGE_SIZES=image_svc.SIZES, size_name=image_svc.size_name,
                             SIZE_GROUPS=image_svc.SIZE_GROUPS,
                             IMAGE_DRAWABLE=job_svc.DRAWABLE, image_worker_note=job_svc.worker_note, image_wants_svg=job_svc.wants_svg,
                             can_download=image_svc.can_download)


async def _file(form, name: str) -> bytes | None:
    f = form.get(name)
    if isinstance(f, UploadFile) and f.filename:
        data = await f.read(image_svc.MAX_UPLOAD + 1)
        return data or None
    return None


def _image_response(rel: str, download_name: str | None = None) -> FileResponse:
    path = image_svc.path_of(rel)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File ảnh không còn trên máy chủ.", status=404)
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if download_name:
        return FileResponse(path, media_type="image/jpeg", filename=download_name, headers=headers)
    return FileResponse(path, media_type="image/png" if rel.endswith(".png") else "image/jpeg", headers=headers)


@router.post("/bai/{item_id}/anh")
async def image_create(request: Request, item_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await checked_form(request)
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    try:
        if fields.get("action") == "codex":
            job_svc.queue(session, user, item_id, fields.get("template", ""), form.getlist("sizes"),
                          fields.get("headline", ""), fields.get("subline", ""), fields.get("tag", ""),
                          fields.get("show_phone") == "1", fields.get("note", ""))
            return RedirectResponse(f"/bai/{item_id}#anh", status_code=303)
        reuse = fields.get("reuse_from", "")
        image_svc.create_images(
            session, user, item_id, fields.get("template", ""), form.getlist("sizes"), fields.get("headline", ""),
            fields.get("subline", ""), fields.get("tag", ""), fields.get("show_phone") == "1",
            await _file(form, "photo1"), await _file(form, "photo2"), int(reuse) if reuse.isdigit() else None)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _item_page(request, session, user, item_id, http_status=400, image_error=e.message, image_form=fields)
    return RedirectResponse(f"/bai/{item_id}#anh", status_code=303)


@router.post("/viec-anh/{job_id}/huy")
async def image_job_cancel(request: Request, job_id: int, user: User = Depends(web_user),
                           session: Session = Depends(get_session)):
    await checked_form(request)
    item = job_svc.cancel(session, user, job_id)
    return RedirectResponse(f"/bai/{item.id}#anh", status_code=303)


@router.post("/viec-anh/{job_id}/ve-lai")
async def image_job_retry(request: Request, job_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    await checked_form(request)
    item = job_svc.retry(session, user, job_id)
    return RedirectResponse(f"/bai/{item.id}#anh", status_code=303)


@router.post("/anh/{image_id}/xoa")
async def image_delete(request: Request, image_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    await checked_form(request)
    item = image_svc.delete_image(session, user, image_id)
    return RedirectResponse(f"/bai/{item.id}#anh", status_code=303)


@router.get("/anh/{image_id}")
def image_view(image_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    img, _ = image_svc.get_image(session, user, image_id)
    return _image_response(img.file)


@router.get("/anh/{image_id}/tai")
def image_download(image_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    img, item = image_svc.get_image(session, user, image_id)
    if not image_svc.can_download(item):
        raise BusinessError("NOT_APPROVED", "Bài và ảnh chưa được khách duyệt, chưa tải về để đăng được.", status=403)
    return _image_response(img.file, image_svc.download_name(img, item))


@router.get("/duyet/{token}/anh/{image_id}")
def review_image(request: Request, token: str, image_id: int, session: Session = Depends(get_session)):
    request.state.web = True
    item = content_svc.item_by_token(session, token)
    img = session.get(ContentImage, image_id)
    if img is None or img.content_id != item.id:
        raise BusinessError("NOT_FOUND", "Không tìm thấy ảnh.", status=404)
    return _image_response(img.file)


# ---------- Logo khách ----------

@router.get("/khach-hang/{client_id}/logo-hang/{maker}")
def maker_logo_view(client_id: int, maker: str, user: User = Depends(web_user),
                    session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    f = image_svc.maker_logo_file(client.brand, maker)
    if not f:
        raise BusinessError("NOT_FOUND", "Chưa có logo hãng này.", status=404)
    return _image_response(f)


@router.post("/khach-hang/{client_id}/logo-hang")
async def maker_logo_upload(request: Request, client_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    form = await checked_form(request)
    if form.get("remove"):
        image_svc.remove_maker_logo(session, user, client_id, str(form.get("remove")))
    else:
        data = await _file(form, "logo")
        if not data:
            raise BusinessError("NO_FILE", "Chưa chọn file logo hãng.")
        image_svc.save_maker_logo(session, user, client_id, str(form.get("maker", "")), data)
    return RedirectResponse(f"/khach-hang/{client_id}/thuong-hieu#logo-hang", status_code=303)


@router.get("/khach-hang/{client_id}/logo")
def logo_view(client_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    if not (client.brand and client.brand.logo_file):
        raise BusinessError("NOT_FOUND", "Khách chưa có logo.", status=404)
    return _image_response(client.brand.logo_file)


@router.post("/khach-hang/{client_id}/logo")
async def logo_upload(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await checked_form(request)
    if form.get("remove") == "1":
        image_svc.remove_logo(session, user, client_id)
    else:
        data = await _file(form, "logo")
        if not data:
            raise BusinessError("NO_FILE", "Chưa chọn file logo.")
        image_svc.save_logo(session, user, client_id, data)
    return RedirectResponse(f"/khach-hang/{client_id}/thuong-hieu", status_code=303)
