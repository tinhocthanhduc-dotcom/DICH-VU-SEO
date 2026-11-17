"""Khóa AI (BYOK, B31): nhập / kiểm tra / tắt / xóa khóa API của từng khách, chọn khóa cho từng mức, đơn giá model,
chi phí theo khóa. Chỉ tài khoản Chủ (người quản trị các workspace đang do Thành Đức vận hành).

Khóa gốc chỉ đi vào qua ô mật khẩu lúc thêm; trang chỉ hiện 4 ký tự cuối. Không có route nào trả khóa gốc."""
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import ai_gate, ai_keys
from ..ai_providers import ADAPTERS
from ..audit import log as audit_log
from ..db import get_session
from ..errors import BusinessError
from ..models import AI_POLICIES, AI_PROVIDERS, AI_TIERS, CREDENTIAL_STATUSES, AiCredential, AiRun, Client, User
from . import form_data, render, web_user
from .ai_cost_views import _int, _owner

router = APIRouter(include_in_schema=False)


def usage(session: Session, month: str) -> dict[int, dict]:
    """Theo khóa, trong tháng: số lượt, token vào/ra, chi phí ước tính, số lượt thiếu đơn giá."""
    start, end = ai_gate.month_range(month)
    rows = session.execute(select(AiRun.credential_id, func.count(), func.coalesce(func.sum(AiRun.tokens_in), 0),
                                  func.coalesce(func.sum(AiRun.tokens_out), 0),
                                  func.coalesce(func.sum(AiRun.cost_vnd), 0),
                                  func.count().filter(AiRun.cost_vnd.is_(None) & (AiRun.status == "DONE")))
                           .where(AiRun.credential_id.isnot(None), AiRun.created_at >= start, AiRun.created_at < end)
                           .group_by(AiRun.credential_id)).all()
    return {r[0]: {"runs": r[1], "tin": r[2], "tout": r[3], "vnd": r[4], "no_price": r[5]} for r in rows}


@router.get("/khoa-ai", response_class=HTMLResponse)
def page(request: Request, ok: str = "", loi: str = "", user: User = Depends(web_user),
         session: Session = Depends(get_session)):
    _owner(user)
    month = ai_gate.period_of()
    creds: dict[int, list[AiCredential]] = {}
    for c in session.scalars(select(AiCredential).order_by(AiCredential.id)):
        creds.setdefault(c.client_id, []).append(c)
    clients = []
    for c in session.scalars(select(Client).order_by(Client.code)):
        clients.append({"client": c, "policy": ai_gate.policy(c), "keys": creds.get(c.id, []),
                        "chosen": (c.ai_policy or {}).get("keys") or {}, "waiting": ai_gate.waiting_reason(session, c)})
    used_models = sorted({(k.provider, m) for ks in creds.values() for k in ks for m in (k.models or {}).values() if m})
    priced = {(p.provider, p.model) for p in ai_keys.prices(session)}
    return render(request, "ai_keys.jinja", user, clients=clients, usage=usage(session, month), month=month,
                  prices=ai_keys.prices(session), unpriced=[m for m in used_models if m not in priced],
                  AI_POLICIES=AI_POLICIES, AI_PROVIDERS=AI_PROVIDERS, AI_TIERS=AI_TIERS,
                  STATUSES=CREDENTIAL_STATUSES, DEFAULTS={k: a.default_models for k, a in ADAPTERS.items()},
                  today=date.today().isoformat(), VN=ai_gate.VN, message=ok, error=loi)


def _back(ok: str = "", err: str = "") -> RedirectResponse:
    q = (f"?ok={quote(ok)}" if ok else "") + (f"{'&' if ok else '?'}loi={quote(err)}" if err else "")
    return RedirectResponse("/khoa-ai" + q, status_code=303)


def _client(session: Session, form: dict) -> Client:
    client = session.get(Client, _int(form.get("client_id", ""), "khách", False))
    if client is None:
        raise BusinessError("NOT_FOUND", "Không có khách này.", status=404)
    return client


