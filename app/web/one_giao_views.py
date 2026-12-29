"""Màn "Việc ONE giao" (anh Tuấn 29/12/2026): danh sách, công tắc nhận, trần riêng, so hai nguồn. Nghiệp vụ ở app/one_giao.py."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import one_giao, one_sync
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from ..web_publish import today_vn
from . import Page, form_data, render, web_user

router = APIRouter(include_in_schema=False)


@router.get("/khach-hang/{client_id}/viec-one-giao", response_class=HTMLResponse)
def page(request: Request, client_id: int, tt: str = "", ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    rows = one_giao.rows(session, client)
    tt = tt if tt in one_giao.FILTERS else ""
    return render(request, "viec_one_giao.jinja", user, client=client, linked=one_sync.linked(client), message=ok, error=loi,
                  KINDS=one_giao.KINDS, takes={k: one_giao.takes(client, k) for k in one_giao.KINDS},
                  caps={k: one_giao.cap(client, k) for k in one_giao.CAPS}, CAP_MAX=one_giao.CAP_MAX, ver=one_giao.version(client),
                  sources=one_giao.compare(session, client, today_vn()), DAYS=one_giao.DAYS, tt=tt, FILTERS=one_giao.FILTERS,
                  counts={k: sum(1 for r in rows if not k or r.group == k) for k in one_giao.FILTERS},
                  rows=Page(request, [r for r in rows if not tt or r.group == tt]))


@router.post("/khach-hang/{client_id}/viec-one-giao/{action}")
async def act(request: Request, client_id: int, action: str, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    back = f"/khach-hang/{client_id}/viec-one-giao"
    try:
        if action == "nhan":
            kind, on = form.get("kind", ""), form.get("on") == "1"
            one_giao.set_take(session, user, client_id, kind, on, form.get("ver"), today_vn())
            msg = f"{one_giao.KINDS[kind][0]}: " + ("app nhận lại việc ONE giao từ hôm nay." if on else
                                                   "app không nhận việc mới ONE giao. Việc đã nhận vẫn làm tiếp.")
        elif action == "tran":
            one_giao.set_caps(session, user, client_id, form, form.get("ver"))
            msg = "Đã lưu số bài ONE giao tối đa mỗi tuần."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return RedirectResponse(f"{back}?loi={quote(e.message)}", status_code=303)
    return RedirectResponse(f"{back}?ok={quote(msg)}", status_code=303)
