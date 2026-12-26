"""Trang Video ngắn (Reels, TikTok, Shorts): danh sách + thêm mục video thành phẩm, trang một video, file video.

19/12/2026: bỏ hẳn dựng từ clip quay thật (mục cũ chỉ xem/duyệt/đăng); file video thành phẩm chỉ tải qua cổng tải lên
cửa hàng 8025 (app/upload_gate.py), trang app không còn ô tải file video.
"""
import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import one_work
from .. import short_video as sv
from .. import video_codex as vcx
from .. import video_thanh_pham as vtp
from .. import video_facebook as vfb
from .. import video_youtube as vyt
from .. import video_tiktok as vtt
from .. import video_zalo as vzl
from .. import video_views as vviews
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..field_media import poster_of
from ..images import path_of
from ..models import SHORT_VIDEO_CHANNELS, SHORT_VIDEO_KINDS, SHORT_VIDEO_STATUSES, User
from . import Page, checked_form, render, web_user

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
CTX = dict(SHORT_VIDEO_STATUSES=SHORT_VIDEO_STATUSES, SHORT_VIDEO_CHANNELS=SHORT_VIDEO_CHANNELS,
           SHORT_VIDEO_KINDS=SHORT_VIDEO_KINDS, sv=sv, vtp=vtp, vv=vviews, vcx=vcx)


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


# Nhóm bước trên trang danh sách (thiết kế lại 19/12/2026): chip lọc + số đếm.
GROUPS = {"lam": ("Cần làm", ("CHO_KB", "CHO_LAM", "NHAP")), "duyet": ("Chờ duyệt", ("CHO_DUYET",)),
          "dang": ("Chờ đăng", ("DA_DUYET",)), "xong": ("Đã đăng", ("DA_DANG",)), "bo": ("Đã bỏ", ("BO",))}


def _list(request, session, user, khach, http_status=200, buoc="", **extra):
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach) or (clients[0].id if clients else None)
    client = client_svc.get_client(session, user, client_id) if client_id else None
    rows = sv.list_videos(session, user, client.id) if client else []
    if any(v.render in ("CHO", "DANG") for v in rows):
        sv.kick()  # máy khởi động lại giữa lúc kiểm / nén thì làm tiếp
    counts = {k: sum(v.status in sts for v in rows) for k, (_, sts) in GROUPS.items()}
    buoc = buoc if buoc in GROUPS else ""
    shown = [v for v in rows if v.status in GROUPS[buoc][1]] if buoc else [v for v in rows if v.status != "BO"]
    return render(request, "short_videos.jinja", user, http_status=http_status, clients=clients, client=client,
                  rows=Page(request, shown, 24), counts=counts, total=len(rows) - counts["bo"], buoc=buoc,
                  GROUPS=GROUPS, views=sum(sv.views_total(v) for v in rows), lan_url=get_settings().lan_upload_url,
                  **CTX, **extra)


