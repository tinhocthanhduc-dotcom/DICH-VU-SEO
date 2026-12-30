"""Đánh giá Google của khách: link + mã QR + thẻ in cho thợ + tin Zalo mẫu + ghi số sao theo ngày."""
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import google_business as gbp
from .. import google_reviews, one_reviews, permissions, review_replies, reviews
from ..db import get_session
from ..errors import BusinessError
from ..models import REPLY_STATUSES, User
from . import Page, form_data, render, web_user

router = APIRouter(include_in_schema=False)


def _page(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    snaps = reviews.snapshots(session, client.id)
    google_state = google_reviews.state(session, client.id)
    google_at = datetime.fromisoformat(google_state["luc"]) if google_state.get("luc") else None
    return render(request, "reviews.jinja", user, client=client, snaps=snaps,
                  messages=reviews.messages(client) if client.review_link else [],
                  qr=reviews.qr_data_uri(client.review_link, 6) if client.review_link else "",
                  today=datetime.now(reviews.VN).date().isoformat(),
                  replies=Page(request, review_replies.list_for(session, client.id, limit=None), 20), REPLY_STATUSES=REPLY_STATUSES,
                  one_replies=one_reviews.flowing(session, client), google_on=gbp.ready(session, client.id) is not None,
                  google_state=google_state, google_at=google_at, can_post=permissions.can_approve(session, user), **extra)


def _back(client_id: int, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/khach-hang/{client_id}/danh-gia?ok=" + quote(msg), status_code=303)


@router.get("/khach-hang/{client_id}/danh-gia", response_class=HTMLResponse)
def review_page(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/danh-gia/{action}")
async def review_action(request: Request, client_id: int, action: str, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        if action == "link":
            reviews.save_link(session, user, client_id, form.get("review_link", ""))
            msg = "Đã lưu link đánh giá."
        elif action == "ghi-so":
            s = reviews.add_snapshot(session, user, client_id, form.get("rating", ""), form.get("count", ""),
                                     form.get("taken_on", ""), form.get("note", ""))
            msg = f"Đã ghi {s.rating:g} sao, {s.count} đánh giá ngày {s.taken_on:%d/%m/%Y}."
        elif action == "dan":
            review_replies.add(session, user, client_id, form.get("author", ""), form.get("stars", ""),
                               form.get("review_text", ""))
            msg = "Đã nhận đánh giá. Máy trên Z2 sẽ soạn câu trả lời trong vài phút, tải lại trang để xem."
        elif action == "lay-moi":
            msg = google_reviews.pull_now(session, user, client_id)
        elif action == "tra-loi" and form.get("do") == "duyet-dang":
            msg = google_reviews.approve(session, user, int(form.get("id", "0") or 0), form.get("reply", ""))
        elif action == "tra-loi":
            r = review_replies.act(session, user, int(form.get("id", "0") or 0), form.get("do", ""),
                                   form.get("reply", ""))
            msg = {"luu": "Đã lưu câu trả lời.", "da-dang": "Đã đánh dấu đã đăng lên Google.",
                   "soan-lai": "Đã gửi máy soạn lại.", "xoa": "Đã bỏ đánh giá khỏi danh sách chờ."}.get(form.get("do", ""), "Xong.")
        elif action == "xoa-so":
            reviews.delete_snapshot(session, user, int(form.get("id", "0") or 0))
            msg = "Đã xóa dòng."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, error=e.message, http_status=400)
    return _back(client_id, msg)


def _need_link(session, user, client_id):
    client = client_svc.get_client(session, user, client_id)
    if not client.review_link:
        raise BusinessError("NO_LINK", "Khách chưa có link đánh giá.", status=404)
    return client


@router.get("/khach-hang/{client_id}/danh-gia/qr.png")
def review_qr(client_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    client = _need_link(session, user, client_id)
    return Response(reviews.qr_png(client.review_link, 20), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="qr-danh-gia-{client.code}.png"'})


@router.get("/khach-hang/{client_id}/danh-gia/in", response_class=HTMLResponse)
def review_print(request: Request, client_id: int, user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    client = _need_link(session, user, client_id)
    brand = client.brand
    color = (brand.colors[0] if brand and brand.colors else "") or "#c8102e"
    return render(request, "review_print.jinja", user, client=client, shop=reviews.display_name(client),
                  qr=reviews.qr_data_uri(client.review_link, 12), color=color, phone=client.phone)