def _tiers(form: dict) -> dict:
    return {t: form.get(f"model_{t}", "") for t in AI_TIERS}


ACTIONS = {"don-gia", "them", "chon-khoa", "kiem-tra", "model", "tat", "bat", "xoa"}


@router.post("/khoa-ai/{action}")
async def act(action: str, request: Request, user: User = Depends(web_user), session: Session = Depends(get_session)):
    form = await form_data(request)
    _owner(user)
    if action not in ACTIONS:
        raise BusinessError("NOT_FOUND", "Không có thao tác này.", status=404)
    try:
        if action == "don-gia":
            try:
                since = date.fromisoformat(form.get("tu_ngay", "") or date.today().isoformat())
            except ValueError:
                raise BusinessError("INVALID", "Ngày hiệu lực không hợp lệ.") from None
            ai_keys.set_price(session, form.get("provider", ""), form.get("model", ""),
                              _int(form.get("in_vnd", ""), "Giá token vào", False),
                              _int(form.get("out_vnd", ""), "Giá token ra", False), since)
            audit_log(session, user.id, "ai.price", provider=form.get("provider", ""), model=form.get("model", ""))
            session.commit()
            return _back("Đã lưu đơn giá.")
        client = _client(session, form)
        if action == "them":
            cred = ai_keys.add(session, client, form.get("provider", ""), form.get("secret", ""), form.get("label", ""),
                               _tiers(form), user.id)
            audit_log(session, user.id, "ai.key_add", client.id, credential_id=cred.id, last4=cred.last4)
            session.commit()
            note = ""
            if ai_gate.policy(client) != "BYOK":
                note = " Khách chưa đặt chính sách \"Khóa API riêng\" ở trang Chi phí AI nên khóa chưa được dùng."
            return _back(f"Đã lưu khóa …{cred.last4} của {client.code}. Bấm Kiểm tra để bắt đầu dùng.{note}")
        if action == "chon-khoa":
            keys = {}
            for t in AI_TIERS:
                v = form.get(f"key_{t}", "")
                if v:
                    keys[t] = ai_keys.get(session, client.id, _int(v, "khóa", False)).id
            client.ai_policy = {**(client.ai_policy or {}), "keys": keys}
            audit_log(session, user.id, "ai.key_choose", client.id, keys=keys)
            session.commit()
            return _back(f"Đã chọn khóa cho từng mức của {client.code}.")
        cred = ai_keys.get(session, client.id, _int(form.get("cred_id", ""), "khóa", False))
        if action == "kiem-tra":
            good = ai_keys.check(session, cred)
            audit_log(session, user.id, "ai.key_check", client.id, credential_id=cred.id, status=cred.status)
            session.commit()
            return _back(f"Khóa …{cred.last4} dùng được.") if good else _back(err=f"Khóa …{cred.last4}: {cred.status_note}")
        if action == "model":
            ai_keys.set_models(cred, _tiers(form))
            msg = f"Đã lưu model cho khóa …{cred.last4}."
        elif action == "tat":
            ai_keys.disable(cred, False)
            msg = f"Đã tắt khóa …{cred.last4}."
        elif action == "bat":
            ai_keys.disable(cred, True)
            msg = f"Đã bật khóa …{cred.last4}, bấm Kiểm tra để dùng lại."
        else:  # xoa
            if form.get("chac", "") != "1":
                raise BusinessError("INVALID", "Đánh dấu ô \"Xóa hẳn\" để xóa khóa.")
            ai_keys.delete(cred)
            msg = f"Đã xóa khóa …{cred.last4} (không khôi phục được)."
        audit_log(session, user.id, f"ai.key_{action.replace('-', '_')}", client.id, credential_id=cred.id)
        session.commit()
        return _back(msg)
    except BusinessError as e:
        if e.status >= 500:
            raise
        session.rollback()
        return _back(err=e.message)
