"""Chi phí AI (Growth OS Đợt 4, D4-2): chính sách AI từng khách, ngân sách tháng, phí gói phân bổ. Chỉ tài khoản Chủ."""
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ai_gate
from ..audit import log as audit_log
from ..db import get_session
from ..errors import BusinessError
from ..models import AI_POLICIES, Budget, Client, User
from . import form_data, render, web_user

router = APIRouter(include_in_schema=False)
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
WRITERS = ("codex", "claude")


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới vào được trang này.", status=403)


def _month(value: str) -> str:
    value = (value or "").strip()
    return value if _MONTH.match(value) else ai_gate.period_of()


def _int(value: str, label: str, allow_blank: bool = True) -> int | None:
    value = (value or "").replace(".", "").replace(",", "").strip()
    if not value:
        if allow_blank:
            return None
        raise BusinessError("INVALID", f"Nhập {label}.")
    if not value.isdigit():
        raise BusinessError("INVALID", f"{label} phải là số không âm.")
    return int(value)


def rows(session: Session, month: str) -> list[dict]:
    budgets = {(b.client_id, b.period): b for b in session.scalars(
        select(Budget).where(Budget.period.in_((month, ai_gate.DEFAULT_PERIOD))))}
    out = []
    for c in session.scalars(select(Client).order_by(Client.code)):
        out.append({"client": c, "policy": ai_gate.policy(c), "chosen": (c.ai_policy or {}).get("mode", ""),
                    "blocked": ai_gate.cli_block_reason(c), "month": budgets.get((c.id, month)),
                    "default": budgets.get((c.id, ai_gate.DEFAULT_PERIOD))})
    return out


@router.get("/chi-phi-ai", response_class=HTMLResponse)
def page(request: Request, thang: str = "", ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    _owner(user)
    month = _month(thang)
    return render(request, "ai_cost.jinja", user, month=month, rows=rows(session, month),
                  alloc=ai_gate.allocation(session, month), AI_POLICIES=AI_POLICIES, WRITERS=WRITERS,
                  DEFAULT_PERIOD=ai_gate.DEFAULT_PERIOD, gemini=_gemini(session), message=ok, error=loi)


def _gemini(session: Session) -> dict:
    """Gemini vẽ ảnh bằng khóa công ty: bật chưa, tháng này đã tiêu bao nhiêu / trần."""
    from .. import gemini_images
    from ..config import get_settings
    s = get_settings()
    return {"on": gemini_images.enabled(), "spent": gemini_images.month_spent(session), "cap": s.gemini_month_vnd,
            "each": s.gemini_image_vnd}


def _back(month: str, ok: str = "", err: str = "") -> RedirectResponse:
    q = f"?thang={month}" + (f"&ok={quote(ok)}" if ok else "") + (f"&loi={quote(err)}" if err else "")
    return RedirectResponse("/chi-phi-ai" + q, status_code=303)


@router.post("/chi-phi-ai/{action}")
async def act(action: str, request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    _owner(user)
    month = _month(form.get("thang", ""))
    try:
        if action == "ngan-sach":
            client = session.get(Client, _int(form.get("client_id", ""), "khách", False))
            if client is None:
                raise BusinessError("NOT_FOUND", "Không có khách này.", status=404)
            period = ai_gate.DEFAULT_PERIOD if form.get("period") == ai_gate.DEFAULT_PERIOD else month
            calls = _int(form.get("limit_calls", ""), "Trần lượt")
            vnd = _int(form.get("limit_vnd", ""), "Trần tiền")
            pct = _int(form.get("alert_pct", ""), "Mức báo") or 80
            ai_gate.set_budget(session, client.id, period, calls, vnd, min(pct, 100))
            audit_log(session, user.id, "ai.budget", client.id, period=period, calls=calls, vnd=vnd, pct=pct)
            session.commit()
            return _back(month, f"Đã lưu ngân sách AI {client.code} ({'mặc định' if period == ai_gate.DEFAULT_PERIOD else period}).")
        if action == "phi-goi":
            for w in WRITERS:
                fee = _int(form.get(w, ""), f"Phí gói {w}")
                if fee is not None:
                    ai_gate.set_fee(session, month, w, fee)
            audit_log(session, user.id, "ai.plan_fee", month=month)
            session.commit()
            return _back(month, f"Đã lưu phí gói tháng {month}.")
        if action == "chinh-sach":
            client = session.get(Client, _int(form.get("client_id", ""), "khách", False))
            if client is None:
                raise BusinessError("NOT_FOUND", "Không có khách này.", status=404)
            mode = form.get("mode", "")
            if mode and mode not in AI_POLICIES:
                raise BusinessError("INVALID", "Chính sách AI không hợp lệ.")
            if mode == "NOI_BO_CLI" and client.package != "NOI_BO":
                raise BusinessError("INVALID", "Khách ngoài không được dùng gói đăng nhập (điều khoản nhà cung cấp).")
            client.ai_policy = {**(client.ai_policy or {}), "mode": mode} if mode else {}
            audit_log(session, user.id, "ai.policy", client.id, mode=mode or "MAC_DINH")
            session.commit()
            return _back(month, f"Đã đổi chính sách AI của {client.code}.")
    except BusinessError as e:
        if e.status >= 500:
            raise
        session.rollback()
        return _back(month, err=e.message)
    raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
