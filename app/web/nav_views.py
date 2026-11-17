"""Lối vào menu trên (rà soát màn hình Đợt 3): Nội dung, Bán hàng, Cài đặt."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..clients import _visible
from ..db import get_session
from ..models import Client, User
from . import render, web_user
from .nav import SECTION_TAB

router = APIRouter(include_in_schema=False)


def _go(section: str, user: User, session: Session) -> RedirectResponse:
    """Chỉ có 1 khách đang làm thì đi thẳng vào thẻ của khách đó, nhiều khách thì chọn khách trước."""
    ids = session.scalars(_visible(user).with_only_columns(Client.id).where(Client.status != "ENDED").limit(2)).all()
    if len(ids) == 1:
        return RedirectResponse(f"/khach-hang/{ids[0]}{SECTION_TAB[section]}", status_code=303)
    return RedirectResponse(f"/khach-hang?nhom={section}", status_code=303)


@router.get("/noi-dung")
def content(user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _go("noi-dung", user, session)


@router.get("/ban-hang")
def sales(user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _go("ban-hang", user, session)


@router.get("/cai-dat", response_class=HTMLResponse)
def settings(request: Request, user: User = Depends(web_user)):
    return render(request, "settings.jinja", user)
