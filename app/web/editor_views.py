"""Trang trình sửa ảnh (/sua-anh/{mã ảnh}) và các nút AI sửa ảnh chạy trên Z2."""
import hashlib
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from .. import editor
from ..db import get_session
from ..errors import BusinessError
from ..image_render import DEFAULT_ACCENT, DEFAULT_PRIMARY
from ..images import MAX_UPLOAD, SIZE_GROUPS, SIZES
from ..models import User
from . import checked_form, render, web_user
from .image_views import _file

router = APIRouter(include_in_schema=False)
FONTS = Path(__file__).resolve().parent.parent / "fonts"
JS_VERSION = hashlib.sha1((Path(__file__).resolve().parent / "static" / "editor.js").read_bytes()).hexdigest()[:10]
FONT_FILES = {"regular": "BeVietnamPro-Regular.ttf", "bold": "BeVietnamPro-Bold.ttf",
              "extrabold": "BeVietnamPro-ExtraBold.ttf"}


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


@router.get("/sua-anh/{asset_id}", response_class=HTMLResponse)
def editor_page(request: Request, asset_id: int, phieu: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    ctx = editor.context(session, user, asset_id, _int(phieu))
    sizes = [{"key": k, "name": SIZES[k][0], "w": SIZES[k][1], "h": SIZES[k][2]}
             for keys in SIZE_GROUPS.values() for k in keys]
    brand = ctx["asset"].client.brand
    colors = [c for c in (brand.colors if brand else []) or [] if c][:4] or [DEFAULT_PRIMARY, DEFAULT_ACCENT]
    return render(request, "editor.jinja", user, sizes=sizes, max_upload=MAX_UPLOAD, colors=colors,
                  has_logo=bool(brand and brand.logo_file), js_version=JS_VERSION, **ctx)


async def _json(fn):
    """Nút trên trang sửa gọi bằng fetch: lỗi nghiệp vụ trả JSON để hiện ngay trên trang, không mở trang lỗi."""
    try:
        return await fn()
    except BusinessError as e:
        return JSONResponse({"error": e.message}, status_code=e.status)


@router.post("/sua-anh/{asset_id}/luu")
async def editor_save(request: Request, asset_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    async def run():
        form = await checked_form(request)
        mode = str(form.get("mode", "goc"))
        url = editor.save_edit(session, user, asset_id, await _file(form, "image"), str(form.get("note", "")),
                               _int(form.get("phieu")), mode if mode in editor.MODES else "goc")
        return JSONResponse({"url": url})
    return await _json(run)


async def _ai(request: Request, fn):
    async def run():
        form = await checked_form(request)
        data = await _file(form, "image")
        if not data:
            raise BusinessError("NO_FILE", "Chưa chọn lớp ảnh để AI sửa.")
        out = await run_in_threadpool(fn, data)
        return Response(out, media_type="image/png", headers={"Cache-Control": "no-store"})
    return await _json(run)


@router.post("/sua-anh/ai/tach-nen")
async def editor_cutout(request: Request, user: User = Depends(web_user)):
    return await _ai(request, editor.remove_background)


@router.post("/sua-anh/ai/lam-dep")
async def editor_enhance(request: Request, user: User = Depends(web_user)):
    return await _ai(request, editor.enhance)


@router.get("/font/{name}.ttf")
def font(name: str):
    """Font Be Vietnam Pro (đủ dấu tiếng Việt) cho chữ trong trình sửa, giống font máy ghép ảnh dùng."""
    if name not in FONT_FILES:
        raise BusinessError("NOT_FOUND", "Không có font này.", status=404)
    return FileResponse(FONTS / FONT_FILES[name], media_type="font/ttf",
                        headers={"Cache-Control": "public, max-age=604800"})
