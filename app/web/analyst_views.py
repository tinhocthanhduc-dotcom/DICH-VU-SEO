"""Màn Trợ lý phân tích (B23): số tuần qua theo kênh + đề xuất tuần, Làm / Bỏ qua / Đã làm, chạy ngay (Chủ)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import analyst as svc
from .. import clients as client_svc
from ..db import get_session
from ..errors import BusinessError
from ..models import REC_KINDS, REC_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    new, done = svc.listing(session, user, client.id)
    last = svc.last_run(session, client.id)
    return render(request, "analyst.jinja", user, http_status=http_status, client=client, rows=new, done=done,
                  last=last, table=svc.table(last), KINDS=REC_KINDS, STATUSES=REC_STATUSES, MAX_SHOWN=svc.MAX_SHOWN,
                  **extra)


@router.get("/khach-hang/{client_id}/tro-ly", response_class=HTMLResponse)
def rec_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/tro-ly/{action}")
async def rec_action(request: Request, client_id: int, action: str, user: User = Depends(web_user),
                     session: Session = Depends(get_session)):
    client_svc.get_client(session, user, client_id)
    form = await form_data(request)
    back = form.get("ve", "")
    try:
        if action == "chay":
            res = svc.run_now(session, user, client_id)
            msg = f"Đã phân tích: {res.found} đề xuất." + (" " + " ".join(res.notes) if res.notes else "")
        elif action in ("bo-qua", "da-lam", "ke-hoach"):
            raw = form.get("ma", "")
            if not raw.isdigit():
                raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
            if action == "ke-hoach":
                r = svc.ask_plan(session, user, client_id, int(raw), form.get("may", "codex"))
                return RedirectResponse(f"/chien-dich/{r.campaign_id}?ok=" + quote(
                    "Đã nhờ Giám đốc AI soạn lại kế hoạch theo đề xuất. Bản mới là nháp, anh duyệt như thường."),
                    status_code=303)
            r = svc.decide(session, user, client_id, int(raw), "BO_QUA" if action == "bo-qua" else "DA_LAM")
            msg = (f"Đã bỏ qua \"{r.title}\", {svc.SKIP_DAYS // 7} tuần sau mới đề xuất lại." if r.status == "BO_QUA"
                   else f"Đã ghi nhận làm xong \"{r.title}\".")
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        if back == "dieu-hanh":
            return RedirectResponse("/dieu-hanh?loi=" + quote(e.message), status_code=303)
        return _page(request, session, user, client_id, http_status=400, error=e.message)
    if back == "dieu-hanh":
        return RedirectResponse("/dieu-hanh?ok=" + quote(msg), status_code=303)
    return RedirectResponse(f"/khach-hang/{client_id}/tro-ly?ok=" + quote(msg), status_code=303)
