"""Trang Xưởng ảnh (làm ảnh ngoài bài, theo khách), Thư viện, và trang khách duyệt nhiều ảnh qua một link."""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import field_media, product_intake
from .. import image_jobs as job_svc
from .. import studio
from .. import studio_auto
from ..images import size_dims
from ..db import get_session
from ..errors import BusinessError
from ..image_specs import maker_of, specs_text
from ..images import CUT_TEMPLATES, MAX_UPLOAD, NO_TEXT, size_name, size_short, thumb
from ..images import path_of as image_path_of
from ..models import (ASSET_KINDS, ASSET_STATUSES, MEDIA_PURPOSES, MEDIA_SOURCES, MEDIA_STATUSES,
                      WEB_SLOTS, ContentItem, MediaAsset, MediaReview, User, WebConnection)
from . import Page, checked_form, form_data, render, templates, web_user
from .image_views import _file, _image_response

router = APIRouter(include_in_schema=False)
templates.env.globals.update(WEB_SLOTS=WEB_SLOTS, MEDIA_SOURCES=MEDIA_SOURCES, MEDIA_PURPOSES=MEDIA_PURPOSES,
                             MEDIA_STATUSES=MEDIA_STATUSES, ASSET_KINDS=ASSET_KINDS, ASSET_STATUSES=ASSET_STATUSES,
                             project_worker_note=job_svc.project_worker_note, BATCH_SOURCES=studio.BATCH_SOURCES,
                             BATCH_TEMPLATES=studio.BATCH_TEMPLATES, BATCH_MAX=studio.BATCH_MAX,
                             BATCH_STAGES=studio.BATCH_STAGES, BATCH_ACTIONS=studio.BATCH_ACTIONS,
                             IMAGE_NO_TEXT=NO_TEXT, IMAGE_CUT=CUT_TEMPLATES, specs_text=specs_text, maker_of=maker_of, studio_busy=studio_auto.busy,
                             asset_downloadable=studio.can_download)
templates.env.filters["size_label"] = size_name
templates.env.filters["size_short"] = size_short
LIBRARY_PER_PAGE = 24  # 4 cột × 6 hàng trên máy tính


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


# ---------- Danh sách phiếu, tạo phiếu ----------

@router.get("/xuong-anh", response_class=HTMLResponse)
def studio_list(request: Request, khach: str = "", trang_thai: str = "", link: str = "", lo: str = "", ok: str = "",
                loi: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach)
    rows = studio.list_projects(session, user, client_id, trang_thai if trang_thai in MEDIA_STATUSES else "")
    batches = studio.recent_batches(rows)
    batch = None
    if lo:
        rows = [p for p in rows if p.batch == lo]
        batch = {"batch": lo, "label": studio.batch_label(lo), **studio.batch_progress(rows)}
    reviews = []
    if client_id:
        client_svc.get_client(session, user, client_id)
        reviews = [r for r in session.scalars(select(MediaReview).where(MediaReview.client_id == client_id)
                                              .order_by(MediaReview.id.desc()).limit(10)).all()
                   if any(p.status == "CLIENT_REVIEW" for p in r.projects)]
    base = str(request.base_url).rstrip("/")
    return render(request, "studio_list.jinja", user, clients=clients, rows=Page(request, rows, 30), client_id=client_id,
                  status=trang_thai, reviews=reviews, base=base, new_link=link, batch=batch, batches=batches,
                  stage=studio.stage, message=ok, error=loi,
                  QUEUE_MAX=studio.QUEUE_MAX, queue=studio.queue_size(session))


