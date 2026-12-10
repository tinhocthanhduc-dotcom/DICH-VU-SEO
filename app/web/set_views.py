"""Trang Bộ ảnh sản phẩm: chọn sản phẩm trên web → hồ sơ thông số có nguồn → 5 ảnh cùng khung → tải cả bộ."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import product_sets as sets
from .. import spec_confirm
from .. import studio
from ..db import get_session
from ..errors import BusinessError
from ..models import User, WebConnection
from . import Page, checked_form, render, web_user
from .image_views import _file

router = APIRouter(include_in_schema=False)


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _int(value) -> int | None:
    return int(value) if str(value or "").isdigit() else None


@router.get("/xuong-anh/bo", response_class=HTMLResponse)
def set_list(request: Request, khach: str = "", q: str = "", bo: str = "", ok: str = "", loi: str = "",
             user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    if bo and _int(khach):  # từ phiếu ảnh quay về bộ của nó
        for sheet in sets.sheets(session, user, _int(khach)):
            if sheet.batch == bo:
                return _back(f"/xuong-anh/bo/{sheet.id}")
    clients = client_svc.list_clients(session, user)
    client_id = _int(khach) or (clients[0].id if len(clients) == 1 else None)
    client = client_svc.get_client(session, user, client_id) if client_id else None
    ctx = dict(clients=clients, client=client, q=q, products=None, product_error="", rows=[], has_web=False,
               notice=ok, error=loi, MANY_MAX=sets.MANY_MAX)
    if client:
        ctx["rows"] = Page(request, sets.sheets(session, user, client.id), 30)
        ctx["rows"].items = [(s, sets.progress(session, s)) for s in ctx["rows"].items]
        ctx["has_web"] = session.get(WebConnection, client.id) is not None
        if ctx["has_web"] and q.strip():
            try:
                ctx["products"] = studio.products(session, user, client.id, q)
            except BusinessError as e:
                ctx["product_error"] = e.message
    return render(request, "product_sets.jinja", user, **ctx)


@router.post("/xuong-anh/bo/tao")
async def set_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await checked_form(request)
    product = {k: str(form.get(k, "")) for k in ("id", "name", "text", "image", "gallery", "url", "specs")}
    sheet = sets.create_set(session, user, _int(form.get("client_id")) or 0, product)
    return _back(f"/xuong-anh/bo/{sheet.id}")


def _page(request, session, user, sheet_id, http_status=200, **extra):
    sheet = sets.get_sheet(session, user, sheet_id)
    rows = sets.overview(session, sheet)
    ok, why = sets.ready_to_download(rows)
    p4 = next((r["project"] for r in rows if r["slot"] == "04"), None)
    p3 = next((r["project"] for r in rows if r["slot"] == "03"), None)
    return render(request, "product_set.jinja", user, http_status=http_status, sheet=sheet, rows=rows,
                  can_download=ok, download_note=why, approved=sets.approved_rows(rows), CTAS=sets.CTAS, SOURCES=sets.SOURCES,
                  MAX_ON_IMAGE=sets.MAX_ON_IMAGE, on_image=sets.confirmed(sheet),
                  choose=sets.section(sheet, "04") or sets.suggest_choose(sheet),
                  choose_suggested=not sets.section(sheet, "04"), toner=sets.section(sheet, "05"), toner_hint=sets.toner_name(sheet),
                  MAX_POINTS=sets.MAX_POINTS, MAX_TONER_ROWS=sets.MAX_TONER_ROWS, web=sets.web_state(sheet),
                  head=(sheet.extra or {}).get("head") or {}, codex4=p4 if p4 is not None and p4.ai_task == sets.CHOOSE_TASK else None,
                  ai3=p3 if p3 is not None and p3.ai_task == spec_confirm.TASK else None,
                  spec_waiting=len(spec_confirm.pending(sheet)), KQ=spec_confirm.KQ, **extra)


@router.post("/xuong-anh/bo/tao-nhieu")
async def set_create_many(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await checked_form(request)
    client_id = _int(form.get("client_id")) or 0
    picks = [{k: str(form.get(f"{k}_{pid}", "")) for k in ("name", "text", "image", "gallery", "url", "specs")} | {"id": str(pid)}
             for pid in form.getlist("ids")]
    try:
        done, skipped = sets.create_many(session, user, client_id, picks)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _back(f"/xuong-anh/bo?khach={client_id}&loi={quote(e.message)}")
    note = f"Đã làm bộ ảnh cho {done} sản phẩm." + (" Bỏ qua: " + "; ".join(skipped) if skipped else "")
    return _back(f"/xuong-anh/bo?khach={client_id}&ok={quote(note)}")


def _sheet_step(fn, anchor="#bo-anh"):
    async def handler(request: Request, sheet_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await checked_form(request)
        try:
            note = fn(session, user, sheet_id, form)
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return _page(request, session, user, sheet_id, http_status=400, error=e.message)
        return _back(f"/xuong-anh/bo/{sheet_id}?ok={quote(note)}{anchor}")
    return handler


router.post("/xuong-anh/bo/{sheet_id}/len-web")(_sheet_step(
    lambda s, u, i, f: sets.publish(s, u, i, drop_old=f.get("drop_old") == "1") and "Đã đưa bộ ảnh lên trang sản phẩm.",
    "#web"))
router.post("/xuong-anh/bo/{sheet_id}/lay-thong-so")(_sheet_step(
    lambda s, u, i, f: (lambda n: f"Đã lấy thêm {n} dòng thông số từ web. AI trên Z2 tự đối chiếu và tick Đã xác nhận; "
                                  "Codex sẽ tự soạn chữ ảnh 04." if n else
                        "Web không có thêm dòng thông số nào mới.")(sets.refill_from_web(s, u, i)),
    "#thong-so"))
router.post("/xuong-anh/bo/{sheet_id}/muc-tu-web")(_sheet_step(
    lambda s, u, i, f: "Đã lấy ảnh hộp mực từ web: " + sets.toner_from_web(
        s, u, i, str(f.get("oem", "")), str(f.get("pick", "")), note=f.get("note"))["name"] + ". Anh xem ảnh 05 rồi duyệt.",
    "#anh-05"))
router.post("/xuong-anh/bo/{sheet_id}/codex-04")(_sheet_step(
    lambda s, u, i, f: sets.ask_choose(s, u, i) and "Đã giao Codex trên Z2 soạn chữ ảnh 04, vài phút sau tải lại trang.",
    "#anh-04"))
@router.post("/xuong-anh/bo/{sheet_id}/lam-lai/{slot}")
async def set_redo_slot(request: Request, sheet_id: int, slot: str, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    await checked_form(request)
    try:
        sets.redo_slot(session, user, sheet_id, slot)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, sheet_id, http_status=400, error=e.message)
    return _back(f"/xuong-anh/bo/{sheet_id}?ok={quote(f'Đã làm lại ảnh {slot} theo hồ sơ mới, xem rồi duyệt lại.')}#bo-anh")


router.post("/xuong-anh/bo/{sheet_id}/hoan-tac-web")(_sheet_step(
    lambda s, u, i, f: sets.undo_publish(s, u, i) and "Đã đặt lại ảnh cũ của sản phẩm trên web.", "#web"))


@router.get("/xuong-anh/bo/{sheet_id}/tai-zalo")
def set_download_zalo(sheet_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    try:
        data, name = sets.zip_zalo(session, user, sheet_id)
    except BusinessError as e:
        if e.code != "NOT_APPROVED":
            raise
        raise BusinessError("NOT_APPROVED", e.message, status=403)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/xuong-anh/bo/{sheet_id}", response_class=HTMLResponse)
def set_page(request: Request, sheet_id: int, ok: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    return _page(request, session, user, sheet_id, notice=ok)


@router.post("/xuong-anh/bo/{sheet_id}/thong-so")
async def set_save(request: Request, sheet_id: int, user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    form = await checked_form(request)
    data = {k: [str(v) for v in form.getlist(k)] for k in ("label", "value", "source", "ok")}
    data.update({k: str(form.get(k, "")) for k in ("file_slug", "cta", "move", "subline", "tag")})
    try:
        sets.save_sheet(session, user, sheet_id, data)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, sheet_id, http_status=400, error=e.message)
    return _back(f"/xuong-anh/bo/{sheet_id}#thong-so")


@router.post("/xuong-anh/bo/{sheet_id}/noi-dung/{slot}")
async def set_save_slot(request: Request, sheet_id: int, slot: str, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await checked_form(request)
    data = {k: [str(v) for v in form.getlist(k)] for k in ("point_x", "point_y", "point_label", "row_label",
                                                           "row_oem", "row_compat")}
    data.update({k: str(form.get(k, "")) for k in ("fit", "features", "notes", "oem", "compat", "note")})
    try:
        sets.save_slot(session, user, sheet_id, slot, data, await _file(form, "photo"))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, sheet_id, http_status=400, error=e.message)
    return _back(f"/xuong-anh/bo/{sheet_id}#anh-{slot}")


@router.post("/xuong-anh/bo/{sheet_id}/o/{slot}")
async def set_add_slot(request: Request, sheet_id: int, slot: str, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    await checked_form(request)
    try:
        sets.add_slot(session, user, sheet_id, slot)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, sheet_id, http_status=400, error=e.message)
    return _back(f"/xuong-anh/bo/{sheet_id}#bo-anh")


@router.post("/xuong-anh/bo/{sheet_id}/duyet")
async def set_approve(request: Request, sheet_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    """Duyệt cả bộ: khách nội bộ duyệt một lần (ảnh vào Thư viện); khách ngoài là bước Nhóm duyệt."""
    await checked_form(request)
    sheet = sets.get_sheet(session, user, sheet_id)
    ids = [r["project"].id for r in sets.overview(session, sheet) if r["project"] and r["project"].status != "DONE"]
    action = "approve_publish" if sheet.client.package == "NOI_BO" else "team_ok"
    try:
        done, skipped = studio.batch_action(session, user, action, ids)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, sheet_id, http_status=400, error=e.message)
    note = f"Đã duyệt {done} ảnh." + (" Bỏ qua: " + "; ".join(skipped) if skipped else "")
    return _back(f"/xuong-anh/bo/{sheet_id}?ok={quote(note)}#bo-anh")


@router.get("/xuong-anh/bo/{sheet_id}/tong-hop.jpg")
def set_contact(sheet_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return Response(sets.contact_jpeg(session, user, sheet_id), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/xuong-anh/bo/{sheet_id}/tai")
def set_download(sheet_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    try:
        data, name = sets.zip_set(session, user, sheet_id)
    except BusinessError as e:
        if e.code != "NOT_APPROVED":
            raise
        raise BusinessError("NOT_APPROVED", e.message, status=403)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/xuong-anh/bo/{sheet_id}/anh/{slot}")
def set_slot_photo(sheet_id: int, slot: str, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Ảnh gốc đã tải cho ảnh 02 (mặt sau) / 05 (hộp mực): để bấm chọn điểm chú thích."""
    from .image_views import _image_response
    rel = sets.section(sets.get_sheet(session, user, sheet_id), slot).get("photo", "")
    if not rel:
        raise BusinessError("NOT_FOUND", "Chưa có ảnh.", status=404)
    return _image_response(rel)
