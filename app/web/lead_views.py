"""Growth OS Đợt 3 (D3-4): màn Khách hỏi, form nhanh dùng trên điện thoại."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import campaigns as campaign_svc
from .. import clients as client_svc
from .. import leads as svc
from .. import one_sync
from .. import products as product_svc
from ..db import get_session
from ..errors import BusinessError
from ..models import LEAD_CHANNELS, LEAD_EVIDENCE, LEAD_STATUSES, User
from . import Page, checked_form, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    campaigns = [c for c in campaign_svc.list_campaigns(session, user, client.id) if c.status != "NHAP"]
    return render(request, "leads.jinja", user, client=client, one_on=one_sync.linked(client),
                  same=one_sync.maybe_same(session, client) if one_sync.linked(client) else {},
                  one_last=one_sync.last_run(session) if one_sync.linked(client) else {}, rows=Page(request, svc.recent(session, user, client.id, limit=None), 30),
                  products=product_svc.list_products(session, user, client.id), campaigns=campaigns,
                  LEAD_CHANNELS=LEAD_CHANNELS, LEAD_STATUSES=LEAD_STATUSES, LEAD_EVIDENCE=LEAD_EVIDENCE, **extra)


@router.get("/khach-hang/{client_id}/khach-hoi", response_class=HTMLResponse)
def lead_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
              session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/khach-hoi/them")
async def lead_add(request: Request, client_id: int, user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    form = {k: v for k, v in (await checked_form(request)).items() if isinstance(v, str)}
    try:
        lead = svc.record(session, user, client_id, form)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, error=e.message, form=form, http_status=400)
    msg = f"Đã ghi {lead.code}."
    msg += f" Gắn chiến dịch {lead.campaign.code}." if lead.campaign else " Chưa gắn chiến dịch."
    return RedirectResponse(f"/khach-hang/{client_id}/khach-hoi?ok=" + quote(msg), status_code=303)


@router.post("/khach-hoi/{lead_id}/trang-thai")
async def lead_status(request: Request, lead_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    lead = svc.get_lead(session, user, lead_id)
    form = await checked_form(request)
    svc.set_status(session, user, lead.id, str(form.get("status") or ""), str(form.get("erp_quote_id") or ""),
                   str(form.get("erp_order_id") or ""))
    return RedirectResponse(f"/khach-hang/{lead.client_id}/khach-hoi?ok=" + quote(f"Đã cập nhật {lead.code}."),
                            status_code=303)


@router.post("/khach-hoi/{lead_id}/gop")
async def lead_merge(request: Request, lead_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await checked_form(request)
    lead = svc.get_lead(session, user, lead_id)
    client_id, mine = lead.client_id, str(form.get("vao") or "")
    try:
        kept = one_sync.merge_by_hand(session, user, lead_id, int(mine) if mine.isdigit() else 0)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, error=e.message, http_status=400)
    return RedirectResponse(f"/khach-hang/{client_id}/khach-hoi?ok=" + quote(f"Đã gộp vào {kept.code}."), status_code=303)


# ---------- Ghi cuộc gọi hotline (3 chạm) ----------

def _call_page(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    today = [r for r in svc.recent(session, user, client.id, limit=10) if r.need.startswith(svc.CALL_PREFIX)][:5]
    return render(request, "call_log.jinja", user, client=client, SOURCES=svc.CALL_SOURCES, NEEDS=svc.CALL_NEEDS,
                  recent=today, LEAD_CHANNELS=LEAD_CHANNELS, **extra)


@router.get("/ghi-goi")
def call_home(user: User = Depends(web_user), session: Session = Depends(get_session)):
    cid = svc.home_client_id(session, user)
    return RedirectResponse(f"/khach-hang/{cid}/ghi-goi" if cid else "/khach-hang?nhom=ban-hang", status_code=303)


@router.get("/khach-hang/{client_id}/ghi-goi", response_class=HTMLResponse)
def call_form(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
              session: Session = Depends(get_session)):
    return _call_page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/ghi-goi")
async def call_add(request: Request, client_id: int, user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    form = {k: v for k, v in (await checked_form(request)).items() if isinstance(v, str)}
    try:
        lead = svc.record_call(session, user, client_id, form)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _call_page(request, session, user, client_id, error=e.message, form=form, http_status=400)
    msg = f"Đã ghi cuộc gọi {lead.code} ({svc.CALL_SOURCES[lead.channel]})."
    return RedirectResponse(f"/khach-hang/{client_id}/ghi-goi?ok=" + quote(msg), status_code=303)