@router.get("/xuong-anh/moi", response_class=HTMLResponse)
def studio_new(request: Request, khach: str = "", nguon: str = "SAN_PHAM", q: str = "",
               user: User = Depends(web_user), session: Session = Depends(get_session)):
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach) or (clients[0].id if len(clients) == 1 else None)
    client = client_svc.get_client(session, user, client_id) if client_id else None
    nguon = nguon if nguon in MEDIA_SOURCES else "SAN_PHAM"
    ctx = dict(clients=clients, client=client, nguon=nguon, q=q, products=None, product_error="", items=[],
               has_web=False)
    if client and nguon in ("SAN_PHAM", "BAI_WEB"):
        ctx["has_web"] = session.get(WebConnection, client.id) is not None
        if ctx["has_web"]:
            try:
                ctx["products"] = (studio.products if nguon == "SAN_PHAM" else studio.web_posts)(
                    session, user, client.id, q)
            except BusinessError as e:
                ctx["product_error"] = e.message
    if client and nguon == "BAI_VIET":
        ctx["items"] = session.scalars(select(ContentItem).where(ContentItem.client_id == client.id)
                                       .order_by(ContentItem.id.desc()).limit(100)).all()
    return render(request, "studio_new.jinja", user, **ctx)


@router.post("/xuong-anh/moi")
async def studio_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    p = studio.create_project(session, user, _int(form.get("client_id")) or 0, form.get("source_type", ""),
                              form.get("title", ""), form.get("text", ""), _int(form.get("content_id")),
                              form.get("purpose", "FACEBOOK"))
    return _back(f"/xuong-anh/{p.id}")


@router.post("/xuong-anh/san-pham")
async def studio_from_products(request: Request, user: User = Depends(web_user),
                               session: Session = Depends(get_session)):
    form = await checked_form(request)
    chosen = []
    for pid in form.getlist("ids"):
        pid = str(pid)
        chosen.append({k: str(form.get(f"{k}_{pid}", "")) for k in ("name", "text", "image", "url", "specs")} | {"id": pid})
    client_id = _int(form.get("client_id")) or 0
    made = studio.create_from_products(session, user, client_id, chosen, str(form.get("purpose", "FACEBOOK")))
    if len(made) == 1:
        return _back(f"/xuong-anh/{made[0].id}")
    return _back(f"/xuong-anh?khach={client_id}&trang_thai=DRAFT")


@router.post("/xuong-anh/ghep-loat")
async def studio_batch_preview(request: Request, user: User = Depends(web_user),
                               session: Session = Depends(get_session)):
    """Ghép thử nhiều phiếu một lúc (sau khi làm hàng loạt sản phẩm), phiếu nào thiếu ảnh thì bỏ qua."""
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or ""
    for pid in form.getlist("ids"):
        if str(pid).isdigit():
            p = studio.get_project(session, user, int(pid))
            try:
                studio.render_preview(session, p, user.full_name)
                session.commit()
            except BusinessError:
                session.rollback()
    return _back(f"/xuong-anh?khach={client_id}")


def _summary(what: str, done: int, skipped: list[str]) -> str:
    text = f"{what}: xong {done} phiếu."
    if skipped:
        text += f" Bỏ qua {len(skipped)}: " + "; ".join(skipped[:8]) + (" …" if len(skipped) > 8 else "")
    return text[:1500]


