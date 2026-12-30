"""Cổng tải lên trong mạng cửa hàng: app riêng, chạy ở tiến trình riêng trên Z2 cổng 8025 (docs/CONG-TAI-LEN-NOI-BO.md).

    uvicorn app.upload_gate:app --host 0.0.0.0 --port 8000      (KHÔNG bật --proxy-headers)

Chỉ có: trang nhập mã / trang tải ảnh-video (GET /), nhận mã (POST /vao), nhận từng phần 8 MB (POST /phan, dùng lại
app/field_media.receive_chunk của trang "Tải ảnh, video chụp thật"), báo xong một đợt sản phẩm / ảnh cho bài viết (POST /dot-xong),
video thành phẩm vào đúng mục Video ngắn (POST /video-thanh-pham/phan, 2 MB một phần), script máy dựng đẩy video theo mã
VID-<id> bằng khóa VIDEO_PUSH_TOKEN (GET /api/video/VID-<id>, POST /api/video/VID-<id>/phan), thoát (POST /thoat) và file CSS/logo. Mọi đường
khác trả 404. Không có route nào của app chính ở đây, nên dù lộ mã cũng không mở được trang nào khác.
"""
from __future__ import annotations

import hmac
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import field_media
from . import video_thanh_pham as vtp
from .post_photos import batch_finish
from . import lan_upload as lan
from .db import get_session
from .errors import BusinessError
from .images import MAX_UPLOAD

log = logging.getLogger(__name__)
HERE = Path(__file__).parent / "web"
templates = Jinja2Templates(directory=HERE / "templates")
# Cùng mã phiên bản CSS với app chính: cập nhật Z2 là điện thoại tải CSS/JS mới.
from .web import templates as _app_templates  # noqa: E402
templates.env.globals["css_version"] = _app_templates.env.globals["css_version"]

app = FastAPI(title="Tải lên cửa hàng", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def lan_only(request: Request, call_next):
    """Chỉ máy trong mạng cửa hàng, nói thẳng với Z2 (không qua Cloudflare/proxy)."""
    host = request.client.host if request.client else ""
    if lan.via_proxy(request.headers) or not lan.ip_allowed(host):
        return PlainTextResponse("Trang này chỉ mở được bằng Wi-Fi trong cửa hàng.", status_code=403)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _set_cookie(response, token: str) -> None:
    # http trong mạng nội bộ nên không đặt Secure; Strict để trang khác không gửi form thay điện thoại.
    response.set_cookie(lan.COOKIE, token, httponly=True, samesite="strict", secure=False,
                        max_age=lan.TOKEN_DAYS * 86400)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, session: Session = Depends(get_session)):
    token = request.cookies.get(lan.COOKIE)
    who = lan.from_token(session, token)
    if who is None:
        resp = templates.TemplateResponse(request, "lan_gate.jinja", {"step": "code", "error": ""})
        if token:
            resp.delete_cookie(lan.COOKIE)
        return resp
    row, user, client = who
    return templates.TemplateResponse(request, "lan_gate.jinja", {
        "step": "upload", "code": row, "user": user, "client": client, "csrf": lan.csrf_of(token),
        "products": field_media.product_names(session, client.id),
        "shots": field_media.shot_list(session, client.id),
        "SCENES": field_media.SCENES, "SERVICES": field_media.SERVICES, "DISTRICTS": field_media.DISTRICTS,
        "CHUNK": field_media.CHUNK, "PHOTO_MAX": MAX_UPLOAD, "VIDEO_MAX": field_media.VIDEO_MAX,
        "video_ok": field_media.ffmpeg_ok(),
        "videos": vtp.lan_choices(session, client.id), "VTP_CHUNK": vtp.CHUNK, "VTP_MAX": vtp.MAX_BYTES})


