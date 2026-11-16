"""Trung tâm điều hành (Growth OS Đợt 4, D4-4): thẻ chiến dịch, hàng chờ duyệt chung, cảnh báo, chi phí AI."""
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import campaigns, content, ops_center, team
from ..db import get_session
from ..errors import BusinessError
from ..models import CAMPAIGN_STATUSES, PLAN_STATUSES, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)


@router.get("/dieu-hanh", response_class=HTMLResponse)
def page(request: Request, ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    return render(request, "ops.jinja", user, o=ops_center.build(session, user), now=datetime.now(timezone.utc),
                  CAMPAIGN_STATUSES=CAMPAIGN_STATUSES, PLAN_STATUSES=PLAN_STATUSES, message=ok, error=loi)


@router.post("/dieu-hanh/{kind}/{item_id}/{action}")
async def act(kind: str, item_id: int, action: str, request: Request, user: User = Depends(web_user),
              session: Session = Depends(get_session)):
    """Nút trên thẻ hàng chờ: gọi đúng hàm nghiệp vụ của từng loại (kiểm quyền, kiểm trạng thái như trang gốc)."""
    form = await form_data(request)
    try:
        if kind == "bai" and action == "duyet":
            item = content.get_item(session, user, item_id)
            if item.client.package == "NOI_BO":
                content.approve_and_publish(session, user, item_id)
                msg = f"Đã duyệt và đăng \"{item.title}\"."
            else:
                content.team_approve(session, user, item_id)
                msg = f"Nhóm đã duyệt \"{item.title}\", chờ gửi khách."
        elif kind == "phieu" and action in ("hoan", "bo-hoan"):
            team.set_hold(session, user, item_id, action == "hoan")
            msg = "Đã hoãn: việc này không tự đăng." if action == "hoan" else "Đã bỏ hoãn: Zalo sẽ báo lại trước khi tự đăng."
        elif kind == "phieu" and action == "tu-choi":
            team.skip(session, user, item_id)
            msg = "Đã bỏ phiếu."
        elif kind == "ke-hoach" and action == "duyet":
            p = campaigns.approve_plan(session, user, item_id)
            msg = f"Đã duyệt kế hoạch phiên bản {p.version}."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status not in (400, 403, 409):
            raise
        session.rollback()
        return RedirectResponse("/dieu-hanh?loi=" + quote(e.message), status_code=303)
    del form
    return RedirectResponse("/dieu-hanh?ok=" + quote(msg), status_code=303)
