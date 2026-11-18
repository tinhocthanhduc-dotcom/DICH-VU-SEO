"""Cài đặt › Cổng tải lên cửa hàng: Chủ tạo / thu hồi mã tải lên 8 số cho điện thoại trong cửa hàng (app/lan_upload.py)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import lan_upload as lan
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)
PAGE = "/cai-dat/cong-tai-len"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới quản lý mã tải lên.", status=403)


def _page(request: Request, user: User, session: Session, new_code: str = "", new_label: str = "", error: str = "",
          ok: str = "", status: int = 200):
    users = session.scalars(select(User).where(User.active.is_(True)).order_by(User.full_name)).all()
    return render(request, "lan_codes.jinja", user, http_status=status, rows=lan.list_codes(session), users=users,
                  clients=client_svc.list_clients(session, user), lan_url=get_settings().lan_upload_url,
                  new_code=lan.pretty(new_code) if new_code else "", new_label=new_label, error=error, ok=ok)


@router.get(PAGE, response_class=HTMLResponse)
def page(request: Request, ok: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    _owner(user)
    return _page(request, user, session, ok=ok[:200])


@router.post(PAGE + "/tao", response_class=HTMLResponse)
async def create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    """Tạo mã rồi hiện thẳng trên trang (không đưa mã lên địa chỉ trang). Mã chỉ hiện một lần."""
    _owner(user)
    form = await form_data(request)

    def num(key: str) -> int:
        try:
            return int(form.get(key, ""))
        except ValueError:
            return 0

    try:
        row, code = lan.create_code(session, user, form.get("label", ""), num("user_id"), num("client_id"))
    except BusinessError as e:
        session.rollback()
        return _page(request, user, session, error=e.message, status=400)
    return _page(request, user, session, new_code=code, new_label=row.label)


@router.post(PAGE + "/{code_id}/thu-hoi")
async def revoke(request: Request, code_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    _owner(user)
    await form_data(request)
    row = lan.revoke_code(session, user, code_id)
    return RedirectResponse(f"{PAGE}?ok=Đã thu hồi mã \"{row.label}\"", status_code=303)