@app.post("/vao")
async def enter(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    try:
        row = lan.check_code(session, _ip(request), str(form.get("code", ""))[:40])
    except BusinessError as e:
        session.rollback()
        return templates.TemplateResponse(request, "lan_gate.jinja", {"step": "code", "error": e.message},
                                          status_code=e.status)
    resp = RedirectResponse("/", status_code=303)
    _set_cookie(resp, lan.issue_token(row))
    return resp


@app.post("/phan")
async def chunk(request: Request, session: Session = Depends(get_session)):
    """Một phần (tối đa 8 MB) của một file. Lỗi trả JSON {"loi"} như trang tải nhanh của app chính."""
    token = request.cookies.get(lan.COOKIE)
    try:
        who = lan.from_token(session, token)
        if who is None:
            raise BusinessError("LOGIN", "Mã tải lên đã hết hạn hoặc bị thu hồi. Tải lại trang, nhập mã mới.", status=401)
        form = await request.form()
        if not lan.csrf_ok(token, form.get("csrf")):
            raise BusinessError("CSRF", "Trang đã cũ, tải lại trang rồi thử lại.", status=403)
        row, user, client = who
        f = form.get("chunk")
        data = await f.read(field_media.CHUNK + 1) if hasattr(f, "read") else b""

        def num(key: str, default: int) -> int:
            try:
                return int(str(form.get(key, "")))
            except ValueError:
                return default

        out = field_media.receive_chunk(
            session, user, client.id, str(form.get("upload_id", "")), num("index", -1), num("total", 0),
            num("size", 0), str(form.get("name", ""))[:200], str(form.get("mime", ""))[:100], data,
            str(form.get("title", "")), str(form.get("description", "")), str(form.get("tags", "")),
            str(form.get("intake", ""))[:40], str(form.get("product", "")))
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    return JSONResponse(out)


@app.post("/video-thanh-pham/phan")
async def finished_video_chunk(request: Request, session: Session = Depends(get_session)):
    """Một phần (2 MB) của file video thành phẩm (CapCut, Google Flow) vào đúng mục Video ngắn đã chọn: đi thẳng
    Wi-Fi cửa hàng, không qua Cloudflare (19/12/2026: file 11,8 MB tải qua Cloudflare đứt "Mất kết nối")."""
    token = request.cookies.get(lan.COOKIE)
    try:
        who = lan.from_token(session, token)
        if who is None:
            raise BusinessError("LOGIN", "Mã tải lên đã hết hạn hoặc bị thu hồi. Tải lại trang, nhập mã mới.", status=401)
        form = await request.form()
        if not lan.csrf_ok(token, form.get("csrf")):
            raise BusinessError("CSRF", "Trang đã cũ, tải lại trang rồi thử lại.", status=403)
        _, user, client = who
        f = form.get("chunk")
        data = await f.read(vtp.CHUNK + 1) if hasattr(f, "read") else b""

        def num(key: str, default: int) -> int:
            try:
                return int(str(form.get(key, "")))
            except ValueError:
                return default

        out = vtp.receive_chunk_lan(session, user, client.id, num("video_id", 0), str(form.get("upload_id", "")),
                                    num("index", -1), num("total", 0), num("size", 0), str(form.get("name", ""))[:200],
                                    data)
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    except Exception as e:  # noqa: BLE001 — trình duyệt cần JSON để báo đúng lỗi
        session.rollback()
        log.exception("Cổng 8025 nhận video thành phẩm lỗi")
        return JSONResponse({"loi": f"Z2 lỗi khi nhận file ({type(e).__name__}). Báo kỹ thuật kiểm Z2."}, status_code=500)
    return JSONResponse(out)


# ---------- Script đẩy video từ máy dựng D:\video-kit (việc #21, 30/12/2026) ----------
# Chỉ ở cổng này (anh Tuấn chốt 30/12: "bật API chỉ LAN"), nên middleware lan_only ở trên đã chặn máy ngoài mạng cửa hàng
# và mọi yêu cầu đi qua Cloudflare. Khóa SEO_VIDEO_PUSH_TOKEN trong deploy/.env; trống thì đường này trả 404.
# Chỉ nhận file vào mục video thành phẩm còn sửa được của khách SEO_VIDEO_PUSH_CLIENT; tải xong mục về "Chờ duyệt",
# KHÔNG BAO GIỜ tự duyệt hay tự đăng.

def _push_auth(request: Request, session: Session):
    from .config import get_settings
    key = get_settings().video_push_token
    if not key:
        raise BusinessError("OFF", "Chưa bật đường đẩy video (thiếu VIDEO_PUSH_TOKEN trong deploy/.env).", status=404)
    ip = _ip(request)
    if lan.blocked(ip):
        raise BusinessError("LOCKED", "Sai khóa quá nhiều lần. Đợi 15 phút rồi thử lại.", status=429)
    auth = request.headers.get("authorization", "")
    given = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
    if not given or not hmac.compare_digest(given.encode(), key.encode()):
        lan.note_fail(ip)
        raise BusinessError("BAD_KEY", "Khóa đẩy video không đúng (xem VIDEO_PUSH_TOKEN trên Z2).", status=401)
    return vtp.push_who(session)


def _push_error(session: Session, e: Exception) -> JSONResponse:
    session.rollback()
    if isinstance(e, BusinessError):
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    log.exception("Cổng 8025 nhận video từ script lỗi")
    return JSONResponse({"loi": f"Z2 lỗi khi nhận file ({type(e).__name__}). Báo kỹ thuật kiểm Z2."}, status_code=500)


@app.get("/api/video/{ref}")
def push_info(ref: str, request: Request, session: Session = Depends(get_session)):
    """Script hỏi trước khi gửi và hỏi lại sau khi gửi (Z2 nén xong chưa, có lỗi không)."""
    try:
        _, client = _push_auth(request, session)
        return JSONResponse(vtp.push_status(vtp.push_video(session, client.id, ref)))
    except Exception as e:  # noqa: BLE001 — script cần JSON để báo đúng lỗi
        return _push_error(session, e)


@app.post("/api/video/{ref}/phan")
async def push_chunk(ref: str, request: Request, session: Session = Depends(get_session)):
    """Một phần (2 MB) của file MP4: cùng tham số và cùng hàm lưu với ô "Tải video thành phẩm" của trang này."""
    try:
        user, client = _push_auth(request, session)
        v = vtp.push_video(session, client.id, ref)
        form = await request.form()
        f = form.get("chunk")
        data = await f.read(vtp.CHUNK + 1) if hasattr(f, "read") else b""

        def num(key: str, default: int) -> int:
            try:
                return int(str(form.get(key, "")))
            except ValueError:
                return default

        out = vtp.receive_chunk(session, user, v.id, str(form.get("upload_id", "")), num("index", -1), num("total", 0),
                                num("size", 0), str(form.get("name", ""))[:200], data, via="day-video")
    except Exception as e:  # noqa: BLE001
        return _push_error(session, e)
    return JSONResponse(out)


@app.post("/dot-xong")
async def batch_done(request: Request, session: Session = Depends(get_session)):
    """Xong một đợt có tick "Tạo trang sản phẩm trên web" (app/product_intake.py) và/hoặc "Cập nhật ảnh mô tả cho
    bài viết" (app/post_photos.py)."""
    token = request.cookies.get(lan.COOKIE)
    try:
        who = lan.from_token(session, token)
        if who is None:
            raise BusinessError("LOGIN", "Mã tải lên đã hết hạn hoặc bị thu hồi. Tải lại trang, nhập mã mới.", status=401)
        form = await request.form()
        if not lan.csrf_ok(token, form.get("csrf")):
            raise BusinessError("CSRF", "Trang đã cũ, tải lại trang rồi thử lại.", status=403)
        _, user, client = who
        out = batch_finish(session, user, client.id, form)
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    return JSONResponse(out)


@app.post("/thoat")
async def leave(request: Request):
    form = await request.form()
    token = request.cookies.get(lan.COOKIE)
    resp = RedirectResponse("/", status_code=303)
    if lan.csrf_ok(token, form.get("csrf")):
        resp.delete_cookie(lan.COOKIE)
    return resp


@app.get("/font/{name}.ttf")
def font(name: str):
    """Font chữ của giao diện (giống app chính)."""
    from .web.editor_views import font as app_font
    return app_font(name)


@app.get("/health")
def health():
    return {"ok": True}
