"""Báo cáo tháng: cài kết nối Google, lấy số liệu, nhận xét, gửi link cho khách xem (không cần đăng nhập)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import profit
from .. import clients as client_svc
from .. import google_api
from .. import kenh, post_results, reports
from ..db import get_session
from ..errors import BusinessError
from ..models import CHANNELS, User
from . import checked_form, form_data, render, templates, web_user

router = APIRouter(include_in_schema=False)
templates.env.filters["n"] = reports.n
templates.env.globals["five"] = reports.five
templates.env.filters["dmy"] = lambda iso: "/".join(reversed(iso.split("-"))) if iso else ""


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới vào được trang này.", status=403)


# ---------- Cài đặt Google (dùng chung mọi khách) ----------

@router.get("/cai-dat/google", response_class=HTMLResponse)
def google_page(request: Request, ok: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    _owner(user)
    return render(request, "google_setup.jinja", user, email=google_api.service_email(session), message=ok)


@router.post("/cai-dat/google")
async def google_save(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await checked_form(request)
    upload = form.get("key_file")
    text = str(form.get("key_text", "") or "").strip()
    if upload is not None and not isinstance(upload, str) and upload.filename:
        text = (await upload.read(64_000)).decode("utf-8", "replace")
    try:
        email = google_api.save_key(session, user, text)
    except BusinessError as e:
        if e.status != 400:
            raise
        return render(request, "google_setup.jinja", user, http_status=400,
                      email=google_api.service_email(session), error=e.message)
    return _back("/cai-dat/google?ok=" + quote(f"Đã lưu khóa. Email cần cấp quyền: {email}"))


@router.post("/cai-dat/google/thu")
async def google_test(request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    await checked_form(request)
    _owner(user)
    email = google_api.service_email(session)
    try:
        sites = google_api.Google.from_db(session).gsc_sites()
    except BusinessError as e:
        return render(request, "google_setup.jinja", user, http_status=400, email=email, error=e.message)
    return render(request, "google_setup.jinja", user, email=email, sites=sites, tested=True)


# ---------- Báo cáo của một khách ----------

def _page(request, session, user, client_id, thang="", **extra):
    client = client_svc.get_client(session, user, client_id)
    month = reports.parse_month(thang)
    report = reports.get_report(session, user, client_id, month)
    base = str(request.base_url).rstrip("/")
    share_url = f"{base}/xem-bao-cao/{report.share_token}" if report and report.share_token else ""
    rows = kenh.levels(session, client)
    return render(request, "reports.jinja", user, client=client, month=month, report=report, share_url=share_url,
                  history=reports.list_reports(session, user, client_id), has_key=bool(google_api.service_email(session)),
                  CHANNELS=CHANNELS, profit_rank=_profit_rank(session, user, client.id),
                  missing_text=profit.missing_text, level_rows=rows, levels={lv.key: lv.muc for lv in rows},
                  LEVELS=kenh.LEVELS, **extra)


def _profit_rank(session, user, client_id) -> list[dict]:
    """Bảng chiến dịch xếp theo lãi (cửa sổ 30 ngày): chỉ tài khoản Chủ. Không có trong link khách xem."""
    return profit.ranking(session, client_id) if user.is_owner else []


@router.get("/khach-hang/{client_id}/bao-cao", response_class=HTMLResponse)
def report_page(request: Request, client_id: int, thang: str = "", ok: str = "", user: User = Depends(web_user),
                session: Session = Depends(get_session)):
    return _page(request, session, user, client_id, thang, message=ok)


# ---------- Bài nào ra khách (Marketing 2.0 Đợt 3) ----------

def _results_page(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "post_results.jinja", user, client=client, r=post_results.build(session, client),
                  VERDICTS=post_results.VERDICTS, ADVICE=post_results.ADVICE, READ_MIN=post_results.READ_MIN,
                  SEEN_MIN=post_results.SEEN_MIN, DAYS=post_results.DAYS, **extra)


@router.get("/khach-hang/{client_id}/bai-ra-khach", response_class=HTMLResponse)
def results_page(request: Request, client_id: int, ok: str = "", loc: str = "", user: User = Depends(web_user),
                 session: Session = Depends(get_session)):
    return _results_page(request, session, user, client_id, message=ok,
                         loc=loc if loc in post_results.VERDICTS else "")


@router.post("/khach-hang/{client_id}/bai-ra-khach/lay")
async def results_fetch(request: Request, client_id: int, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    await form_data(request)
    try:
        v = post_results.fetch(session, user, client_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _results_page(request, session, user, client_id, error=e.message, loc="")
    return _back(f"/khach-hang/{client_id}/bai-ra-khach?ok=" + quote(f"Đã lấy số liệu {len(v['pages'])} trang từ GA4."))


@router.post("/khach-hang/{client_id}/bao-cao/nguon")
async def report_sources(request: Request, client_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        reports.save_sources(session, user, client_id, form.get("gsc_site", ""), form.get("ga4_property", ""))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, form.get("thang", ""), error=e.message)
    return _back(f"/khach-hang/{client_id}/bao-cao?thang={form.get('thang', '')}&ok=" + quote("Đã lưu nguồn số liệu."))


@router.post("/khach-hang/{client_id}/bao-cao/lay")
async def report_fetch(request: Request, client_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await form_data(request)
    thang = form.get("thang", "")
    try:
        month = reports.parse_month(thang)
        reports.fetch(session, user, client_id, month)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _page(request, session, user, client_id, thang, error=e.message)
    return _back(f"/khach-hang/{client_id}/bao-cao?thang={month:%Y-%m}&ok=" + quote("Đã lấy số liệu mới nhất."))


@router.post("/bao-cao/{report_id}/{action}")
async def report_action(request: Request, report_id: int, action: str, user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    form = await form_data(request)
    if action == "nhan-xet":
        r, msg = reports.save_note(session, user, report_id, form.get("note", "")), "Đã lưu nhận xét."
    elif action == "gui":
        r, msg = reports.share(session, user, report_id), "Đã tạo link cho khách, chép link bên dưới gửi qua Zalo."
    elif action == "thu-hoi":
        r, msg = reports.unshare(session, user, report_id), "Đã thu hồi link, khách không xem được nữa."
    else:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    return _back(f"/khach-hang/{r.client_id}/bao-cao?thang={r.month:%Y-%m}&ok=" + quote(msg))


# ---------- Khách xem báo cáo ----------

@router.get("/xem-bao-cao/{token}", response_class=HTMLResponse)
def report_public(request: Request, token: str, session: Session = Depends(get_session)):
    request.state.web = True
    report = reports.by_token(session, token)
    return render(request, "report_public.jinja", None, report=report, client=report.client, CHANNELS=CHANNELS)


# ---------- Lịch đa kênh (lộ trình kênh 2027 T7–T9, làm sớm 11/12/2026) ----------

@router.get("/khach-hang/{client_id}/lich-da-kenh", response_class=HTMLResponse)
def multi_calendar(request: Request, client_id: int, thang: str = "", kenh_loc: str = "", user: User = Depends(web_user),
                   session: Session = Depends(get_session)):
    from datetime import timedelta
    from ..web_publish import today_vn
    client = client_svc.get_client(session, user, client_id)
    today = today_vn()
    if thang:
        first = reports.parse_month(thang, today)
    else:
        first = today.replace(day=1)
    days, counts = kenh.calendar(session, client, first)
    kenh_loc = kenh_loc if kenh_loc in kenh.CAL_KINDS else ""
    if kenh_loc:
        days = [kenh.CalDay(d.day, [i for i in d.items if i.kind == kenh_loc]) for d in days]
        days = [d for d in days if d.items]
    return render(request, "calendar_all.jinja", user, client=client, first=first, days=days, counts=counts,
                  today=today, kenh_loc=kenh_loc, CAL_KINDS=kenh.CAL_KINDS,
                  prev_m=(first - timedelta(days=1)).strftime("%Y-%m"),
                  next_m=(first + timedelta(days=32)).replace(day=1).strftime("%Y-%m"))
