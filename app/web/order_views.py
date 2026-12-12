"""Growth OS Đợt 3 (D3-8): màn Đơn hàng (nhập tay / dán CSV tới khi nối ERP) và quy thuộc."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import erp_sync
from .. import orders as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import ATTRIBUTION_LEVELS, LEAD_CHANNELS, ORDER_KINDS, ORDER_STATUSES, User
from . import Page, checked_form, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "orders.jinja", user, client=client, rows=Page(request, svc.list_orders(session, user, client.id, limit=None)),
                  ORDER_KINDS=ORDER_KINDS, ORDER_STATUSES=ORDER_STATUSES, LEAD_CHANNELS=LEAD_CHANNELS,
                  ATTRIBUTION_LEVELS=ATTRIBUTION_LEVELS, CSV_COLS=svc.CSV_COLS, erp_on=erp_sync.enabled(),
                  erp_last=erp_sync.last_run(session), **extra)


@router.get("/khach-hang/{client_id}/don-hang", response_class=HTMLResponse)
def order_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/don-hang/{action}")
async def order_action(request: Request, client_id: int, action: str, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    client_svc.get_client(session, user, client_id)
    form = {k: v for k, v in (await checked_form(request)).items() if isinstance(v, str)}
    try:
        if action == "them":
            o = svc.save(session, user, client_id, form)
            msg = f"Đã ghi {o.ext_id}: {svc.attr_label(o)}."
        elif action == "dong-bo":
            if not user.is_owner:
                raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ bấm đồng bộ app quản lý.", status=403)
            try:
                msg = "Đã đọc app quản lý. " + erp_sync.run(session, user).summary()
            except BusinessError as e:
                raise BusinessError("INVALID", e.message, status=400) from None
            from .. import one_sync
            if one_sync.enabled():  # cùng nút: đọc luôn khách hỏi từ ONE (11/12/2026)
                try:
                    msg += " " + one_sync.run(session).summary()
                except BusinessError as e:
                    msg += f" Chưa đọc được khách hỏi từ ONE: {e.message}"
                from .. import one_inquiries
                try:  # cùng nút: gửi khách hỏi mới (bình luận hỏi giá) sang ONE (12/12/2026)
                    msg += " " + one_inquiries.summary(one_inquiries.run(session))
                except BusinessError as e:
                    msg += f" Chưa gửi được khách hỏi sang ONE: {e.message}"
                from .. import one_tasks
                try:  # cùng nút: gửi luôn hàng việc chờ sang ONE
                    msg += " " + one_tasks.summary(one_tasks.run(session))
                except BusinessError as e:
                    msg += f" Chưa gửi được việc chờ sang ONE: {e.message}"
                from .. import one_work
                try:  # cùng nút: nhận việc ONE giao, gửi kết quả về ONE (12/12/2026)
                    msg += " " + one_work.summary(one_work.run(session, user))
                except BusinessError as e:
                    msg += f" {e.message}"
        elif action == "dan-csv":
            msg = f"Đã nhập {svc.import_csv(session, user, client_id, form.get('csv', ''))} dòng."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, error=e.message, form=form, http_status=400)
    return RedirectResponse(f"/khach-hang/{client_id}/don-hang?ok=" + quote(msg), status_code=303)