@router.get("/video-ngan", response_class=HTMLResponse)
def video_list(request: Request, khach: str = "", buoc: str = "", ok: str = "", loi: str = "",
               user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _list(request, session, user, khach, buoc=buoc, message=ok[:500] or None, error=loi[:500] or None)


@router.post("/video-ngan/tao-thanh-pham")
async def finished_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Thêm mục video thành phẩm (kế hoạch): làm bằng Google Flow + CapCut rồi tải file lên mục này."""
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    try:
        v = vtp.create(session, user, client_id, _str(form), form.getlist("kenh_dk"))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _list(request, session, user, str(client_id), http_status=400, error=e.message,
                     fin_form=_str(form))
    msg = ("Đã thêm. Bấm \"Chép bản giao kịch bản\" để dán vào skill video-thanh-duc." if v.status == "CHO_KB"
           else "Đã thêm. Làm xong video thì tải file lên ở đây.")
    return RedirectResponse(f"/video-ngan/{v.id}?ok=" + quote(msg), status_code=303)


@router.post("/video-ngan/{video_id}/kich-ban/tai-len")
async def script_chunk(request: Request, video_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    """Nhận một phần của một file trong bộ kịch bản cho Codex dựng (JSON, ảnh, clip, nhạc). Lỗi trả JSON {"loi"}."""
    try:
        form = await checked_form(request)
        f = form.get("chunk")
        data = await f.read(vtp.CHUNK + 1) if hasattr(f, "read") else b""
        idx = _int(form.get("index"))
        out = vcx.receive_chunk(session, user, video_id, str(form.get("upload_id", "")),
                                idx if idx is not None else -1, _int(form.get("total")) or 0,
                                _int(form.get("size")) or 0, str(form.get("name", ""))[:200], data)
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    except Exception as e:  # noqa: BLE001
        session.rollback()
        log.exception("Nhận file bộ kịch bản video #%s lỗi", video_id)
        return JSONResponse({"loi": f"Z2 lỗi khi nhận file ({type(e).__name__}: {str(e)[:150]}). Báo kỹ thuật kiểm Z2."},
                            status_code=500)
    return JSONResponse(out)


def _page(request, session, user, video_id, http_status=200, **extra):
    v = sv.get_video(session, user, video_id)
    if v.render in ("CHO", "DANG"):
        sv.kick()
    extra.setdefault("fb", vfb.state(session, v))
    extra.setdefault("yt", vyt.state(session, v))
    extra.setdefault("tt", vtt.state(session, v))
    extra.setdefault("zl", vzl.state(session, v))
    if vtp.is_finished(v):
        return render(request, "video_thanh_pham.jinja", user, http_status=http_status, v=v, client=v.client,
                      price=sv.has_price(v), handoff=vtp.handoff(v), boxes=vtp.channel_boxes(v), CHUNK=vtp.CHUNK,
                      lan_url=get_settings().lan_upload_url, **CTX, **extra)
    return render(request, "short_video.jinja", user, http_status=http_status, v=v, client=v.client,
                  assets=sv.assets_of(session, v), total=sv.total_seconds(v), price=sv.has_price(v), **CTX, **extra)


@router.get("/video-ngan/{video_id}", response_class=HTMLResponse)
def video_page(request: Request, video_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    return _page(request, session, user, video_id, message=ok[:500] or None, error=loi[:500] or None)


def _act(fn, done: str):
    async def handler(request: Request, video_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await checked_form(request)
        try:
            msg = fn(session, user, video_id, form, request.path_params) or done
        except BusinessError as e:
            if e.status not in (400, 403):
                raise
            session.rollback()
            return _page(request, session, user, video_id, http_status=e.status, error=e.message)
        return RedirectResponse(f"/video-ngan/{video_id}?ok=" + quote(msg), status_code=303)
    return handler


def _str(form) -> dict:
    return {k: v for k, v in form.items() if isinstance(v, str)}


router.post("/video-ngan/{video_id}/luu-thanh-pham")(_act(
    lambda s, u, i, f, p: vtp.save(s, u, i, _str(f), f.getlist("kenh_dk") if "has_channels" in f else None) and None,
    "Đã lưu."))
router.post("/video-ngan/{video_id}/kich-ban/xoa")(_act(
    lambda s, u, i, f, p: vcx.remove_file(s, u, i, str(f.get("name", ""))) and None, "Đã bỏ file khỏi bộ kịch bản."))
router.post("/video-ngan/{video_id}/kich-ban/gui")(_act(
    lambda s, u, i, f, p: vcx.queue(s, u, i, str(f.get("note", ""))) and None,
    "Đã gửi Codex trên Z2 dựng (thường 5–20 phút). Dựng xong video tự vào Chờ duyệt."))
router.post("/video-ngan/{video_id}/kich-ban/huy")(_act(lambda s, u, i, f, p: vcx.cancel(s, u, i) and None,
                                                        "Đã hủy việc dựng."))
router.post("/video-ngan/{video_id}/da-co-kich-ban")(_act(lambda s, u, i, f, p: vtp.script_done(s, u, i) and None,
                                                          "Đã chuyển sang Chờ quay / làm. Làm xong thì tải video lên."))
def _ask_ai(s, u, i, f, p):
    sv.ask_ai(s, u, i)
    return "Đã nhờ máy AI soạn lại caption (bản chính + bản riêng từng kênh đã tick). Khoảng 1–3 phút, tải lại trang để xem."


router.post("/video-ngan/{video_id}/ai")(_act(_ask_ai, "Đã nhờ máy AI soạn lại chữ."))
def _approve(s, u, i, f, p):
    sv.approve(s, u, i)
    return "Đã duyệt. Bấm Tải video về để đăng." + vfb.after_approve(s, u, i) + vyt.after_approve(s, u, i) + vtt.after_approve(s, u, i) + vzl.after_approve(s, u, i)


router.post("/video-ngan/{video_id}/duyet")(_act(_approve, "Đã duyệt."))
router.post("/video-ngan/{video_id}/dang-facebook")(_act(lambda s, u, i, f, p: vfb.publish_now(s, u, i), "Đã gửi."))
router.post("/video-ngan/{video_id}/dang-youtube")(_act(lambda s, u, i, f, p: vyt.publish_now(s, u, i), "Đã gửi."))
router.post("/video-ngan/{video_id}/gui-tiktok")(_act(lambda s, u, i, f, p: vtt.publish_now(s, u, i), "Đã gửi."))
router.post("/video-ngan/{video_id}/caption-tiktok-zalo")(_act(lambda s, u, i, f, p: vtt.caption_to_zalo(s, u, i),
                                                              "Đã gửi."))
router.post("/video-ngan/{video_id}/dang-zalo")(_act(lambda s, u, i, f, p: vzl.publish_now(s, u, i), "Đã gửi."))
router.post("/video-ngan/{video_id}/tra-ve")(_act(lambda s, u, i, f, p: sv.send_back(s, u, i, str(f.get("note", "")))
                                                  and None, "Đã trả về để sửa."))
def _drop(s, u, i, f, p):
    told = one_work.tell_skip(sv.drop(s, u, i), True)
    if told is None:
        return "Đã bỏ video này."
    return ("Đã bỏ video này và báo ONE bỏ qua mục kế hoạch." if told else
            "Đã bỏ video trong app, nhưng ONE chưa nhận được. Anh vào Lịch nội dung bên ONE bấm Bỏ qua dòng này.")


def _restore(s, u, i, f, p):
    told = one_work.tell_skip(sv.restore(s, u, i), False)
    if told is False:
        return ("Đã khôi phục video. ONE chưa nhận được: nếu bên ONE dòng này đang Bỏ qua thì anh đổi lại "
                "\"Đã lên kế hoạch\", không thì lượt đồng bộ sau app sẽ bỏ video lại.")
    return "Đã khôi phục video, làm tiếp từ bước cũ."


router.post("/video-ngan/{video_id}/bo")(_act(_drop, "Đã bỏ video này."))
router.post("/video-ngan/{video_id}/khoi-phuc")(_act(_restore, "Đã khôi phục video, làm tiếp từ bước cũ."))
router.post("/video-ngan/{video_id}/da-dang")(_act(lambda s, u, i, f, p: sv.mark_posted(
    s, u, i, str(f.get("kenh", "")), str(f.get("url", "")), str(f.get("views", ""))) and None,
    "Đã ghi link. Vài ngày sau quay lại ghi lượt xem để đo."))


@router.post("/video-ngan/{video_id}/luot-xem")
async def video_views(request: Request, video_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await checked_form(request)
    try:
        sv.set_views(session, user, video_id, _int(form.get("i")) if _int(form.get("i")) is not None else -1,
                     str(form.get("views", "")))
    except BusinessError as e:
        if e.status != 400:
            raise
        return RedirectResponse(f"/video-ngan/{video_id}?loi=" + quote(e.message), status_code=303)
    return RedirectResponse(f"/video-ngan/{video_id}?ok=" + quote("Đã ghi lượt xem."), status_code=303)


@router.post("/video-ngan/{video_id}/lay-luot-xem")
async def video_fetch_views(request: Request, video_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    """Lấy ngay lượt xem các link Facebook / YouTube của video này."""
    await checked_form(request)
    sv.get_video(session, user, video_id)
    out = vviews.refresh(session, video_id=video_id, force=True)
    key = "loi" if out["loi"] and not out["doc"] else "ok"
    return RedirectResponse(f"/video-ngan/{video_id}?{key}=" + quote(vviews.summary(out)), status_code=303)


def _file(v, download: bool) -> FileResponse:
    if not v.file or v.render in ("CHO", "DANG"):
        raise BusinessError("NOT_READY", "Video đang dựng trên Z2, đợi một lát rồi mở lại.", status=404)
    path = path_of(v.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ, bấm Dựng lại.", status=404)
    headers = {"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, media_type="video/mp4", headers=headers,
                        filename=sv.download_name(v) if download else None)


@router.get("/video-ngan/{video_id}/xem")
def video_stream(video_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _file(sv.get_video(session, user, video_id), False)


@router.get("/video-ngan/{video_id}/tai")
def video_download(video_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    v = sv.get_video(session, user, video_id)
    if not sv.can_download(v):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt bản mới nhất, chưa tải về để đăng được.", status=403)
    return _file(v, True)


@router.get("/video-ngan/{video_id}/bia")
def video_poster(video_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    v = sv.get_video(session, user, video_id)
    p = path_of(poster_of(v.file)) if v.file else None
    if p is None or not p.exists():
        raise BusinessError("NOT_READY", "Video chưa có ảnh bìa.", status=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})
