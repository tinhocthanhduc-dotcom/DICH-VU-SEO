"""Màn Cơ hội bán hàng (PRD 5.2): đề xuất tuần này, Bỏ qua / Đã làm, quét ngay (Chủ)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import auto_campaigns as auto_svc
from .. import sales_opps as svc
from ..db import get_session
from ..errors import BusinessError
from ..models import MARGIN_BANDS, SALES_OPP_KINDS, SALES_OPP_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    new, done = svc.listing(session, user, client.id)
    return render(request, "sales_opps.jinja", user, http_status=http_status, client=client, rows=new, done=done,
                  last=svc.last_scan(session, client.id), KINDS=SALES_OPP_KINDS, STATUSES=SALES_OPP_STATUSES,
                  MARGIN_BANDS=MARGIN_BANDS, MAX_SHOWN=svc.MAX_SHOWN, GOALS=svc.GOALS, auto=auto_svc.settings(session, client.id),
                  AUTO_MAX=auto_svc.MAX_PER_WEEK, AUTO_RUN_HOURS=auto_svc.RUN_AFTER_HOURS, **extra)


@router.get("/khach-hang/{client_id}/co-hoi-ban", response_class=HTMLResponse)
def opp_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/co-hoi-ban/{action}")
async def opp_action(request: Request, client_id: int, action: str, user: User = Depends(web_user),
                     session: Session = Depends(get_session)):
    client_svc.get_client(session, user, client_id)
    form = await form_data(request)
    try:
        if action == "quet":
            res = svc.scan_now(session, user, client_id)
            msg = f"Đã quét: {res.found} đề xuất." + (" " + " ".join(res.notes) if res.notes else "")
        elif action == "tu-tao":
            st = auto_svc.save_settings(session, user, client_id, form.get("bat") == "1", form.get("so", ""))
            msg = (f"Đã bật tự tạo nháp: tối đa {st['per_week']} nháp mỗi tuần." if st["on"] and st["per_week"]
                   else "Đã tắt tự tạo nháp chiến dịch.")
        elif action == "tu-chay":
            st = auto_svc.save_auto_run(session, user, client_id, form.get("bat") == "1")
            msg = (f"Đã bật Tự chạy: nháp chiến dịch Zalo báo xong {auto_svc.RUN_AFTER_HOURS} giờ thì máy tự Chạy."
                   if st["tu_chay"] else "Đã tắt Tự chạy: nháp chiến dịch chờ anh bấm Chạy.")
        elif action in ("bo-qua", "da-lam"):
            raw = form.get("ma", "")
            if not raw.isdigit():
                raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
            o = svc.decide(session, user, client_id, int(raw), "BO_QUA" if action == "bo-qua" else "DA_LAM")
            msg = (f"Đã bỏ qua {o.key}, {svc.SKIP_DAYS // 7} tuần sau mới đề xuất lại." if o.status == "BO_QUA"
                   else f"Đã ghi nhận làm xong {o.key}.")
        elif action == "tao-chien-dich":
            raw = form.get("ma", "")
            if not raw.isdigit():
                raise BusinessError("NOT_FOUND", "Không tìm thấy đề xuất.", status=404)
            try:  # anh chốt 22/11/2026: bấm tay cũng ra nháp đủ bộ (kế hoạch, landing, bài FB, bộ ảnh)
                c = auto_svc.make_draft(session, user, client_svc.get_client(session, user, client_id), int(raw),
                                        by_hand=True)
            except BusinessError as e:
                if e.code != auto_svc.NO_FULL_DRAFT:
                    raise
                session.rollback()
                o = svc.create_campaign(session, user, client_id, int(raw))
                return RedirectResponse(f"/chien-dich/{o.campaign_id}?ok=" + quote(
                    f"{e.message} Nên app chỉ tạo chiến dịch trống: soạn kế hoạch rồi duyệt như thường."), status_code=303)
            st = auto_svc.settings(session, client_id)
            tail = (f"App sẽ nhắn Zalo kèm link Hoãn, {auto_svc.RUN_AFTER_HOURS} giờ sau tự Chạy." if st["tu_chay"]
                    else "Anh xem rồi bấm Chạy.")
            return RedirectResponse(f"/chien-dich/{c.id}?ok=" + quote(
                "Đã tạo nháp đủ bộ: kế hoạch, landing, bài Facebook, bộ ảnh (máy đang làm). " + tail)
                + "#nhap-tu-dong", status_code=303)
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, http_status=400, error=e.message)
    return RedirectResponse(f"/khach-hang/{client_id}/co-hoi-ban?ok=" + quote(msg), status_code=303)
