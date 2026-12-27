"""Đội AI đợt 2: soát chéo bài web. Máy này viết thì máy kia soát (Codex viết → Claude soát và ngược lại).

Sau khi máy viết xong một bài web của khách bật Đội AI, bài được giao cho máy còn lại đọc soát: sai sự thật kỹ thuật,
điều thương hiệu cấm (hứa thời gian, ưu đãi...), lặp ý, nhồi từ khóa, lỗi chính tả. App chấm thêm điểm SEO dự kiến.
- Đạt (máy soát đồng ý và đủ điểm): ghi "Đạt soát chéo", bài chờ người duyệt (hoặc tự đăng có hẹn giờ, app/team.py).
- Chưa đạt lần đầu: tự gửi máy viết viết lại MỘT lần kèm góp ý; viết xong lại soát.
- Vẫn chưa đạt: "Cần anh xem". Từ 09/12/2026 lượt mỗi giờ tự gửi sửa thêm tối đa 2 lượt (app/stuck_fix.py); vẫn
  chưa đạt thì chờ anh, không bao giờ tự đăng.
Soát chéo không đổi trạng thái duyệt của bài, không đăng gì. Lỗi máy soát thì bài vẫn chờ người duyệt như cũ.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from . import seo_score
from .content import EDITABLE, _event, writer_of
from .errors import BusinessError
from .models import Client, ContentItem

MAX_REWRITES = 1
STUCK_MINUTES = 20
BODY_CHARS = 12000
DEFAULT_MIN_SCORE = 70
QC_STATUSES = {"CHO": "Chờ máy soát", "DANG": "Máy đang soát", "VIET_LAI": "Đang viết lại theo góp ý",
               "DAT": "Đạt soát chéo", "KHONG_DAT": "Chưa đạt, cần anh xem", "LOI": "Máy soát lỗi"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def reviewer_of(item: ContentItem) -> str:
    return "claude" if writer_of(item) == "CODEX" else "codex"


def min_score(client: Client) -> int:
    from . import autopublish_policy
    p = autopublish_policy.current(object_session(client), client.id) if object_session(client) else None
    return p.min_score if p is not None else DEFAULT_MIN_SCORE


def queue(item: ContentItem) -> bool:
    """Gọi khi máy viết xong bài web. Chỉ khách bật Đội AI; giữ số lần đã viết lại."""
    if item.channel != "WEB" or not item.client.team_on or not item.body:
        return False
    qc = dict(item.qc or {})
    item.qc = {"status": "CHO", "by": reviewer_of(item), "tries": int(qc.get("tries") or 0),
               "notes": qc.get("notes") or [], "changed": _now().isoformat(),
               **({"tu_go": qc["tu_go"]} if qc.get("tu_go") else {})}  # tự gỡ bài kẹt (app/stuck_fix.py): giữ số lượt
    _event(item, "Đội AI", f"Giao {'Claude' if item.qc['by'] == 'claude' else 'Codex'} (Z2) soát chéo")
    return True


def prompt(item: ContentItem) -> str:
    c = item.client
    b = c.brand
    kw = item.keyword.keyword if item.keyword else item.title
    lines = [
        "Bạn là biên tập viên soát bài web tiếng Việt cho một doanh nghiệp địa phương ở TP.HCM. Một máy AI khác đã viết",
        "bài dưới đây. Đọc kỹ và chỉ ra lỗi THẬT cần sửa trước khi đăng. Không viết lại bài.",
        "",
        f"Doanh nghiệp: {c.name}. Ngành: {c.industry or 'dịch vụ'}.",
        f"Từ khóa chính: {kw}",
    ]
    if b and b.forbidden:
        lines.append(f"Thương hiệu TUYỆT ĐỐI không cho viết: {b.forbidden.strip()[:600]}")
    if b and b.services:
        lines.append(f"Dịch vụ thật của doanh nghiệp: {b.services.strip()[:600]}")
    lines += [
        "",
        "Kiểm tra:",
        "- Thông tin kỹ thuật sai hoặc bịa (mã máy, mã mực, số trang, tính năng), con số không có căn cứ.",
        "- Vi phạm điều thương hiệu cấm ở trên (nếu có), hứa thời gian tính bằng phút, ưu đãi bịa, nói xấu đối thủ.",
        "- Giá ghi trong bài phải có căn cứ (giá thật được đưa); giá tự đoán hoặc chỗ trống kiểu [điền giá] là lỗi.",
        "- Lời khẳng định tuyệt đối không căn cứ (\"rẻ nhất\", \"tốt nhất\", \"số 1\").",
        "- Lặp ý nhiều, nhồi từ khóa, câu vô nghĩa, lỗi chính tả / sai dấu rõ ràng.",
        "- Bài không trả lời đúng điều người tìm từ khóa chính muốn biết.",
        "Lỗi nhỏ về văn phong thì bỏ qua. Bài ổn thì đánh giá đạt.",
        "",
        f"TIÊU ĐỀ: {item.title}",
        f"MÔ TẢ: {item.meta_description}",
        "NỘI DUNG:",
        item.body[:BODY_CHARS],
        "",
        'Chỉ trả về JSON đúng dạng: {"dat": true hoặc false, "loi": ["lỗi 1 (chỗ nào, sửa thế nào)", "..."]}'
        " — tối đa 6 lỗi, mỗi lỗi một câu ngắn.",
    ]
    return "\n".join(lines)


def take(session: Session, may: str, limit: int = 2) -> list[dict]:
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    stuck = (_now() - timedelta(minutes=STUCK_MINUTES)).isoformat()
    for item in session.scalars(select(ContentItem).where(ContentItem.qc["status"].astext == "DANG",
                                                          ContentItem.qc["changed"].astext < stuck)):
        item.qc = {**item.qc, "status": "CHO"}
    from . import ai_gate
    rows = session.scalars(select(ContentItem).where(ContentItem.qc["status"].astext == "CHO",
                                                     ContentItem.qc["by"].astext == may,
                                                     ContentItem.client_id.notin_(ai_gate.blocked_client_ids(session)))
                           .order_by(ContentItem.id).limit(limit)
                           .with_for_update(skip_locked=True)).all()
    out = []
    for item in rows:
        if item.status not in EDITABLE or item.ai_status or not item.body:  # đã duyệt hoặc đang viết: bỏ soát
            item.qc = {**item.qc, "status": ""}
            continue
        if not ai_gate.admit(session, item.client, "SOAT_CHEO", item.id):
            continue
        item.qc = {**item.qc, "status": "DANG", "changed": _now().isoformat()}
        out.append({"id": item.id, "loai": "SOAT_CHEO", "ten": f"{item.client.code} · {item.title}",
                    "lenh": prompt(item)})
    session.commit()
    return out


def _running(session: Session, item_id: int) -> ContentItem:
    item = session.get(ContentItem, item_id)
    if item is None or (item.qc or {}).get("status") != "DANG":
        raise BusinessError("NOT_RUNNING", "Bài này không còn chờ máy soát.", status=409)
    return item


def submit(session: Session, item_id: int, answer: str) -> dict:
    from .studio_auto import _json
    item = _running(session, item_id)
    who = "Claude (Z2)" if item.qc.get("by") == "claude" else "Codex (Z2)"
    try:
        data = _json(answer)
    except BusinessError as e:
        item.qc = {**item.qc, "status": "LOI", "error": e.message}
        _event(item, who, "Soát chéo lỗi", e.message)
        session.commit()
        return {"ok": False}
    notes = [" ".join(str(x).split())[:300] for x in (data.get("loi") or []) if str(x).strip()][:6]
    agree = data.get("dat") is True
    scored = seo_score.score_draft(item)
    score = scored[0] if scored else None
    need = min_score(item.client)
    seo_notes = []
    if score is not None and score < need:
        seo_notes = [f"Điểm SEO {score}/100 (cần {need}): {c['name']}: {c['note']}"
                     for c in seo_score.issues(scored[1], limit=3)]
    ok = agree and not seo_notes
    tries = int(item.qc.get("tries") or 0)
    base = {**item.qc, "notes": notes + seo_notes, "score": score, "at": _now().isoformat(), "changed": _now().isoformat()}
    if ok:
        item.qc = {**base, "status": "DAT"}
        _event(item, who, "Đạt soát chéo", f"Điểm SEO {score}/100" if score is not None else "")
    elif tries < MAX_REWRITES and item.status in EDITABLE:
        item.qc = {**base, "status": "VIET_LAI", "tries": tries + 1}
        item.ai_status, item.ai_error, item.ai_changed_at = "QUEUED", "", _now()
        _event(item, who, "Chưa đạt soát chéo, gửi viết lại", "; ".join(base["notes"]))
    else:
        item.qc = {**base, "status": "KHONG_DAT"}
        _event(item, who, "Chưa đạt soát chéo, cần anh xem", "; ".join(base["notes"]))
    session.commit()
    return {"ok": True, "status": item.qc["status"]}


def fail(session: Session, item_id: int, reason: str) -> None:
    item = _running(session, item_id)
    item.qc = {**item.qc, "status": "LOI", "error": (reason or "Máy không soát được.")[:300]}
    _event(item, "Đội AI", "Máy soát lỗi", item.qc["error"])
    session.commit()


def rewrite_lines(item: ContentItem) -> list[str]:
    """Thêm vào yêu cầu gửi máy viết khi viết lại theo góp ý soát chéo."""
    qc = item.qc or {}
    if qc.get("status") != "VIET_LAI" or not item.body:
        return []
    return ["", "ĐÂY LÀ BẢN SỬA THEO GÓP Ý CỦA NGƯỜI SOÁT. Sửa đúng các lỗi sau, giữ phần không bị nhắc:",
            *[f"- {n}" for n in qc.get("notes") or []], "", "BẢN ĐÃ VIẾT:", f"TIÊU ĐỀ: {item.title}", item.body, ""]


def passed(item: ContentItem) -> bool:
    qc = item.qc or {}
    return qc.get("status") == "DAT" and isinstance(qc.get("score"), int) and qc["score"] >= min_score(item.client)


def label(item: ContentItem) -> str:
    return QC_STATUSES.get((item.qc or {}).get("status", ""), "")
