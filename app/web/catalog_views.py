"""Growth OS Đợt 2: màn Sản phẩm của khách (danh sách, chi tiết, ghép trang web, hồ sơ sản phẩm)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import products as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import BRIEF_STATUSES, FACT_KINDS, MARGIN_BANDS, PRODUCT_SOURCES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)
CTX = dict(MARGIN_BANDS=MARGIN_BANDS, PRODUCT_SOURCES=PRODUCT_SOURCES, FACT_KINDS=FACT_KINDS,
           BRIEF_STATUSES=BRIEF_STATUSES)


def _list(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    q = request.query_params.get("q", "")
    return render(request, "products.jinja", user, client=client, q=q,
                  rows=svc.list_products(session, user, client.id, q), **CTX, **extra)


def _detail(request, session, user, product_id, **extra):
    p = svc.get_product(session, user, product_id)
    brief = svc.latest_brief(session, p)
    return render(request, "product.jinja", user, client=p.client, p=p, brief=brief,
                  history=svc.briefs(session, p), candidates=svc.web_candidates(session, p),
                  verified=svc.verified_facts(brief), **CTX, **extra)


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
            msg = f"Đã thêm thông số từ web vào hồ sơ phiên bản {b.version}. Kiểm từng dòng rồi đổi nhãn."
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
