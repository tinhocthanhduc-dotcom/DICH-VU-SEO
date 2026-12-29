"""AI trên Z2 tự đối chiếu thông số và tự tick "Đã xác nhận" (anh Tuấn chốt 07/12/2026: bỏ hoàn toàn duyệt tay bước này).

Hai chỗ trước đây người phải đối chiếu rồi tick tay:
1. Bộ ảnh sản phẩm (product_sheets.rows[].ok): dòng thông số in lên ảnh 03 và dùng soạn chữ ảnh 04.
   Có dòng chưa tick, chưa được AI xét → giao Claude/Codex trên Z2 (theo máy viết của khách) việc "KIEM_TS" trên phiếu
   ảnh 03. AI trả về từng dòng: đạt / sửa theo nguồn / bỏ, kèm lý do. App vẫn soát lại bằng luật trước khi tick:
   - "đạt" chỉ được tick khi giá trị thật sự có trên trang sản phẩm (thuộc tính Woo hoặc chữ trong trang);
   - "sửa" chỉ nhận giá trị mới có trên trang; không thì coi là bỏ;
   - dòng có giá tiền, bảo hành, ưu đãi thì luôn bỏ (không in lên ảnh).
   AI lỗi, máy Z2 tắt quá CHO_AI_GIO giờ, hoặc phiếu ảnh 03 đã khóa → máy đối chiếu thẳng với web bằng luật (cùng các
   bước trên, sai nhãn trùng thì sửa theo web), không chờ người.
2. Hồ sơ marketing sản phẩm (product_briefs): dòng Chưa kiểm khớp thông số trên web → Đã kiểm (nguồn = trang web);
   không khớp → Giả định (không bao giờ được dùng làm thông số trong bài). Rồi tự xác nhận hồ sơ.

Mỗi dòng giữ kết quả trong r["ai"] = {kq, ly_do, v, luc, boi} và lịch sử hồ sơ; dòng bị bỏ / bị sửa thì báo Zalo qua
hộp thư ra. Người vẫn tick / bỏ tick tay được; AI không xét lại dòng đã có kết quả cho đúng giá trị đó.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, outbox
from .errors import BusinessError
from .image_specs import plain, tidy_specs
from .models import MediaProject, Product, ProductBrief, ProductSheet, WebItem

TASK = "KIEM_TS"
RULES = "Máy (Z2) đối chiếu web"
CHO_AI_GIO = 6           # việc AI nằm chờ quá chừng này giờ (máy Z2 tắt) thì máy tự đối chiếu bằng luật
KQ = {"DAT": "Đạt", "SUA": "Sửa theo web", "BO": "Bỏ"}
_NEVER = re.compile(r"\d[\d.,]*\s*(đ\b|đồng|vnđ|vnd|nghìn|ngàn|triệu)|\bgiá\b|bảo\s*hành|ưu\s*đãi|khuyến\s*mãi|"
                    r"giảm\s*giá|miễn\s*phí", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _norm(text: str) -> str:
    return " ".join(plain(str(text or "")).replace("–", "-").split()).strip(" .;,")


# ---------- Nguồn đối chiếu: trang sản phẩm trên web (đã đồng bộ ở web_items) ----------

class Evidence:
    def __init__(self, specs: list[list[str]], text: str):
        self.specs = specs
        self.values = {_norm(v) for v, _ in specs if _norm(v)}
        self.by_label = {}
        for v, lab in specs:
            if _norm(lab) and _norm(v):
                self.by_label.setdefault(_norm(lab), str(v).strip())
        self.text = _norm(text)

    def has(self, value: str) -> bool:
        v = _norm(value)
        return bool(v) and (v in self.values or (len(v) >= 3 and v in self.text))

    def web_value(self, label: str) -> str:
        return self.by_label.get(_norm(label), "")


def web_item(session: Session, sheet: ProductSheet) -> WebItem | None:
    if not (sheet.product_ref or "").isdigit():
        return None
    return session.scalar(select(WebItem).where(WebItem.client_id == sheet.client_id, WebItem.kind == "product",
                                                WebItem.wp_id == int(sheet.product_ref)))


def evidence(session: Session, sheet: ProductSheet) -> Evidence:
    from . import markdown
    w = web_item(session, sheet)
    raw = [[str(v), str(lb)] for v, lb in ((w.specs if w is not None else None) or []) if str(v).strip()]
    specs = raw + tidy_specs(raw, sheet.title) if raw else []
    page = " ".join([sheet.text or "", markdown.to_text((w.content or "") if w is not None else ""),
                     (w.excerpt or "") if w is not None else ""])
    return Evidence(specs, page)


# ---------- Bộ ảnh sản phẩm ----------

def pending(sheet: ProductSheet) -> list[int]:
    """Số thứ tự dòng chưa tick mà AI chưa xét (hoặc đã xét nhưng người đã đổi giá trị)."""
    out = []
    for i, r in enumerate(sheet.rows or []):
        ai = r.get("ai") or {}
        if r.get("value") and not r.get("ok") and ai.get("v") != r.get("value"):
            out.append(i)
    return out


def _carrier(session: Session, sheet: ProductSheet) -> MediaProject | None:
    from .product_sets import set_projects
    from .studio import EDITABLE
    p = set_projects(session, sheet).get("03")
    return p if p is not None and p.status in EDITABLE else None


def queue(session: Session, sheet: ProductSheet, actor: str = "Máy") -> str:
    """Có dòng chờ xét: giao AI trên Z2 (không commit). Không có phiếu ảnh 03 để giao thì máy đối chiếu luôn.
    Trả về "ai" (đã giao / đang chờ), "luat" (máy đã đối chiếu xong), "" (không có gì để xét)."""
    from .product_sets import _log
    from .studio_auto import queue_ai
    if not pending(sheet):
        p = _carrier(session, sheet)
        if p is not None and p.ai_task == TASK and p.ai_status == "QUEUED":
            p.ai_task = p.ai_status = ""  # đã đủ (người / nháp chiến dịch đã tick): thôi giao AI
        return ""
    p = _carrier(session, sheet)
    if p is None:
        by_rules(session, sheet, "phiếu ảnh 03 đã khóa hoặc chưa có")
        return "luat"
    if p.ai_task == TASK and p.ai_status in ("QUEUED", "RUNNING"):
        return "ai"
    if p.ai_status in ("QUEUED", "RUNNING"):
        return "ai"  # phiếu đang có việc AI khác: lượt quét sau giao tiếp
    queue_ai(p, TASK)
    _log(sheet, actor, f"Giao AI trên Z2 đối chiếu {len(pending(sheet))} dòng thông số với trang sản phẩm")
    return "ai"


def prompt(session: Session, p: MediaProject) -> str:
    from .product_sets import sheet_of
    sheet = sheet_of(session, p)
    if sheet is None:
        raise BusinessError("NO_SHEET", "Phiếu không còn thuộc bộ ảnh nào.")
    rows = pending(sheet)
    if not rows:
        raise BusinessError("NOTHING", "Không còn dòng thông số nào chờ đối chiếu.")
    ev = evidence(session, sheet)
    w = web_item(session, sheet)
    parts = [
        "Bạn là người kiểm thông số sản phẩm. Đối chiếu từng dòng thông số dưới đây với NGUỒN (trang sản phẩm trên web"
        " của cửa hàng). Trả về đúng một khối JSON, không giải thích ngoài JSON.",
        f"Sản phẩm: {sheet.title}" + (f" ({w.link})" if w is not None and w.link else ""),
        "Dòng cần kiểm (số. nhãn | giá trị | nguồn ghi):",
        *[f"{i + 1}. {sheet.rows[i].get('label', '')} | {sheet.rows[i].get('value', '')} | "
          f"{sheet.rows[i].get('source', '')}" for i in rows],
        "NGUỒN – thông số trên trang sản phẩm (giá trị | nhãn):",
        *([f"- {v} | {lb}" for v, lb in ev.specs[:60]] or ["- (trang chưa có thuộc tính thông số)"]),
    ]
    text = " ".join(" ".join([sheet.text or "", (w.content or "") if w is not None else ""]).split())
    if text:
        from . import markdown
        parts.append("NGUỒN – mô tả trên trang sản phẩm:\n" + markdown.to_text(text)[:3000])
    parts += [
        "Quy tắc: \"dat\" khi giá trị đúng như nguồn (cách viết khác nhưng cùng nghĩa vẫn đạt);"
        " \"sua\" khi nguồn ghi khác: chép NGUYÊN VĂN giá trị đúng từ nguồn vào \"gia_tri\";"
        " \"bo\" khi nguồn không có căn cứ, khi dòng là giá tiền / bảo hành / ưu đãi, hoặc khi không chắc."
        " Không đoán, không dùng hiểu biết bên ngoài nguồn.",
        'Mẫu JSON: {"dong": [{"so": 1, "ket_qua": "dat" hoặc "sua" hoặc "bo", "gia_tri": "chỉ khi sua",'
        ' "ly_do": "ngắn gọn, nói thấy ở đâu trên nguồn"}]}',
    ]
    return "\n".join(parts)


def _decide(ev: Evidence, row: dict, kq: str, value: str, why: str) -> tuple[str, str, str]:
    """Luật soát lại lời AI: trả về (kết quả, giá trị cuối, lý do)."""
    old = row.get("value", "")
    if _NEVER.search(f"{row.get('label', '')} {old}"):
        return "BO", old, "Dòng có giá / bảo hành / ưu đãi: không in lên ảnh."
    if kq == "DAT":
        if ev.has(old):
            return "DAT", old, why or "Khớp thông số trên trang sản phẩm."
        web = ev.web_value(row.get("label", ""))
        if web and ev.has(web):
            return "SUA", web, f"Trang web ghi \"{web}\", không phải \"{old}\": sửa theo web."
        return "BO", old, f"AI cho đạt nhưng không thấy \"{old}\" trên trang sản phẩm: chưa in lên ảnh."
    if kq == "SUA":
        new = " ".join(str(value or "").split())[:120]
        if new and ev.has(new) and not _NEVER.search(new):
            return "SUA", new, why or f"Sửa theo trang web: \"{old}\" → \"{new}\"."
        return "BO", old, f"AI đề nghị sửa thành \"{new}\" nhưng không thấy trên trang sản phẩm: bỏ."
    return "BO", old, why or "Không thấy căn cứ trên trang sản phẩm."


def _apply(session: Session, sheet: ProductSheet, verdicts: dict[int, tuple[str, str, str]], actor: str) -> dict:
    from .product_sets import _Actor, _auto_choose, _log, _refresh
    rows = [dict(r) for r in sheet.rows or []]
    when = _now().isoformat(timespec="seconds")
    count = {"DAT": 0, "SUA": 0, "BO": 0}
    report = []
    for i, (kq, value, why) in verdicts.items():
        if i >= len(rows):
            continue
        r = rows[i]
        old = r.get("value", "")
        r["value"], r["ok"] = value, kq in ("DAT", "SUA")
        r["ai"] = {"kq": kq, "ly_do": why[:300], "v": value, "luc": when, "boi": actor}
        count[kq] += 1
        if kq != "DAT":
            report.append(f"{r.get('label', '')}: " + (f"\"{old}\" → \"{value}\"" if kq == "SUA" else f"bỏ \"{old}\""))
    sheet.rows = rows
    _log(sheet, actor, f"Tự đối chiếu thông số: {count['DAT']} đạt, {count['SUA']} sửa theo web, {count['BO']} bỏ"
         + (" (" + "; ".join(report)[:400] + ")" if report else ""))
    audit.log(session, None, "product_set.spec_auto_confirm", sheet.client_id, sheet_id=sheet.id, by=actor, **count)
    if report:
        outbox.add(session, "SP_THONG_SO", {"ten": sheet.title[:120], "dong": "; ".join(report)[:600],
                                            "duong_dan": f"/xuong-anh/bo/{sheet.id}#thong-so"},
                   client_id=sheet.client_id, dedupe_key=f"sp-thong-so:{sheet.id}:{when}")
    carrier = _carrier(session, sheet)
    if carrier is not None and carrier.ai_task == TASK and not pending(sheet):
        carrier.ai_task = carrier.ai_status = ""  # đã xét hết (máy đối chiếu thay): thôi việc AI còn treo
    if not sheet.batch:
        return count  # chưa mở bộ ảnh: chỉ tick, ảnh 03/04 làm khi bấm Làm bộ ảnh
    who = _Actor(actor)
    try:
        with session.begin_nested():
            _refresh(session, who, sheet)
            _auto_choose(session, who, sheet)
    except BusinessError as e:
        _log(sheet, actor, f"Chưa làm tiếp được ảnh 03/04: {e.message}")
    return count


def by_rules(session: Session, sheet: ProductSheet, why: str = "") -> dict:
    """Máy đối chiếu thẳng với web (khi AI không làm được): không chờ người. Không commit."""
    ev = evidence(session, sheet)
    verdicts = {}
    for i in pending(sheet):
        r = sheet.rows[i]
        verdicts[i] = _decide(ev, r, "DAT", "", "")
    if not verdicts:
        return {}
    actor = RULES + (f" ({why})" if why else "")
    return _apply(session, sheet, verdicts, actor)


def apply_answer(session: Session, p: MediaProject, data: dict, actor: str) -> dict:
    """Kết quả AI trên Z2 cho việc KIEM_TS: soát lại bằng luật rồi tick. Không commit."""
    from .product_sets import sheet_of
    p.ai_task = p.ai_status = p.ai_error = ""
    sheet = sheet_of(session, p)
    if sheet is None:
        return {"ok": True, "bo_qua": "phiếu không còn thuộc bộ ảnh"}
    rows = pending(sheet)
    lines = data.get("dong")
    if not isinstance(lines, list):
        raise BusinessError("BAD_ANSWER", "thiếu danh sách \"dong\"")
    ev = evidence(session, sheet)
    said = {}
    for x in lines:
        if not isinstance(x, dict):
            continue
        try:
            n = int(x.get("so")) - 1
        except (TypeError, ValueError):
            continue
        said[n] = x
    verdicts = {}
    for i in rows:
        x = said.get(i) or {}
        kq = {"dat": "DAT", "sua": "SUA"}.get(str(x.get("ket_qua", "")).strip().lower(), "BO")
        why = " ".join(str(x.get("ly_do") or "").split())[:300]
        if not x:
            why = "AI không trả lời dòng này: bỏ."
        verdicts[i] = _decide(ev, sheet.rows[i], kq, str(x.get("gia_tri") or ""), why)
    return {"ok": True, **_apply(session, sheet, verdicts, actor)}


def after_fail(session: Session, p: MediaProject, reason: str) -> None:
    """AI trên Z2 không làm được: máy đối chiếu bằng luật ngay, không để dòng nằm chờ người. Không commit."""
    from .product_sets import sheet_of
    p.ai_task = p.ai_status = ""
    p.ai_error = ""
    sheet = sheet_of(session, p)
    if sheet is not None:
        by_rules(session, sheet, f"AI lỗi: {reason}"[:120])


def sweep(session: Session, now: datetime | None = None) -> int:
    """Lượt mỗi giờ: giao AI các bộ còn dòng chờ; việc AI nằm chờ quá CHO_AI_GIO giờ thì máy tự đối chiếu. Có commit."""
    now = now or _now()
    done = 0
    for sheet in session.scalars(select(ProductSheet).order_by(ProductSheet.id)).all():
        if not pending(sheet) or (sheet.extra or {}).get("paused"):  # bộ đã dừng (chỉ máy in, 29/12/2026)
            continue
        p = _carrier(session, sheet)
        changed = p.ai_changed_at if p is not None else None
        if p is not None and p.ai_task == TASK and p.ai_status == "QUEUED" and changed is not None \
                and changed < now - timedelta(hours=CHO_AI_GIO):
            p.ai_task = p.ai_status = ""
            by_rules(session, sheet, f"AI trên Z2 chưa nhận việc sau {CHO_AI_GIO} giờ")
        else:
            queue(session, sheet)
        done += 1
        session.commit()
    for brief in open_briefs(session):
        auto_confirm_brief(session, brief)
        session.commit()
        done += 1
    return done


# ---------- Hồ sơ marketing sản phẩm ----------

def open_briefs(session: Session) -> list[ProductBrief]:
    """Bản mới nhất của mỗi sản phẩm còn ở trạng thái Nháp."""
    out = []
    for b in session.scalars(select(ProductBrief).where(ProductBrief.status == "NHAP")
                             .order_by(ProductBrief.product_id, ProductBrief.version.desc())).all():
        last = session.scalar(select(ProductBrief.version).where(ProductBrief.product_id == b.product_id)
                              .order_by(ProductBrief.version.desc()).limit(1))
        if last == b.version and b.facts:
            out.append(b)
    return out


def auto_confirm_brief(session: Session, brief: ProductBrief) -> ProductBrief:
    """Dòng Chưa kiểm khớp trang web → Đã kiểm; không khớp → Giả định. Rồi tự xác nhận. Không commit."""
    if brief.status != "NHAP" or not brief.facts:
        return brief
    p = session.get(Product, brief.product_id)
    w = p.web_item if p is not None else None
    raw = [[str(v), str(lb)] for v, lb in ((w.specs if w is not None else None) or []) if str(v).strip()]
    lines = {_norm(f"{lb}: {v}") for v, lb in raw} | {_norm(v) for v, _ in raw}
    link = (w.link if w is not None else "") or "Trang sản phẩm trên web"
    facts, moved = [], 0
    for f in brief.facts:
        f = dict(f)
        if f.get("kind") == "CHUA_KIEM":
            text = _norm(f.get("text"))
            value = _norm(str(f.get("text", "")).partition(":")[2])
            if (text in lines or (value and value in lines)) and not _NEVER.search(f.get("text", "")):
                f["kind"], f["source"] = "DA_KIEM", f.get("source") or link
            else:
                f["kind"] = "GIA_DINH"
                f["source"] = (f.get("source") or "") + " (máy: không thấy trên trang web, để Giả định)"
                f["source"] = f["source"].strip()[:300]
                moved += 1
        elif f.get("kind") == "DA_KIEM" and not f.get("source"):
            f["kind"] = "GIA_DINH"
            moved += 1
        facts.append(f)
    brief.facts = facts
    brief.status, brief.checked_by, brief.checked_at = "DA_KIEM", RULES, _now()
    audit.log(session, None, "product.brief_auto_confirm", brief.client_id, product_id=brief.product_id,
              version=brief.version, gia_dinh=moved)
    if moved and p is not None:
        outbox.add(session, "SP_THONG_SO", {"ten": p.name[:120], "dong": f"{moved} dòng hồ sơ không thấy trên web, "
                                            "đã để Giả định (không dùng trong bài)",
                                            "duong_dan": f"/san-pham/{p.id}"},
                   client_id=brief.client_id, dedupe_key=f"brief-auto:{brief.id}")
    session.flush()
    return brief


# ---------- Phiếu Bộ ảnh của Đội AI: thông số đã xong thì AI tự duyệt ảnh và đưa lên trang sản phẩm ----------

OLD_REASON = "anh đối chiếu rồi tick Đã xác nhận."
NEW_REASON = "AI trên Z2 tự đối chiếu và tick Đã xác nhận, ảnh xong thì tự duyệt và đưa lên trang sản phẩm."


def auto_sets(session: Session, owner, http=None) -> int:
    """Lượt mỗi giờ (anh Tuấn 07/12/2026: không duyệt tay bộ ảnh nữa): phiếu Đội AI loại BO_ANH còn mở, thông số không
    còn dòng chờ đối chiếu → tự duyệt các ảnh đã ghép (ảnh máy còn làm thì để lượt sau) rồi đưa lên trang sản phẩm.
    Cùng cách với nháp chiến dịch và ảnh từ cổng tải (auto_campaigns._images_part). Có commit."""
    from .auto_campaigns import _images_part
    from .models import TeamTask
    from .team import FINAL
    done = 0
    for t in session.scalars(select(TeamTask).where(TeamTask.kind == "BO_ANH", TeamTask.status.not_in(FINAL))).all():
        if OLD_REASON in (t.reason or ""):
            t.reason = t.reason.replace(OLD_REASON, NEW_REASON)
            session.commit()
        kind, _, rid = (t.ref or "").partition(":")
        sheet = session.get(ProductSheet, int(rid)) if kind == "sheet" and rid.isdigit() else None
        if sheet is None or pending(sheet):
            continue
        try:
            note, wait = _images_part(session, owner, {"sheet_id": sheet.id}, http)
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            continue
        if wait and t.created_at is not None and t.created_at < _now() - timedelta(hours=24):
            from .intake_photos import _publish_done  # quá 24 giờ: đưa lên phần ảnh đã xong, ảnh máy chưa làm được thì bỏ
            try:
                note = _publish_done(session, owner, session.get(ProductSheet, sheet.id), http)
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                note = ""
        if note:
            from .product_sets import _log
            sheet = session.get(ProductSheet, sheet.id)
            _log(sheet, "AI (Z2) tự duyệt bộ ảnh", note)
            audit.log(session, owner.id, "product_set.auto_approve", sheet.client_id, sheet_id=sheet.id, task_id=t.id)
            done += 1
        session.commit()
    return done
