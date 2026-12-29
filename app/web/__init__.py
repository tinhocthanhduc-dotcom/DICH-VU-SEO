"""Giao diện web: đăng nhập, khách hàng, hồ sơ thương hiệu, tài khoản."""
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import one_sync, opportunities, overview, tab_views
from .. import users as user_svc
from ..config import get_settings
from ..db import get_session
from ..errors import BusinessError
from ..models import (OPPORTUNITY_KINDS, PUBLICATION_STATUSES, CHANNELS, CLIENT_STATUSES, CONTENT_STATUSES, MEDIA_STATUSES, PACKAGES, ROLES, WRITERS,
                      User)
from ..security import csrf_ok, csrf_token, issue_token, renewed_token, user_from_token, verify_password

HERE = Path(__file__).parent
COOKIE = "seo_session"
router = APIRouter(include_in_schema=False)
static = StaticFiles(directory=HERE / "static")
templates = Jinja2Templates(directory=HERE / "templates")
# Đổi theo nội dung app.css: cập nhật app là trình duyệt tải CSS mới, không dùng bản cũ trong bộ nhớ đệm.
from ..kenh import LEVELS as _LEVELS  # noqa: E402
templates.env.globals["LEVELS"] = _LEVELS
templates.env.globals["one_linked"] = lambda c: one_sync.linked(c)
templates.env.globals["is_staging"] = lambda: get_settings().is_staging
templates.env.globals["css_version"] = hashlib.sha1((HERE / "static" / "app.css").read_bytes()).hexdigest()[:10]


def money(value: int | None) -> str:
    return "" if value is None else f"{int(value):,}".replace(",", ".")


templates.env.filters["money"] = money
from .nav import SECTION_TAB as _SECTION_TAB, MENU as _NAV_MENU, ICONS as _NAV_ICONS  # noqa: E402
from .nav import client_nav as _client_nav, client_parts as _client_parts, client_tabs as _client_tabs, section as _nav_section  # noqa: E402
templates.env.globals.update(NAV_MENU=_NAV_MENU, NAV_ICONS=_NAV_ICONS, nav_section=_nav_section, client_tabs=_client_tabs,
                             client_nav=_client_nav, client_parts=_client_parts)
_VN = ZoneInfo("Asia/Ho_Chi_Minh")
templates.env.filters["vn_time"] = lambda dt: dt.astimezone(_VN).strftime("%d/%m %H:%M") if dt else ""
templates.env.globals.update(WRITERS=WRITERS, STATUSES=CLIENT_STATUSES, PACKAGES=PACKAGES, ROLES=ROLES,
                             PUBLICATION_STATUSES=PUBLICATION_STATUSES)


class LoginRequired(Exception):
    pass


async def login_required_handler(request: Request, exc: LoginRequired):
    nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/dang-nhap?next={quote(nxt)}", status_code=303)


def web_user(request: Request, session: Session = Depends(get_session)) -> User:
    request.state.web = True
    token = request.cookies.get(COOKIE)
    user = user_from_token(token, session)
    if user is None:
        raise LoginRequired()
    # Còn dùng app thì phiên tự gia hạn (main.py gắn cookie mới vào trả lời).
    request.state.renew_session = renewed_token(token)
    return user


def set_session_cookie(response, token: str) -> None:
    s = get_settings()
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=s.web_idle_days * 86400)


async def checked_form(request: Request):
    """Đọc form và kiểm tra mã chống giả mạo trước khi làm bất cứ việc gì."""
    form = await request.form()
    if not csrf_ok(request.cookies.get(COOKIE), form.get("csrf")):
        raise BusinessError("CSRF", "Phiên làm việc đã đổi, anh/chị tải lại trang rồi thử lại.", status=403)
    return form


async def form_data(request: Request) -> dict[str, str]:
    form = await checked_form(request)
    return {k: v for k, v in form.items() if isinstance(v, str)}


PER_PAGE = 50
# Tham số chỉ dùng một lần (thông báo sau khi làm việc), không mang sang khi chuyển trang.
_ONE_SHOT = {"ok", "loi", "them", "link"}


