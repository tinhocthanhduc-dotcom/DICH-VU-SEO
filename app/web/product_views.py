"""Trang "Giới thiệu sản phẩm": chọn sản phẩm trên web, xem nội dung đã có, tạo bài Facebook / Zalo kèm ảnh."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import product_post, web_index
from ..db import get_session
from ..errors import BusinessError
from ..models import CHANNELS, User, WebConnection
from . import Page, form_data, render, templates, web_user

router = APIRouter(include_in_schema=False)
templates.env.globals.update(PRODUCT_PURPOSES=product_post.PURPOSES, product_blockers=product_post.blockers,
                             PRODUCT_ANGLES=product_post.ANGLES)


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@router.get("/khach-hang/{client_id}/gioi-thieu", response_class=HTMLResponse)
def product_list(request: Request, client_id: int, tim: str = "", ok: str = "", loi: str = "",
                 user: User = Depends(web_user), session: Session = Depends(get_session)):
    client, rows = product_post.products(session, user, client_id, tim)
    data_ok, note = product_post.data_state(session, client)
    return render(request, "product_posts.jinja", user, client=client, rows=Page(request, rows), tim=tim,
                  data_ok=data_ok, note=note, message=ok or None, error=loi or None)


def _detail(request, session, user, client_id, wp_id, http_status=200, **extra):
    client, _ = product_post.products(session, user, client_id)
    w = product_post.product_of(session, client.id, wp_id)
    found = product_post.check(session, client, w)
    targets = [(f"product:{w.wp_id}", "Chính trang sản phẩm này (app chỉ soạn đề xuất, không ghi đè)")]
    by_link = {x.link: x for x in web_index.items(session, user, client.id)[1] if x.kind in product_post.UPDATABLE}
    for r in found.items:
        if r.kind in ("OTHER_PURPOSE", "NEAR", "SAME"):
            o = by_link.get(r.link)
            if o is not None:
                targets.append((f"{o.kind}:{o.wp_id}", f"{r.title} ({r.label.lower()}; duyệt xong thay đúng bài này)"))
    return render(request, "product_post.jinja", user, http_status=http_status, client=client, w=w, found=found,
                  model=product_post.primary_model(w.title), maker=product_post.maker_of(w.title),
                  channels={k: CHANNELS[k] for k in product_post.SOCIAL}, today=product_post.today(),
                  has_conn=session.get(WebConnection, client.id) is not None, targets=targets, **extra)


@router.get("/khach-hang/{client_id}/gioi-thieu/{wp_id}", response_class=HTMLResponse)
def product_detail(request: Request, client_id: int, wp_id: int, ok: str = "", loi: str = "",
                   user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _detail(request, session, user, client_id, wp_id, message=ok or None, error=loi or None)


@router.post("/khach-hang/{client_id}/gioi-thieu/{wp_id}/tao")
async def product_create(request: Request, client_id: int, wp_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        item = product_post.start(session, user, client_id, wp_id, form.get("channel", ""), form.get("planned_date", ""),
                                  form.get("purpose", "QUANG_BA"), form.get("reason", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _detail(request, session, user, client_id, wp_id, http_status=400, error=e.message, form=form)
    return _back(f"/bai/{item.id}")


@router.post("/khach-hang/{client_id}/gioi-thieu/{wp_id}/cap-nhat")
async def product_propose_update(request: Request, client_id: int, wp_id: int, user: User = Depends(web_user),
                                 session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        item = product_post.propose_update(session, user, client_id, wp_id, form.get("target", ""), form.get("note", ""),
                                           form.get("planned_date", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _detail(request, session, user, client_id, wp_id, http_status=400, error=e.message, form_b=form)
    return _back(f"/bai/{item.id}")


@router.post("/khach-hang/{client_id}/gioi-thieu/{wp_id}/chu-de-khac")
async def product_new_topic(request: Request, client_id: int, wp_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    form = await form_data(request)
    angle = form.get("angle_text", "").strip() or form.get("angle", "")
    try:
        item = product_post.write_new_topic(session, user, client_id, wp_id, form.get("title", ""), angle,
                                            form.get("planned_date", ""), form.get("reason", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _detail(request, session, user, client_id, wp_id, http_status=400, error_c=e.message, form_c=form,
                       near_c=e.code == "NEAR_EXISTING")
    return _back(f"/bai/{item.id}")


@router.post("/bai/{item_id}/theo-san-pham-moi")
async def product_refresh(request: Request, item_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    await form_data(request)
    try:
        product_post.refresh_from_web(session, user, item_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        from .content_views import _item_page
        return _item_page(request, session, user, item_id, http_status=400, error=e.message)
    return _back(f"/bai/{item_id}#san-pham")


@router.post("/khach-hang/{client_id}/gioi-thieu/lay-ve")
async def product_sync(request: Request, client_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await form_data(request)
    back = f"/khach-hang/{client_id}/gioi-thieu" + (f"/{form['sp']}" if form.get("sp", "").isdigit() else "")
    try:
        counts = web_index.sync_client(session, user, client_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        return _back(f"{back}?loi=Lấy bài từ web không được: {e.message}")
    return _back(f"{back}?ok=Đã lấy lại dữ liệu web ({counts.get('product', 0)} sản phẩm).")


@router.post("/bai/{item_id}/thong-so")
async def product_specs(request: Request, item_id: int, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        product_post.save_specs(session, user, item_id, form.get("specs", ""), form.get("checked") == "1")
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        from .content_views import _item_page
        return _item_page(request, session, user, item_id, http_status=400, error=e.message)
    return _back(f"/bai/{item_id}#san-pham")
