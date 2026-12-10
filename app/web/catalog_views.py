"""Growth OS Đợt 2: màn Sản phẩm của khách (danh sách, chi tiết, ghép trang web, hồ sơ sản phẩm) + tin đăng sàn."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import listings as listing_svc
from .. import intake_photos, intake_publish
from .. import product_intake as intake_svc
from .. import products as svc
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import (BRIEF_STATUSES, FACT_KINDS, INTAKE_STATUSES, LISTING_CHANNELS, LISTING_STATUSES, MARGIN_BANDS,
                      PRODUCT_SOURCES, User)
from . import Page, form_data, render, web_user

router = APIRouter(include_in_schema=False)
CTX = dict(MARGIN_BANDS=MARGIN_BANDS, PRODUCT_SOURCES=PRODUCT_SOURCES, FACT_KINDS=FACT_KINDS,
           BRIEF_STATUSES=BRIEF_STATUSES, LISTING_CHANNELS=LISTING_CHANNELS, LISTING_STATUSES=LISTING_STATUSES)


def _list(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    q = request.query_params.get("q", "")
    return render(request, "products.jinja", user, client=client, q=q,
                  rows=Page(request, svc.list_products(session, user, client.id, q)), **CTX, **extra)


def _detail(request, session, user, product_id, **extra):
    p = svc.get_product(session, user, product_id)
    brief = svc.latest_brief(session, p)
    return render(request, "product.jinja", user, client=p.client, p=p, brief=brief,
                  history=svc.briefs(session, p), candidates=svc.web_candidates(session, p),
                  verified=svc.verified_facts(brief), listings=listing_svc.for_product(session, p), **CTX, **extra)


@router.get("/khach-hang/{client_id}/san-pham", response_class=HTMLResponse)
def product_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    return _list(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/san-pham/them")
async def product_add(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        p = svc.save_manual(session, user, client_id, form)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _list(request, session, user, client_id, error=e.message, form=form, http_status=400)
    return RedirectResponse(f"/san-pham/{p.id}?ok=" + quote(f"Đã thêm {p.ext_code}."), status_code=303)


@router.get("/san-pham/{product_id}", response_class=HTMLResponse)
def product_detail(request: Request, product_id: int, ok: str = "", user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    return _detail(request, session, user, product_id, message=ok)


@router.post("/san-pham/{product_id}/{action}")
async def product_action(request: Request, product_id: int, action: str, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    p = svc.get_product(session, user, product_id)
    form = await form_data(request)
    try:
        if action == "sua":
            svc.save_manual(session, user, p.client_id, form, product_id=p.id)
            msg = "Đã lưu sản phẩm."
        elif action == "ghep-web":
            raw = (form.get("web_item_id") or "").strip()
            svc.link_web(session, user, p.id, int(raw) if raw.isdigit() else None)
            msg = "Đã ghép trang trên web." if raw.isdigit() else "Đã bỏ ghép trang trên web."
        elif action == "ho-so":
            b = svc.save_brief(session, user, p.id, form)
            msg = f"Đã lưu hồ sơ phiên bản {b.version}."
        elif action == "lay-tu-web":
            b = svc.draft_from_web(session, user, p.id)
            msg = f"Đã thêm thông số từ web vào hồ sơ phiên bản {b.version}. Máy tự đối chiếu với web và xác nhận ở lượt quét mỗi giờ."
        elif action in ("tin-shopee", "tin-tiktok"):
            li = listing_svc.create(session, user, p.id, action.removeprefix("tin-").upper())
            return RedirectResponse(f"/tin-san/{li.id}", status_code=303)
        elif action == "xac-nhan":
            b = svc.confirm_brief(session, user, p.id)
            msg = f"Đã xác nhận hồ sơ phiên bản {b.version}."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _detail(request, session, user, product_id, error=e.message, http_status=400)
    return RedirectResponse(f"/san-pham/{product_id}?ok=" + quote(msg), status_code=303)


# ---------- Tin đăng sàn (Shopee, TikTok Shop): soạn, duyệt, tải gói đăng tay, dán link ----------

def _listing(request, session, user, listing_id, **extra):
    li = listing_svc.get_listing(session, user, listing_id)
    p = li.product
    return render(request, "listing.jinja", user, client=p.client, p=p, li=li, limits=listing_svc.LIMITS[li.channel],
                  problems=listing_svc.problems(session, li), images=listing_svc.set_images(session, p),
                  changed=listing_svc.mismatch(session, li), **CTX, **extra)


@router.get("/tin-san/{listing_id}", response_class=HTMLResponse)
def listing_detail(request: Request, listing_id: int, ok: str = "", user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    return _listing(request, session, user, listing_id, message=ok)


@router.get("/tin-san/{listing_id}/tai-ve")
def listing_download(listing_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    data, name = listing_svc.export_zip(session, user, listing_id)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/tin-san/{listing_id}/{action}")
async def listing_action(request: Request, listing_id: int, action: str, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    listing_svc.get_listing(session, user, listing_id)
    form = await form_data(request)
    try:
        if action == "luu":
            listing_svc.save(session, user, listing_id, form.get("title", ""), form.get("description", ""))
            msg = "Đã lưu tin."
        elif action == "soan-lai":
            li = listing_svc.redraft(session, user, listing_id)
            brief = svc.latest_brief(session, li.product)
            msg = ("Đã soạn lại tên và mô tả từ sản phẩm + hồ sơ đã xác nhận." if brief and brief.status == "DA_KIEM" else
                   "Đã soạn lại, nhưng hồ sơ sản phẩm chưa xác nhận nên chưa có thông số. Vào trang sản phẩm, "
                   "xác nhận hồ sơ rồi bấm Soạn lại từ hồ sơ lần nữa.")
        elif action == "duyet":
            listing_svc.approve(session, user, listing_id)
            msg = "Đã duyệt. Tải gói về đăng tay, đăng xong dán link tin."
        elif action == "da-dang":
            listing_svc.mark_posted(session, user, listing_id, form.get("link", ""))
            msg = "Đã ghi tin đã đăng."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _listing(request, session, user, listing_id, error=e.message, http_status=400)
    return RedirectResponse(f"/tin-san/{listing_id}?ok=" + quote(msg), status_code=303)


# ---------- Sản phẩm từ ảnh (cổng tải, 25/11/2026) ----------

def _intakes(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    rows = Page(request, intake_svc.list_rows(session, user, client.id, limit=None), 30)
    return render(request, "product_intakes.jinja", user, client=client, rows=rows,
                  photos={r.id: intake_svc.photos(session, r) for r in rows}, INTAKE_STATUSES=INTAKE_STATUSES,
                  sets={r.id: getattr(intake_photos.sheet_of(session, r), "id", None) for r in rows
                        if r.status in ("LAM_ANH", "CO_ANH")},
                  publish_on=intake_publish.enabled(), erp_web_url=get_settings().erp_web_url.rstrip("/"), **extra)


@router.get("/khach-hang/{client_id}/san-pham-tu-anh", response_class=HTMLResponse)
def intake_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _intakes(request, session, user, client_id, message=ok[:200])


@router.post("/san-pham-tu-anh/{intake_id}/chon")
async def intake_choose(request: Request, intake_id: int, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    row = intake_svc.get_row(session, user, intake_id)
    try:
        pid = int(form.get("product_id") or 0)
    except ValueError:
        pid = 0
    try:
        row = intake_svc.choose(session, user, intake_id, pid or None, form.get("code", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _intakes(request, session, user, row.client_id, error=e.message, http_status=400)
    return RedirectResponse(intake_svc.page_of(row.client_id) + "?ok=" + quote(intake_svc.message(row))
                            + f"#p{row.id}", status_code=303)


@router.post("/san-pham-tu-anh/{intake_id}/bo-qua")
async def intake_skip(request: Request, intake_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    await form_data(request)
    row = intake_svc.skip(session, user, intake_id)
    return RedirectResponse(intake_svc.page_of(row.client_id) + "?ok=" + quote("Đã bỏ qua đợt ảnh này."),
                            status_code=303)