class Page:
    """Một trang của danh sách dài. Giữ nguyên mọi bộ lọc trên địa chỉ (tab, tìm kiếm...) khi chuyển trang."""

    def __init__(self, request: Request, rows, per_page: int = PER_PAGE, param: str = "trang"):
        """param: tên tham số số trang trên địa chỉ; trang có hai danh sách dài thì mỗi danh sách một tên riêng."""
        rows = list(rows)
        self.param = param
        self.total = len(rows)
        self.per_page = per_page
        self.pages = max(1, -(-self.total // per_page))
        raw = request.query_params.get(param, "")
        self.page = min(max(int(raw) if raw.isdigit() else 1, 1), self.pages)
        self.start = (self.page - 1) * per_page
        self.items = rows[self.start:self.start + per_page]
        self._keep = [(k, v) for k, v in request.query_params.multi_items() if k not in _ONE_SHOT and k != param and v != ""]

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def __bool__(self):
        return self.total > 0

    def link(self, n: int) -> str:
        params = self._keep + ([(self.param, str(n))] if n > 1 else [])
        return "?" + urlencode(params) if params else "?"

    def numbers(self) -> list[int | None]:
        """Số trang để hiện: đầu, cuối, quanh trang hiện tại; None là dấu …"""
        keep = {1, self.pages} | set(range(self.page - 2, self.page + 3))
        out, last = [], 0
        for n in sorted(k for k in keep if 1 <= k <= self.pages):
            if n - last > 1:
                out.append(None)
            out.append(n)
            last = n
        return out


def render(request: Request, name: str, user: User | None = None, http_status: int = 200, **ctx) -> HTMLResponse:
    token = request.cookies.get(COOKIE)
    ctx.update(request=request, user=user, app_name=get_settings().app_name, csrf=csrf_token(token) if token else "")
    return templates.TemplateResponse(request, name, ctx, status_code=http_status)


async def web_error_page(request: Request, exc: BusinessError) -> HTMLResponse:
    session_gen = get_session()
    session = next(session_gen)
    try:
        user = user_from_token(request.cookies.get(COOKIE), session)
        return render(request, "error.jinja", user, http_status=exc.status, message=exc.message,
                      link=getattr(exc, "link", None))
    finally:
        session.close()


def _safe_next(nxt: str | None) -> str:
    return nxt if nxt and nxt.startswith("/") and not nxt.startswith("//") else "/"


# ---------- Đăng nhập ----------

@router.get("/dang-nhap", response_class=HTMLResponse)
def login_page(request: Request, next: str = ""):
    return render(request, "login.jinja", next=next)


@router.post("/dang-nhap")
async def login(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    username = str(form.get("username", "")).strip().lower()
    user = session.scalar(select(User).where(User.username == username))
    if not user or not user.active or not verify_password(str(form.get("password", "")), user.password_hash):
        return render(request, "login.jinja", http_status=400, next=form.get("next", ""),
                      error="Sai tên đăng nhập hoặc mật khẩu.", username=username)
    resp = RedirectResponse(_safe_next(str(form.get("next", ""))), status_code=303)
    set_session_cookie(resp, issue_token(user))
    return resp


@router.post("/dang-xuat")
async def logout(request: Request, user: User = Depends(web_user)):
    await form_data(request)
    resp = RedirectResponse("/dang-nhap", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@router.get("/")
def home(user: User = Depends(web_user)):
    """Trang chủ là Điều hành (đã gộp trang "Việc hôm nay" cũ, 17/11/2026)."""
    return RedirectResponse("/dieu-hanh", status_code=303)


# ---------- Khách hàng ----------

@router.get("/khach-hang", response_class=HTMLResponse)
def client_list(request: Request, q: str = "", status: str = "", nhom: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    rows = client_svc.list_clients(session, user, q, status)
    nhom = nhom if nhom in _SECTION_TAB else ""
    return render(request, "clients.jinja", user, rows=Page(request, rows), q=q, status=status, nhom=nhom,
                  NHOM_TAB=_SECTION_TAB)


@router.get("/khach-hang/moi", response_class=HTMLResponse)
def client_new(request: Request, user: User = Depends(web_user)):
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới thêm được khách hàng.", status=403)
    return render(request, "client_form.jinja", user, client=None, form={})


def _client_input(form: dict[str, str]) -> client_svc.ClientInput:
    fields = client_svc.ClientInput.__dataclass_fields__
    values = {k: form[k] for k in fields if k in form}
    values.setdefault("name", "")
    return client_svc.ClientInput(**values)


@router.post("/khach-hang/moi")
async def client_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        client = client_svc.create_client(session, user, _client_input(form))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return render(request, "client_form.jinja", user, http_status=400, client=None, form=form, error=e.message, error_field=e.field)
    return RedirectResponse(f"/khach-hang/{client.id}", status_code=303)


@router.get("/khach-hang/{client_id}", response_class=HTMLResponse)
def client_detail(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
                  session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "client_detail.jinja", user, client=client, brand=client.brand,
                  ov=overview.build(session, user, client), message=ok or None, error=loi or None,
                  opps=opportunities.listing(session, client.id), advice=opportunities.advice,
                  OPPORTUNITY_KINDS=OPPORTUNITY_KINDS,
                  members=client_svc.members(session, client.id),
                  editors=user_svc.editors(session) if user.is_owner else [],
                  brief=client_svc.brand_brief(client))


@router.get("/khach-hang/{client_id}/sua", response_class=HTMLResponse)
def client_edit(request: Request, client_id: int, user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới sửa được thông tin khách.", status=403)
    form = {k: getattr(client, k) for k in client_svc.ClientInput.__dataclass_fields__}
    form["monthly_fee"] = money(client.monthly_fee)
    for k in ("contract_start", "contract_end"):
        form[k] = form[k].isoformat() if form[k] else ""
    return render(request, "client_form.jinja", user, client=client, form=form)


@router.post("/khach-hang/{client_id}/sua")
async def client_update(request: Request, client_id: int, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        client_svc.update_client(session, user, client_id, _client_input(form))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        client = client_svc.get_client(session, user, client_id)
        return render(request, "client_form.jinja", user, http_status=400, client=client, form=form, error=e.message, error_field=e.field)
    return RedirectResponse(f"/khach-hang/{client_id}", status_code=303)


@router.get("/khach-hang/{client_id}/the", response_class=HTMLResponse)
def client_tabs_setup(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    """Thẻ hiển thị (Marketing 2.0 Đợt 1): lượt mở 30 ngày của từng thẻ và ô ẩn/hiện. Ai được vào khách đều xem được, chỉ Chủ lưu."""
    client = client_svc.get_client(session, user, client_id)
    return render(request, "client_tabs_setup.jinja", user, client=client, groups=tab_views.table(session, client),
                  days=tab_views.DAYS, since=tab_views.first_day(session), saved=request.query_params.get("ok") == "1")


@router.post("/khach-hang/{client_id}/the")
async def client_tabs_save(request: Request, client_id: int, user: User = Depends(web_user),
                           session: Session = Depends(get_session)):
    form = await checked_form(request)
    client = client_svc.get_client(session, user, client_id)
    shown = set(form.getlist("hien"))
    tab_views.set_hidden(session, user, client, [k for k in tab_views.TAB_LABELS if k not in shown])
    return RedirectResponse(f"/khach-hang/{client_id}/the?ok=1", status_code=303)


@router.get("/khach-hang/{client_id}/thuong-hieu", response_class=HTMLResponse)
def brand_edit(request: Request, client_id: int, user: User = Depends(web_user),
               session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    b = client.brand
    form = {} if b is None else {
        "description": b.description, "services": b.services, "areas": "\n".join(b.areas or []),
        "customers": b.customers, "voice": b.voice, "selling_points": b.selling_points, "forbidden": b.forbidden,
        "colors": "\n".join(b.colors or []), "font": b.font, "logo_url": b.logo_url,
        "short_name": b.short_name, "tagline": b.tagline}
    return render(request, "brand_form.jinja", user, client=client, form=form)


@router.post("/khach-hang/{client_id}/thuong-hieu")
async def brand_save(request: Request, client_id: int, user: User = Depends(web_user),
                     session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        client_svc.save_brand(session, user, client_id, form)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        client = client_svc.get_client(session, user, client_id)
        return render(request, "brand_form.jinja", user, http_status=400, client=client, form=form, error=e.message, error_field=e.field)
    return RedirectResponse(f"/khach-hang/{client_id}", status_code=303)


@router.post("/khach-hang/{client_id}/giao-viec")
async def client_assign(request: Request, client_id: int, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        member_id = int(form.get("user_id", ""))
    except ValueError:
        raise BusinessError("BAD_USER", "Chọn biên tập viên.")
    client_svc.assign_member(session, user, client_id, member_id, form.get("assigned") == "1")
    return RedirectResponse(f"/khach-hang/{client_id}", status_code=303)


# ---------- Hướng dẫn theo vai ----------

@router.get("/huong-dan", response_class=HTMLResponse)
def guide(request: Request, vai: str = "", user: User = Depends(web_user)):
    """Một trang việc mỗi ngày / mỗi tuần cho từng vai. Chủ xem được hướng dẫn của mọi vai để dặn nhân viên."""
    role = vai if (user.is_owner and vai in ROLES) else user.role
    return render(request, "guide.jinja", user, role=role, ROLES=ROLES)


# ---------- Tài khoản ----------

def _zalo_last4(session: Session, user: User) -> str:
    from .. import zalo
    return zalo.last4(session) if user.is_owner else ""


@router.get("/tai-khoan", response_class=HTMLResponse)
def accounts(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return render(request, "accounts.jinja", user, zalo_last4=_zalo_last4(session, user), users=user_svc.all_users(session) if user.is_owner else [],
                  form={})


@router.post("/tai-khoan/moi")
async def account_create(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        user_svc.create_user(session, user, form.get("username", ""), form.get("full_name", ""),
                             form.get("password", ""), form.get("role", "editor"))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return render(request, "accounts.jinja", user, zalo_last4=_zalo_last4(session, user), http_status=400, users=user_svc.all_users(session),
                      form=form, error=e.message, error_field=e.field)
    return RedirectResponse("/tai-khoan", status_code=303)


@router.post("/tai-khoan/{user_id}/trang-thai")
async def account_active(request: Request, user_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    form = await form_data(request)
    user_svc.set_active(session, user, user_id, form.get("active") == "1")
    return RedirectResponse("/tai-khoan", status_code=303)


@router.post("/tai-khoan/{user_id}/vai-tro")
async def account_role(request: Request, user_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await form_data(request)
    user_svc.set_role(session, user, user_id, form.get("role", ""))
    return RedirectResponse("/tai-khoan", status_code=303)


@router.post("/tai-khoan/{user_id}/zalo")
async def account_zalo(request: Request, user_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    from .. import zalo
    form = await form_data(request)
    zalo.set_chat_id(session, user, user_id, form.get("chat_id", ""))
    return RedirectResponse("/tai-khoan", status_code=303)


@router.post("/tai-khoan/zalo-bot")
async def account_zalo_bot(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    from .. import zalo
    form = await form_data(request)
    if form.get("do") == "thu":
        if not user.is_owner:
            raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới thử được.", status=403)
        why = zalo.try_send(session, user.zalo_chat_id, "Marketing: tin thử. App đã nhắn Zalo được cho tài khoản này.")
        return RedirectResponse("/tai-khoan?zalo=" + ("ok" if not why else "loi&ly_do=" + quote(why)), status_code=303)
    zalo.save_token(session, user, form.get("token", ""))
    return RedirectResponse("/tai-khoan?zalo=luu", status_code=303)


@router.post("/tai-khoan/doi-mat-khau")
async def account_password(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        user_svc.change_password(session, user, form.get("old", ""), form.get("new", ""))
    except BusinessError as e:
        session.rollback()
        return render(request, "accounts.jinja", user, zalo_last4=_zalo_last4(session, user), http_status=400,
                      users=user_svc.all_users(session) if user.is_owner else [], form={}, pw_error=e.message)
    # Đổi mật khẩu làm mọi phiên cũ hết hạn, cấp lại phiên mới cho chính máy này.
    resp = RedirectResponse("/tai-khoan?da_doi=1", status_code=303)
    set_session_cookie(resp, issue_token(user))
    return resp