@router.post("/xuong-anh/gui-khach")
async def studio_send(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Các nút dưới danh sách phiếu: duyệt, ghi nhận khách duyệt, thay / hoàn tác trên web, vẽ lại, gửi link khách."""
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    ids = [int(x) for x in form.getlist("ids") if str(x).isdigit()]
    keep = {"khach": client_id or "", "lo": str(form.get("lo", ""))}
    action = str(form.get("action", "send"))
    if action in studio.BATCH_ACTIONS:
        try:
            done, skipped = studio.batch_action(session, user, action, ids, str(form.get("note", "")))
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return _back("/xuong-anh?" + urlencode(keep | {"loi": e.message}))
        return _back("/xuong-anh?" + urlencode(keep | {"ok": _summary(studio.BATCH_ACTIONS[action], done, skipped)}))
    review = studio.send_to_client(session, user, client_id, ids)
    return _back("/xuong-anh?" + urlencode(keep | {"link": review.token}))


@router.post("/xuong-anh/hang-loat")
async def studio_batch_web(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Từ danh sách Bài trên web: tick nhiều bài (hoặc tất cả bài thiếu ảnh đại diện), tạo một lô phiếu."""
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    back = f"/khach-hang/{client_id}/tren-web?"
    keep = {k: str(form.get(k, "")) for k in ("loai", "thieu") if form.get(k)}
    more = 0
    try:
        if form.get("tat_ca_thieu"):
            picks, total = studio.picks_missing_featured(session, user, client_id, str(form.get("loai", "")))
            more = total - len(picks)
        else:
            picks = [tuple(str(v).split(":", 1)) for v in form.getlist("ids") if ":" in str(v)]
        batch, made, skipped = studio.create_batch_from_web(session, user, client_id, picks, str(form.get("nguon", "")),
                                                            str(form.get("mau", "")), str(form.get("note", "")))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _back(back + urlencode(keep | {"loi": e.message}))
    text = f"Đã tạo lô {len(made)} phiếu ({studio.BATCH_SOURCES[str(form.get('nguon'))].lower()})."
    if skipped:
        text += f" Bỏ qua {len(skipped)}: " + "; ".join(skipped[:8]) + (" …" if len(skipped) > 8 else "")
    if more > 0:
        text += f" Còn {more} bài thiếu ảnh đại diện, làm ở lô sau."
    if not made:
        return _back(back + urlencode(keep | {"loi": text[:1500]}))
    return _back("/xuong-anh?" + urlencode({"khach": client_id, "lo": batch, "ok": text[:1500]}))


# ---------- Ảnh đang có trên web ----------

@router.get("/xuong-anh/web/{kind}/{item_id}", response_class=HTMLResponse)
def web_item(request: Request, kind: str, item_id: str, khach: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    return _web_item_page(request, session, user, _int(khach) or 0, kind, item_id)


def _web_item_page(request, session, user, client_id, kind, item_id, error: str = ""):
    client = client_svc.get_client(session, user, client_id)
    data = studio.web_item(session, user, client.id, kind, item_id)
    lib = studio.pick_choices(session, client.id, kind, item_id, data.get("name", ""))
    from .. import permissions
    return render(request, "web_item.jinja", user, http_status=400 if error else 200, client=client, item=data,
                  can_remove=permissions.can_approve(session, user),
                  WEB_KINDS=studio.WEB_KINDS, lib=lib, lib_same=sum(1 for r in lib if r["same"]), error=error)


@router.post("/xuong-anh/web/tao")
async def web_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Làm lại / thay / thêm ảnh trên web. Thay, thêm: ảnh lấy từ máy, từ Thư viện, hoặc nhờ AI vẽ trên Z2."""
    form = await checked_form(request)
    f = {k: v for k, v in form.items() if isinstance(v, str)}
    client_id, kind, item_id = _int(f.get("client_id")) or 0, f.get("kind", ""), f.get("item_id", "")
    source = f.get("nguon", "")
    try:
        p = studio.create_from_web(session, user, client_id, kind, item_id, f.get("slot", ""), f.get("src", ""),
                                   mode=f.get("mode", "LAM_LAI"),
                                   photo=await _file(form, "photo") if source == "MAY" else None,
                                   asset_id=_int(f.get("asset_id")) if source == "THU_VIEN" else None,
                                   ai=source == "AI", note=f.get("note", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _web_item_page(request, session, user, client_id, kind, item_id, e.message)
    return _back(f"/xuong-anh/{p.id}" + ("#ket-qua" if source else ""))


@router.post("/xuong-anh/web/go-album")
async def web_remove_gallery(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Gỡ một ảnh khỏi album sản phẩm trên web (ảnh vẫn còn trong thư viện ảnh của web)."""
    form = await checked_form(request)
    f = {k: v for k, v in form.items() if isinstance(v, str)}
    client_id, item_id = _int(f.get("client_id")) or 0, f.get("item_id", "")
    try:
        studio.remove_gallery_image(session, user, client_id, item_id, _int(f.get("media_id")) or 0)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _web_item_page(request, session, user, client_id, "PRODUCT", item_id, e.message)
    return _back(f"/xuong-anh/web/PRODUCT/{item_id}?khach={client_id}")


@router.post("/xuong-anh/web/doi-cho")
async def web_move_gallery(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Đổi thứ tự một ảnh trong album sản phẩm trên web."""
    form = await checked_form(request)
    f = {k: v for k, v in form.items() if isinstance(v, str)}
    client_id, item_id = _int(f.get("client_id")) or 0, f.get("item_id", "")
    try:
        studio.move_gallery_image(session, user, client_id, item_id, _int(f.get("media_id")) or 0,
                                  -1 if f.get("huong") == "trai" else 1)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _web_item_page(request, session, user, client_id, "PRODUCT", item_id, e.message)
    return _back(f"/xuong-anh/web/PRODUCT/{item_id}?khach={client_id}#album")


# ---------- Một phiếu ----------

def _project_page(request, session, user, project_id, http_status=200, **extra):
    p = studio.get_project(session, user, project_id)
    from .. import permissions
    ref = f"media:{p.id}"
    return render(request, "studio_project.jinja", user, http_status=http_status, p=p,
                  can_ok=permissions.can_approve(session, user, ref),
                  owner_why="" if user.is_owner else permissions.owner_reason(session, ref),
                  suggestions=studio.suggestions(p), checks=studio.checks(p), previews=studio.previews(p),
                  raw=studio.raw_choices(session, p.client_id), editable=p.status in studio.EDITABLE,
                  ready=studio.ready_to_send(p), busy=studio_auto.busy(p),
                  frame_dims=size_dims(p.sizes[0]) if p.sizes else (1080, 1080), **extra)


@router.get("/xuong-anh/{project_id}", response_class=HTMLResponse)
def studio_project(request: Request, project_id: int, user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    return _project_page(request, session, user, project_id)


@router.post("/xuong-anh/{project_id}/luu")
async def studio_save(request: Request, project_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await checked_form(request)
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    if "sizes" in form or "template" in form:  # form chính (chữ, mẫu, cỡ); form đổi ảnh thì giữ nguyên các mục này
        fields["sizes"] = [str(s) for s in form.getlist("sizes")]
        fields["show_phone"] = "1" if fields.get("show_phone") == "1" else ""
    else:
        fields.pop("show_phone", None)
    try:
        studio.update_project(session, user, project_id, fields, await _file(form, "photo1"),
                              await _file(form, "photo2"))
        action = fields.get("action", "")
        if action == "preview":
            try:
                studio.preview(session, user, project_id)
            except BusinessError as e:
                if e.code != "PHOTO_REQUIRED":  # mẫu cần ảnh mà chưa có: lưu được, chọn ảnh rồi mới ghép
                    raise
                session.rollback()
        elif action == "codex":
            job_svc.queue_project(session, user, project_id, fields.get("note", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _project_page(request, session, user, project_id, http_status=400, error=e.message, form=fields)
    return _back(f"/xuong-anh/{project_id}#ket-qua")


def _step(fn):
    async def handler(request: Request, project_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await form_data(request)
        try:
            out = fn(session, user, project_id, form)
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return _project_page(request, session, user, project_id, http_status=400, error=e.message)
        return _back(out if isinstance(out, str) else f"/xuong-anh/{project_id}")
    return handler


router.post("/xuong-anh/{project_id}/duyet-dang")(
    _step(lambda s, u, i, f: studio_auto.approve_publish(s, u, i) and f"/xuong-anh/{i}"))
router.post("/xuong-anh/{project_id}/cho-dang")(
    _step(lambda s, u, i, f: studio.set_purpose(s, u, i, f.get("purpose", "")) and f"/xuong-anh/{i}#ket-qua"))
router.post("/xuong-anh/{project_id}/ai-lam-lai")(
    _step(lambda s, u, i, f: studio_auto.ask_again(s, u, i, f.get("note", ""), f.get("note_prefix") == "vẽ")
          and f"/xuong-anh/{i}#ket-qua"))
router.post("/xuong-anh/{project_id}/huy-ai")(_step(lambda s, u, i, f: studio_auto.cancel_ai(s, u, i)))
router.post("/xuong-anh/{project_id}/nhom-duyet")(_step(lambda s, u, i, f: studio.team_approve(s, u, i)))
router.post("/xuong-anh/{project_id}/ve-dang-lam")(_step(lambda s, u, i, f: studio.back_to_draft(s, u, i)))
router.post("/xuong-anh/{project_id}/duyet-thay")(
    _step(lambda s, u, i, f: studio.approve_on_behalf(s, u, i, f.get("note", ""))))
router.post("/xuong-anh/{project_id}/ban-moi")(
    _step(lambda s, u, i, f: f"/xuong-anh/{studio.duplicate(s, u, i).id}"))
router.post("/xuong-anh/{project_id}/xoa")(
    _step(lambda s, u, i, f: f"/xuong-anh?khach={studio.delete_project(s, u, i)}"))
router.post("/xuong-anh/{project_id}/thay-len-web")(
    _step(lambda s, u, i, f: studio.replace_on_web(s, u, i) and f"/xuong-anh/{i}#web"))
router.post("/xuong-anh/{project_id}/hoan-tac-web")(
    _step(lambda s, u, i, f: studio.undo_replace(s, u, i) and f"/xuong-anh/{i}#web"))
router.post("/xuong-anh/{project_id}/gui-khach")(
    _step(lambda s, u, i, f: "/xuong-anh?khach={0}&link={1}".format(
        studio.get_project(s, u, i).client_id,
        studio.send_to_client(s, u, studio.get_project(s, u, i).client_id, [i]).token)))


@router.post("/xuong-anh/viec-anh/{job_id}/huy")
async def studio_job_cancel(request: Request, job_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    await checked_form(request)
    return _back(f"/xuong-anh/{job_svc.cancel_project_job(session, user, job_id)}")


# ---------- File ảnh ----------

def _video_response(a: MediaAsset, download: bool = False) -> FileResponse:
    if a.proc:
        raise BusinessError("NOT_READY", "Video đang nén trên máy chủ, đợi một lát rồi mở lại.", status=404)
    path = image_path_of(a.file)
    if not path.exists():
        raise BusinessError("NOT_FOUND", "File video không còn trên máy chủ.", status=404)
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, media_type="video/mp4", headers=headers,
                        filename=studio.download_name(a) if download else None)


@router.get("/media/{asset_id}")
def media_view(asset_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    a = studio.get_asset(session, user, asset_id)
    if a.kind == "VID":
        return _video_response(a)
    return _image_response(a.file)


@router.get("/media/{asset_id}/nho")
def media_thumb(asset_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Ảnh thu nhỏ cho lưới chọn ảnh (nhẹ hơn ảnh gốc 2400px nhiều lần). Video: ảnh bìa thu nhỏ."""
    a = studio.get_asset(session, user, asset_id)
    if a.kind == "VID":
        cover = field_media.poster_of(a.file)
        if a.proc or not image_path_of(cover).exists():
            raise BusinessError("NOT_READY", "Video chưa có ảnh bìa.", status=404)
        return _image_response(thumb(cover))
    return _image_response(thumb(a.file))


@router.get("/media/{asset_id}/tai")
def media_download(asset_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    a = studio.get_asset(session, user, asset_id)
    if not studio.can_download(a):
        raise BusinessError("NOT_APPROVED", "Ảnh chưa được khách duyệt, chưa tải về để đăng được.", status=403)
    if a.kind == "VID":
        return _video_response(a, download=True)
    return _image_response(a.file, studio.download_name(a))


# ---------- Thư viện ----------

def _keep_page(form) -> str:
    """Sửa xong một ảnh thì quay về đúng trang đang xem (và đúng ô tìm kiếm)."""
    out = ""
    if str(form.get("trang", "")).isdigit():
        out += f"&trang={form['trang']}"
    if form.get("q"):
        out += "&" + urlencode({"q": form["q"]})
    return out


@router.get("/thu-vien", response_class=HTMLResponse)
def library(request: Request, khach: str = "", loai: str = "ANH", q: str = "", cu: str = "", ok: str = "",
            loi: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach) or (clients[0].id if clients else None)
    loai = loai if loai in ASSET_KINDS else "ANH"
    rows = studio.library(session, user, client_id, loai, q, cu == "1") if client_id else []
    if loai == "VID" and any(a.proc in ("CHO", "NEN") for a in rows):
        field_media.kick()  # máy khởi động lại giữa lúc nén thì nén tiếp
    space = field_media.disk(session, client_id) if client_id and loai in ("GOC", "VID") else None
    return render(request, "library.jinja", user, clients=clients, client_id=client_id, loai=loai, q=q,
                  space=space, gb=field_media.gb,
                  show_retired=cu == "1", rows=Page(request, rows, LIBRARY_PER_PAGE), ok=ok[:1500], loi=loi[:1500],
                  LIB_BULK=studio.LIB_BULK)


@router.post("/thu-vien/hang-loat")
async def library_bulk(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Chọn nhiều ảnh: Tải về (zip), Ngừng dùng, Dùng lại, Xóa hẳn."""
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    ids = [i for i in (_int(v) for v in form.getlist("ids")) if i]
    action = str(form.get("action", ""))
    keep = {"khach": client_id, "loai": str(form.get("loai", "ANH"))}
    for k in ("q", "cu", "trang"):
        if form.get(k):
            keep[k] = str(form[k])
    try:
        if action == "TAI":
            data, n = studio.zip_assets(session, user, client_id, ids)
            return Response(data, media_type="application/zip", headers={
                "Content-Disposition": f'attachment; filename="thu-vien-{n}-anh.zip"'})
        done, notes = studio.library_bulk(session, user, client_id, action, ids)
    except BusinessError as e:
        if e.status not in (400, 403):
            raise
        session.rollback()
        return _back("/thu-vien?" + urlencode(keep | {"loi": e.message}))
    text = f"{studio.LIB_BULK[action]}: {done} ảnh."
    if notes:
        text += f" Không xóa {len(notes)} ảnh đang dùng: " + "; ".join(notes[:8]) + (" …" if len(notes) > 8 else "")
    return _back("/thu-vien?" + urlencode(keep | {"ok": text[:1500]}))


@router.post("/thu-vien/tai-len")
async def library_upload(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    files = []
    for f in form.getlist("photos"):
        if hasattr(f, "read") and getattr(f, "filename", ""):
            data = await f.read(MAX_UPLOAD + 1)
            if data:
                files.append(data)
    studio.upload_raw(session, user, client_id, files, str(form.get("title", "")))
    return _back(f"/thu-vien?khach={client_id}&loai=GOC")


@router.get("/thu-vien/tai-nhanh", response_class=HTMLResponse)
def field_upload_page(request: Request, khach: str = "", user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    """Tải ảnh, video chụp thật từ điện thoại: chọn nhiều file, gắn thẻ nhanh, tải từng file có thanh tiến độ."""
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach) or (clients[0].id if clients else None)
    products = field_media.product_names(session, client_id) if client_id else []
    shots = field_media.shot_list(session, client_id) if client_id else []
    return render(request, "field_upload.jinja", user, clients=clients, client_id=client_id, products=products,
                  shots=shots,
                  SCENES=field_media.SCENES, SERVICES=field_media.SERVICES, DISTRICTS=field_media.DISTRICTS,
                  CHUNK=field_media.CHUNK, PHOTO_MAX=MAX_UPLOAD, VIDEO_MAX=field_media.VIDEO_MAX,
                  video_ok=field_media.ffmpeg_ok())


@router.post("/thu-vien/tai-nhanh/phan")
async def field_upload_chunk(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Nhận một phần (tối đa 8 MB) của một file. Lỗi trả JSON {"loi"} để trang hiện cạnh đúng file."""
    try:
        form = await checked_form(request)
        f = form.get("chunk")
        data = await f.read(field_media.CHUNK + 1) if hasattr(f, "read") else b""
        out = field_media.receive_chunk(
            session, user, _int(form.get("client_id")) or 0, str(form.get("upload_id", "")),
            _int(form.get("index")) if _int(form.get("index")) is not None else -1, _int(form.get("total")) or 0,
            _int(form.get("size")) or 0, str(form.get("name", ""))[:200], str(form.get("mime", ""))[:100], data,
            str(form.get("title", "")), str(form.get("description", "")), str(form.get("tags", "")),
            str(form.get("intake", ""))[:40], str(form.get("product", "")))
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    return JSONResponse(out)


@router.post("/thu-vien/tai-nhanh/dot-xong")
async def field_upload_batch_done(request: Request, user: User = Depends(web_user),
                                  session: Session = Depends(get_session)):
    """Xong một đợt có tick "Tạo trang sản phẩm trên web": máy khớp mã hàng (app/product_intake.py)."""
    try:
        form = await checked_form(request)
        out = product_intake.finish(session, user, _int(form.get("client_id")) or 0, str(form.get("intake", ""))[:40],
                                    str(form.get("product", "")), str(form.get("title", "")))
    except BusinessError as e:
        session.rollback()
        return JSONResponse({"loi": e.message}, status_code=e.status if e.status >= 400 else 400)
    return JSONResponse(out)


@router.post("/thu-vien/{asset_id}/sua")
async def library_edit(request: Request, asset_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await form_data(request)
    a = studio.update_asset(session, user, asset_id, form.get("description", ""), form.get("tags", ""),
                            form.get("expires_on", ""))
    return _back(f"/thu-vien?khach={a.client_id}&loai={a.kind}{_keep_page(form)}#a{a.id}")


@router.post("/thu-vien/{asset_id}/trang-thai")
async def library_status(request: Request, asset_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    form = await form_data(request)
    a = studio.set_asset_status(session, user, asset_id, form.get("active") == "1")
    return _back(f"/thu-vien?khach={a.client_id}&loai={a.kind}&cu=1{_keep_page(form)}#a{a.id}")


# ---------- Khách duyệt nhiều ảnh qua một link ----------

@router.get("/duyet-anh/{token}", response_class=HTMLResponse)
def media_review(request: Request, token: str, session: Session = Depends(get_session)):
    request.state.web = True
    review = studio.review_by_token(session, token)
    return render(request, "media_review.jinja", None, review=review, token=token)


@router.post("/duyet-anh/{token}/{project_id}", response_class=HTMLResponse)
async def media_review_decide(request: Request, token: str, project_id: int, session: Session = Depends(get_session)):
    request.state.web = True
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        studio.client_decide(session, token, project_id, form.get("decision") == "approve", form.get("name", ""),
                             form.get("feedback", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        review = studio.review_by_token(session, token)
        return render(request, "media_review.jinja", None, http_status=400, review=review, token=token,
                      error=e.message, error_id=project_id, form=form)
    return _back(f"/duyet-anh/{token}#p{project_id}")


@router.get("/duyet-anh/{token}/media/{asset_id}")
def media_review_image(request: Request, token: str, asset_id: int, session: Session = Depends(get_session)):
    request.state.web = True
    review = studio.review_by_token(session, token)
    a = session.get(MediaAsset, asset_id)
    if a is None or a.project_id not in {p.id for p in review.projects}:
        raise BusinessError("NOT_FOUND", "Không tìm thấy ảnh.", status=404)
    return _image_response(a.file)

