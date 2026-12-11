"""Thẻ Email của khách (kênh Email Brevo, 11/12/2026): thư, danh bạ đồng ý nhận tin, kết nối Brevo, webhook Brevo."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import email_brevo as eb
from ..db import get_session
from ..errors import BusinessError
from ..models import EMAIL_CAMPAIGN_STATUSES, EMAIL_CONSENT_WAYS, EMAIL_CONSENTS, User
from . import Page, form_data, render, web_user

router = APIRouter(include_in_schema=False)
CTX = dict(EMAIL_CONSENTS=EMAIL_CONSENTS, EMAIL_CONSENT_WAYS=EMAIL_CONSENT_WAYS,
           EMAIL_CAMPAIGN_STATUSES=EMAIL_CAMPAIGN_STATUSES)


def _base(client_id: int) -> str:
    return f"/khach-hang/{client_id}/email"


def _home(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    conn = eb.connection(session, client.id)
    rows = eb.list_campaigns(session, user, client.id)
    return render(request, "email_home.jinja", user, http_status=http_status, client=client, conn=conn,
                  rows=Page(request, rows), counts=eb.counts(session, client.id), ready=eb.ready(conn),
                  waiting=len(eb.recipients(session, client.id)), rates=eb.rates, **CTX, **extra)


@router.get("/khach-hang/{client_id}/email", response_class=HTMLResponse)
def email_home(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    return _home(request, session, user, client_id, message=ok or None, error=loi or None)


def _contacts(request, session, user, client_id, tt="", q="", http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    rows = eb.list_contacts(session, user, client.id, tt, q)
    return render(request, "email_contacts.jinja", user, http_status=http_status, client=client,
                  conn=eb.connection(session, client.id), rows=Page(request, rows), counts=eb.counts(session, client.id),
                  tt=tt, q=q, erp_on=eb.erp_enabled(), **CTX, **extra)


@router.get("/khach-hang/{client_id}/email/danh-ba", response_class=HTMLResponse)
def email_contacts(request: Request, client_id: int, tt: str = "", q: str = "", ok: str = "", loi: str = "",
                   user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _contacts(request, session, user, client_id, tt if tt in (*EMAIL_CONSENTS, "NGUNG") else "", q,
                     message=ok or None, error=loi or None)


def _connection(request, session, user, client_id, http_status=200, **extra):
    client = client_svc.get_client(session, user, client_id)
    conn = eb.connection(session, client.id)
    return render(request, "email_connection.jinja", user, http_status=http_status, client=client, conn=conn,
                  hook=eb.webhook_url(conn) if conn else "", erp_on=eb.erp_enabled(), **extra)


@router.get("/khach-hang/{client_id}/email/ket-noi", response_class=HTMLResponse)
def email_connection(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
                     session: Session = Depends(get_session)):
    return _connection(request, session, user, client_id, message=ok or None, error=loi or None)


def _letter(request, session, user, client_id, campaign_id=None, http_status=200, form=None, **extra):
    client = client_svc.get_client(session, user, client_id)
    conn = eb.connection(session, client.id)
    c = eb.campaign(session, client.id, campaign_id) if campaign_id else None
    preview = eb.render_html(client, conn, c).replace("{{ unsubscribe }}", "#") if c else ""
    return render(request, "email_letter.jinja", user, http_status=http_status, client=client, conn=conn, c=c,
                  preview=preview, form=form, ready=eb.ready(conn), waiting=len(eb.recipients(session, client.id)),
                  left=(conn.daily_limit - eb.sent_today(session, client.id)) if conn else 0, rates=eb.rates,
                  QC=eb.QC, **CTX, **extra)


@router.get("/khach-hang/{client_id}/email/thu/moi", response_class=HTMLResponse)
def letter_new(request: Request, client_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _letter(request, session, user, client_id)


@router.get("/khach-hang/{client_id}/email/thu/{campaign_id}", response_class=HTMLResponse)
def letter_page(request: Request, client_id: int, campaign_id: int, ok: str = "", loi: str = "",
                user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _letter(request, session, user, client_id, campaign_id, message=ok or None, error=loi or None)


def _act(page, back):
    """Bọc một thao tác form: lỗi 400 thì hiện lại trang kèm lỗi, xong thì quay về trang `back` kèm thông báo."""
    def deco(fn):
        async def handler(request: Request, client_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
            form = await form_data(request)
            ids = {k: int(v) for k, v in request.path_params.items() if k != "client_id" and str(v).isdigit()}
            try:
                res = fn(session, user, client_id, form, **ids)
            except BusinessError as e:
                if e.status != 400:
                    raise
                session.rollback()
                return page(request, session, user, client_id, http_status=400, error=e.message,
                            **({"campaign_id": ids["campaign_id"]} if "campaign_id" in ids and page is _letter else {}),
                            **({"form": form} if page is _letter and "campaign_id" not in ids else {}))
            url, msg = res if isinstance(res, tuple) else (back(client_id, ids), res)
            sep = "&" if "?" in url else "?"
            return RedirectResponse(f"{url}{sep}ok=" + quote(msg or "Đã lưu."), status_code=303)
        return handler
    return deco


def _to_contacts(cid, ids):
    return f"{_base(cid)}/danh-ba"


def _to_letter(cid, ids):
    return f"{_base(cid)}/thu/{ids['campaign_id']}"


def _post(path, page, back):
    def reg(fn):
        router.post(path)(_act(page, back)(fn))
        return fn
    return reg


@_post("/khach-hang/{client_id}/email/ket-noi", _connection, lambda c, i: f"{_base(c)}/ket-noi")
def _save_conn(s, u, c, f):
    conn = eb.save_connection(s, u, c, f)
    return "Đã lưu và kiểm tra: " + ("sẵn sàng gửi." if eb.ready(conn) else "xem dòng còn thiếu bên dưới.")


@_post("/khach-hang/{client_id}/email/ket-noi/kiem-tra", _connection, lambda c, i: f"{_base(c)}/ket-noi")
def _check_conn(s, u, c, f):
    conn = eb.check_now(s, u, c)
    return "Đã kiểm tra: " + ("sẵn sàng gửi." if eb.ready(conn) else "còn thiếu, xem bên dưới.")


@_post("/khach-hang/{client_id}/email/danh-ba/lay-tu-app", _contacts, _to_contacts)
def _pull_erp(s, u, c, f):
    if not u.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được bước này.", status=403)
    if not eb.erp_enabled():
        raise BusinessError("NO_ERP", "Chưa dán khóa ERP_EMAIL_API_KEY vào deploy/.env trên Z2.", status=400)
    try:
        r = eb.sync_erp(s)
    except BusinessError as e:
        raise BusinessError(e.code, e.message, status=400)
    return f"Đã lấy từ app quản lý: {r.get('moi', 0)} email mới, {r.get('sua', 0)} cập nhật."


@_post("/khach-hang/{client_id}/email/danh-ba/them", _contacts, _to_contacts)
def _add_contact(s, u, c, f):
    ct = eb.add_contact(s, u, c, f)
    return f"Đã thêm {ct.email} ({EMAIL_CONSENTS[ct.consent]})."


@_post("/khach-hang/{client_id}/email/danh-ba/{contact_id}/dong-y", _contacts, _to_contacts)
def _agree(s, u, c, f, contact_id):
    ct = eb.set_consent(s, u, c, contact_id, "DONG_Y", f.get("way", ""), f.get("note", ""))
    return f"{ct.email}: đã ghi Đồng ý nhận tin."


@_post("/khach-hang/{client_id}/email/danh-ba/{contact_id}/tu-choi", _contacts, _to_contacts)
def _refuse(s, u, c, f, contact_id):
    ct = eb.set_consent(s, u, c, contact_id, "TU_CHOI", note=f.get("note", ""))
    return f"{ct.email}: đã ghi Không muốn nhận."


@_post("/khach-hang/{client_id}/email/thu", _letter, lambda c, i: _base(c))
def _create(s, u, c, f):
    camp = eb.save_campaign(s, u, c, None, f)
    return f"{_base(c)}/thu/{camp.id}", "Đã lưu nháp. Xem bản xem trước rồi bấm Gửi duyệt."


@_post("/khach-hang/{client_id}/email/thu/{campaign_id}", _letter, _to_letter)
def _save(s, u, c, f, campaign_id):
    eb.save_campaign(s, u, c, campaign_id, f)
    return "Đã lưu."


@_post("/khach-hang/{client_id}/email/thu/{campaign_id}/gui-duyet", _letter, _to_letter)
def _submit(s, u, c, f, campaign_id):
    eb.submit(s, u, c, campaign_id)
    return "Đã gửi Chủ duyệt (Zalo báo anh)."


@_post("/khach-hang/{client_id}/email/thu/{campaign_id}/duyet-gui", _letter, _to_letter)
def _send(s, u, c, f, campaign_id):
    camp = eb.approve_and_send(s, u, c, campaign_id)
    if camp.status == "DA_LEN_LICH":
        return f"Đã duyệt. Ngoài giờ gửi nên hẹn {camp.scheduled_at.astimezone(eb.VN):%H:%M %d/%m} cho {camp.recipients} người."
    return f"Đã duyệt và gửi cho {camp.recipients} người. Số mở/bấm cập nhật mỗi giờ."


@_post("/khach-hang/{client_id}/email/thu/{campaign_id}/tra-ve", _letter, _to_letter)
def _back(s, u, c, f, campaign_id):
    eb.back_to_draft(s, u, c, campaign_id, f.get("note", ""))
    return "Đã trả về nháp."


@_post("/khach-hang/{client_id}/email/thu/{campaign_id}/huy", _letter, _to_letter)
def _cancel(s, u, c, f, campaign_id):
    eb.cancel(s, u, c, campaign_id)
    return "Đã hủy thư."


@router.post("/email/brevo/{secret}")
async def brevo_webhook(request: Request, secret: str, session: Session = Depends(get_session)):
    """Brevo báo khách bấm từ chối / báo spam / email lỗi. Không cần đăng nhập; mã bí mật nằm trong đường dẫn."""
    try:
        payload = await request.json()
    except ValueError:
        payload = {}
    n = eb.handle_webhook(session, secret, payload)
    return JSONResponse({"ok": True, "n": n})
