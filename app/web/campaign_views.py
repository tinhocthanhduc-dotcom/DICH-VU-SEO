"""Growth OS Đợt 3: màn Chiến dịch (danh sách, chi tiết, kế hoạch, link theo dõi) + link ngắn công khai /r/<mã>."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import campaign_landing as landing_svc
from .. import campaigns as svc
from .. import clients as client_svc
from .. import orders as order_svc
from .. import products as product_svc
from .. import profit as profit_svc
from ..db import get_session
from ..errors import BusinessError
from ..models import CAMPAIGN_GOALS, CAMPAIGN_STATUSES, LINK_CHANNELS, PLAN_STATUSES, User
from . import Page, checked_form, render, web_user

router = APIRouter(include_in_schema=False)
CTX = dict(CAMPAIGN_GOALS=CAMPAIGN_GOALS, CAMPAIGN_STATUSES=CAMPAIGN_STATUSES, PLAN_STATUSES=PLAN_STATUSES,
           LINK_CHANNELS=LINK_CHANNELS, PLAN_CHANNELS=svc.PLAN_CHANNELS)


def _list(request, session, user, client_id, **extra):
    client = client_svc.get_client(session, user, client_id)
    from .. import campaign_templates as tpl
    return render(request, "campaigns.jinja", user, client=client, rows=Page(request, svc.list_campaigns(session, user, client.id), 30),
                  products=product_svc.list_products(session, user, client.id), TEMPLATES=tpl.TEMPLATES,
                  next_monday=tpl.next_monday().isoformat(), LP_STATUSES=landing_svc.STATUSES, cach=extra.pop("cach", request.query_params.get("cach", "")), **CTX, **extra)


def _detail(request, session, user, campaign_id, **extra):
    from .. import campaign_review
    c = svc.get_campaign(session, user, campaign_id)
    campaign_review.refresh(session, c)
    plan = svc.latest_plan(session, c)
    base = str(request.base_url).rstrip("/")
    links, auto = svc.links(session, c), _auto_ctx(session, c)
    return render(request, "campaign.jinja", user, client=c.client, c=c, plan=plan, plans=svc.plans(session, c),
                  schedule=svc.schedule_text(plan), problems=svc.plan_problems(session, c, plan),
                  chosen=svc.products_of(session, c), products=product_svc.list_products(session, user, c.client_id),
                  links=links, full_url=svc.full_url, short_base=f"{base}/r/",
                  site=svc.web_host(session, c.client), report=order_svc.report(session, c),
                  DATA_STATES=order_svc.DATA_STATES,
                  channel_only=order_svc.channel_only(session, c.client_id, c.start_date, c.end_date),
                  lp=landing_svc.landing(c), lp_form=landing_svc.form_text(c), lp_problems=landing_svc.problems(session, c),
                  lp_edit=landing_svc.edit_url(c, _wp_url(session, c.client_id)), LP_STATUSES=landing_svc.STATUSES,
                  REVIEW_CHOICES=campaign_review.CHOICES, REVIEW_STATES=campaign_review.STATES,
                  WAIT_DAYS=order_svc.WAIT_DAYS, auto=auto, steps=steps(c, plan, landing_svc.landing(c), links, auto), **_profit_ctx(session, user, c), **CTX,
                  **extra)


def steps(c, plan, lp: dict, links: list, auto: dict | None) -> list[dict]:
    """Thanh bước trang chiến dịch (rà soát màn hình Đợt 3): Kế hoạch → Landing → Bài và ảnh → Chạy → Kết quả.
    Bước đầu tiên chưa xong là bước "đang ở"."""
    started = c.status in ("DANG_CHAY", "KET_THUC", "DA_DANH_GIA")
    plan_ok = started or bool(plan and plan.status == "DA_DUYET")
    lp_status = lp.get("status") or ""
    post = (auto or {}).get("item")
    out = [
        dict(label="Kế hoạch", url="#ke-hoach", done=plan_ok,
             hint="Đã duyệt" if plan_ok else ("Chờ duyệt" if plan else "Chưa có")),
        dict(label="Landing", url="#landing", done=lp_status == "DA_DANG",
             hint=landing_svc.STATUSES.get(lp_status, lp_status)),
        dict(label="Bài và ảnh", url="#nhap-tu-dong" if auto else "#link-theo-doi", done=bool(links or post),
             hint=f"{len(links)} link theo dõi" if links else ("Có bài Facebook" if post else "Chưa có")),
        dict(label="Chạy", url="#chay", done=started, hint=CAMPAIGN_STATUSES.get(c.status, c.status)),
        dict(label="Kết quả", url="#ket-qua", done=c.status == "DA_DANH_GIA",
             hint="Đã chấm" if c.status == "DA_DANH_GIA" else ("Đang đo" if started else "")),
    ]
    for s in out:
        if not s["done"]:
            s["now"] = True
            break
    return out


def _auto_ctx(session, c):
    from .. import auto_campaigns
    if auto_campaigns.is_auto(c):
        return auto_campaigns.parts(session, c)
    o = auto_campaigns.blank_opp(session, c)
    return {"blank": True, "opp": o} if o is not None else None


def _profit_ctx(session, user, c) -> dict:
    """Lãi đóng góp: chỉ tài khoản Chủ thấy (giá vốn nằm trong số này)."""
    if not user.is_owner:
        return {}
    return dict(profit=profit_svc.snapshots(session, c), costs=profit_svc.costs(session, c),
                profit_on=profit_svc.enabled(c.client), missing_text=profit_svc.missing_text,
                today_iso=profit_svc._today().isoformat())


def _wp_url(session, client_id) -> str:
    from ..models import WebConnection
    conn = session.get(WebConnection, client_id)
    return conn.wp_url if conn else ""


async def _form(request):
    form = await checked_form(request)
    return {k: v for k, v in form.items() if isinstance(v, str)}, form.getlist


@router.get("/khach-hang/{client_id}/chien-dich", response_class=HTMLResponse)
def campaign_list(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                  session: Session = Depends(get_session)):
    return _list(request, session, user, client_id, message=ok)


@router.post("/khach-hang/{client_id}/chien-dich/them")
async def campaign_add(request: Request, client_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form, getlist = await _form(request)
    try:
        c = svc.create(session, user, client_id, form, getlist)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _list(request, session, user, client_id, error=e.message, form=form, http_status=400)
    return RedirectResponse(f"/chien-dich/{c.id}?ok=" + quote(f"Đã tạo chiến dịch {c.code}. Soạn kế hoạch bên dưới."),
                            status_code=303)


@router.post("/khach-hang/{client_id}/chien-dich/tu-mau")
async def campaign_from_template(request: Request, client_id: int, user: User = Depends(web_user),
                                 session: Session = Depends(get_session)):
    from .. import campaign_templates as tpl
    form, getlist = await _form(request)
    try:
        c = tpl.create_from(session, user, client_id, form, getlist)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _list(request, session, user, client_id, error=e.message, cach="mau", http_status=400)
    return RedirectResponse(f"/chien-dich/{c.id}?ok=" + quote(f"Đã tạo {c.code} từ mẫu: kế hoạch nháp và landing nháp có sẵn, "
                                                               "sửa rồi duyệt."), status_code=303)


@router.get("/chien-dich/{campaign_id}", response_class=HTMLResponse)
def campaign_detail(request: Request, campaign_id: int, ok: str = "", user: User = Depends(web_user),
                    session: Session = Depends(get_session)):
    return _detail(request, session, user, campaign_id, message=ok)


@router.post("/chien-dich/{campaign_id}/{action}")
async def campaign_action(request: Request, campaign_id: int, action: str, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    svc.get_campaign(session, user, campaign_id)
    form, getlist = await _form(request)
    try:
        if action == "chay":
            from .. import auto_campaigns
            msg = " ".join(auto_campaigns.run(session, user, campaign_id, force=form.get("du_trung") == "1"))
        elif action == "lam-du-bo":
            from .. import auto_campaigns
            new = auto_campaigns.fill_blank(session, user, campaign_id)
            nid = new.id
            try:
                msg = "Đã làm đủ bộ. " + " ".join(auto_campaigns.run(session, user, nid))
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                msg = "Đã làm đủ bộ nhưng chưa chạy: " + e.message
            return RedirectResponse(f"/chien-dich/{nid}?ok=" + quote(msg), status_code=303)
        elif action in ("hoan-tu-chay", "bo-hoan-tu-chay"):
            from .. import auto_campaigns
            auto_campaigns.set_hold(session, user, campaign_id, action == "hoan-tu-chay")
            msg = ("Đã hoãn: máy không tự Chạy nháp này, anh bấm Chạy tay khi muốn." if action == "hoan-tu-chay"
                   else "Đã bỏ hoãn: app nhắn Zalo lại rồi chờ đủ giờ mới tự Chạy.")
        elif action == "bo-nhap":
            from .. import auto_campaigns
            c0 = svc.get_campaign(session, user, campaign_id)
            cid = (auto_campaigns.drop_blank if auto_campaigns.blank_opp(session, c0) is not None
                   else auto_campaigns.drop)(session, user, campaign_id)
            return RedirectResponse(f"/khach-hang/{cid}/co-hoi-ban?ok=" + quote(
                "Đã bỏ nháp chiến dịch, đề xuất ẩn 4 tuần. Bài và bộ ảnh vẫn giữ để dùng sau."), status_code=303)
        elif action == "sua":
            svc.update_info(session, user, campaign_id, form, getlist)
            msg = "Đã lưu chiến dịch."
        elif action == "ke-hoach":
            p = svc.save_plan(session, user, campaign_id, form)
            msg = f"Đã lưu kế hoạch phiên bản {p.version}. Chủ duyệt thì chiến dịch bắt đầu chạy."
        elif action == "duyet":
            p = svc.approve_plan(session, user, campaign_id)
            msg = f"Đã duyệt kế hoạch phiên bản {p.version}. Chiến dịch đang chạy."
        elif action in ("tam-dung", "tiep-tuc"):
            svc.set_paused(session, user, campaign_id, action == "tam-dung")
            msg = "Đã tạm dừng: phiếu giữ nguyên, máy không nhận việc mới." if action == "tam-dung" else "Đã chạy tiếp."
        elif action == "ket-thuc":
            svc.close(session, user, campaign_id)
            msg = "Đã kết thúc chiến dịch. Link ngắn đã phát ra vẫn chạy."
        elif action == "danh-gia":
            from .. import campaign_review
            c = campaign_review.decide(session, user, campaign_id, form.get("chon", ""), form.get("ghi_chu", ""))
            nxt = (c.review or {}).get("noi_tiep")
            if nxt:
                return RedirectResponse(f"/chien-dich/{nxt}?ok=" + quote(
                    f"Đã chốt đánh giá {c.code}: Tiếp tục. Đây là chiến dịch nối tiếp (nháp): soạn kế hoạch rồi duyệt."),
                    status_code=303)
            msg = f"Đã chốt đánh giá: {campaign_review.CHOICES[c.review['quyet_dinh']]}."
        elif action == "nho-ai":
            from .. import campaign_ai
            campaign_ai.request(session, user, campaign_id, form.get("may", "codex"))
            msg = "Đã giao Giám đốc AI soạn kế hoạch. Máy trên Z2 làm xong sẽ thành bản nháp mới để Chủ duyệt."
        elif action == "link":
            svc.create_link(session, user, campaign_id, form.get("channel", ""), form.get("target_url", ""),
                            form.get("label", ""), form.get("content_code", ""))
            msg = "Đã tạo link. Chép link ngắn để đăng lên kênh đã chọn."
        elif action == "landing":
            landing_svc.save(session, user, campaign_id, form)
            msg = "Đã lưu bản nháp landing. Chủ duyệt rồi đẩy lên web."
        elif action == "landing-ai":
            landing_svc.request_ai(session, user, campaign_id, form.get("may", "codex"))
            msg = "Đã giao máy soạn landing. Máy trên Z2 làm xong sẽ thành bản nháp để Chủ duyệt."
        elif action == "landing-duyet":
            landing_svc.approve(session, user, campaign_id)
            msg = "Đã duyệt landing. Bấm Đẩy lên web để tạo trang nháp trên web."
        elif action == "landing-day":
            landing_svc.push(session, user, campaign_id)
            msg = "Đã đẩy lên web dạng NHÁP. Vào wp-admin xem trước rồi bấm Đăng, sau đó bấm Kiểm tra đã đăng."
        elif action == "landing-dang":
            c = landing_svc.push(session, user, campaign_id, publish=True)
            msg = ("Đã đăng landing công khai trên web và tạo link theo dõi (Facebook, Zalo, Google Maps)."
                   if landing_svc.landing(c).get("status") == "DA_DANG" else
                   "Đã gửi lên web nhưng web chưa báo đăng công khai, bấm Kiểm tra đã đăng.")
        elif action == "landing-kiem":
            _, made = landing_svc.check_live(session, user, campaign_id)
            msg = "Trang đã chạy trên web." + (f" Đã tạo {made} link theo dõi (Facebook, Zalo, Google Maps)." if made else "")
        elif action == "chi-phi":
            row = profit_svc.add_cost(session, user, svc.get_campaign(session, user, campaign_id), form)
            msg = f"Đã ghi khoản chi {row.label}. Bấm Tính lãi ngay để cập nhật số lãi."
        elif action == "chi-phi-xoa":
            profit_svc.remove_cost(session, user, svc.get_campaign(session, user, campaign_id),
                                   int("".join(ch for ch in form.get("cost_id", "") if ch.isdigit()) or 0))
            msg = "Đã xóa khoản chi."
        elif action == "tinh-lai":
            try:
                snaps = profit_svc.refresh(session, user, svc.get_campaign(session, user, campaign_id))
            except BusinessError as e:
                if e.status == 403:
                    raise
                raise BusinessError(e.code, e.message, status=400) from None
            msg = f"Đã tính lãi: {snaps[-1].orders} đơn trong cửa sổ 30 ngày."
        else:
            raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _detail(request, session, user, campaign_id, error=e.message, form=form, http_status=400)
    return RedirectResponse(f"/chien-dich/{campaign_id}?ok=" + quote(msg), status_code=303)


@router.get("/r/{slug}")
def short_link(slug: str, session: Session = Depends(get_session)):
    return RedirectResponse(svc.follow(session, slug), status_code=302)
