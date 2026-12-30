"""Hộp thư ra (Growth OS Đợt 4, D4-1): việc cần báo ra ngoài, ghi cùng giao dịch với thay đổi nghiệp vụ.

`add()` không commit: dòng này lưu hay mất cùng với thay đổi của người gọi, nên không có cảnh "đã đổi trạng thái nhưng quên
báo" hay "đã báo nhưng thay đổi bị hủy". n8n hỏi `/n8n/hop-thu` mỗi 10 phút, nhắn Zalo, rồi báo lại các mã đã gửi.
Gửi lỗi thì dòng vẫn chờ, lần sau gửi lại (ít nhất một lần); `dedupe_key` chặn báo trùng cùng một chuyện.
Không ghi số điện thoại, tên khách hay giá vốn vào đây.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .models import Client, OutboxEvent

TOPICS = {"AI_LOI": "Máy AI cần người xem", "AI_CHO": "Việc AI đang nằm chờ (chính sách / ngân sách)",
          "HE_THONG": "Cập nhật hệ thống (Z2 tự lên bản mới)",
          "SEO_KT": "Quét SEO kỹ thuật hằng tuần (SEOnaut trên Z2, docs/GIAM-SAT.md)",
          "FB_BINH_LUAN": "Bình luận Facebook cần anh trả lời (hỏi giá / khiếu nại)",
          "FB_TIN_NHAN": "Tin nhắn Messenger cần anh duyệt (hỏi giá / đặt hàng / khiếu nại)",
          "SP_CHON_MA": "Ảnh sản phẩm từ cổng tải cần anh chọn mã hàng",
          "SP_CAN_XEM": "Sản phẩm từ ảnh không tự đăng được, cần anh xem ở Đăng web",
          "SP_BO_ANH": "Bộ ảnh sản phẩm từ ảnh chụp đã lên trang web",
          "SP_THONG_SO": "AI tự đối chiếu thông số: có dòng bị sửa theo web hoặc bị bỏ",
          "DANH_GIA": "Đánh giá Google mới, câu trả lời máy soạn chờ duyệt",
          "GOOGLE_LOI": "Không đọc được đánh giá Google quá 1 ngày",
          "EMAIL": "Kênh Email: thư chờ Chủ duyệt, khách từ chối nhận, lỗi gửi"}
MAX_ATTEMPTS = 12  # n8n lấy 12 lần (~2 giờ) mà không báo đã gửi thì bỏ, tránh nhắn mãi một tin hỏng


def add(session: Session, topic: str, payload: dict, client_id: int | None = None, dedupe_key: str | None = None) -> None:
    """Thêm vào hộp thư ra trong giao dịch hiện tại (không commit). Trùng dedupe_key thì bỏ qua."""
    stmt = insert(OutboxEvent).values(topic=topic, payload=payload, client_id=client_id,
                                      dedupe_key=(dedupe_key or None) and dedupe_key[:200])
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"],
                                           index_where=OutboxEvent.dedupe_key.isnot(None))
    session.execute(stmt)


def _line(e: OutboxEvent, code: str, base: str = "") -> str:
    p = e.payload or {}
    if e.topic == "SP_CHON_MA":
        return (f"- {code}Ảnh sản phẩm \"{p.get('model', '')[:80]}\": {p.get('ly_do', '')[:120]} "
                f"→ chọn mã: {base}{p.get('duong_dan', '')}")
    if e.topic == "SP_BO_ANH":
        return (f"- {code}Sản phẩm {p.get('ma', '')}: đã đưa {p.get('so_anh', '')} ảnh lên trang {p.get('link', '')} "
                f"→ xem / hoàn tác: {base}{p.get('duong_dan', '')}")
    if e.topic == "SP_THONG_SO":
        return (f"- {code}Thông số \"{p.get('ten', '')[:80]}\" (AI tự đối chiếu): {p.get('dong', '')[:300]} "
                f"→ xem: {base}{p.get('duong_dan', '')}")
    if e.topic == "SP_CAN_XEM":
        return (f"- {code}Sản phẩm {p.get('ma', '')} chưa tự đăng: {p.get('ly_do', '')[:160]} "
                f"→ xem ở Đăng web: {p.get('link', '')}")
    if e.topic == "AI_LOI":
        return (f"- {code}Máy {p.get('may') or '?'} ({p.get('viec', '')}): {p.get('loai', '')}. "
                f"{p.get('loi', '')[:160]}")
    if e.topic == "FB_BINH_LUAN":
        return f"- {code}Bình luận Facebook ({p.get('loai', '')}): \"{p.get('trich', '')[:140]}\" → trả lời ở tab Facebook"
    if e.topic == "FB_TIN_NHAN":
        return (f"- {code}Tin nhắn Messenger ({p.get('loai', '')}): \"{p.get('trich', '')[:140]}\" → câu gợi ý đã soạn, "
                "duyệt và gửi ở tab Facebook (trong 24 giờ)")
    if e.topic == "DANH_GIA":
        return f"- {code}Đánh giá Google {p.get('sao', '')} sao mới, máy đã soạn câu trả lời → duyệt để đăng: {base}{p.get('duong_dan', '')}"
    if e.topic == "GOOGLE_LOI":
        return f"- {code}Hơn 1 ngày chưa đọc được đánh giá Google: {p.get('loi', '')[:200]} → {base}{p.get('duong_dan', '')}"
    if e.topic == "SEO_KT":
        return f"- {p.get('loi', '')[:1500]}"
    if e.topic in ("AI_CHO", "HE_THONG", "EMAIL"):
        return f"- {code}{p.get('loi', '')[:200]}"
    return f"- {code}{TOPICS.get(e.topic, e.topic)}"


def take(session: Session, base: str = "", limit: int = 20) -> dict:
    """Cho n8n: các tin đang chờ, gộp thành một tin Zalo. Mỗi lần lấy tăng số lần thử."""
    session.execute(update(OutboxEvent).where(OutboxEvent.status == "CHO", OutboxEvent.attempts >= MAX_ATTEMPTS)
                    .values(status="BO"))
    rows = session.scalars(select(OutboxEvent).where(OutboxEvent.status == "CHO").order_by(OutboxEvent.id)
                           .limit(limit)).all()
    codes = dict(session.execute(select(Client.id, Client.code)
                                 .where(Client.id.in_({r.client_id for r in rows if r.client_id}))).all())
    for r in rows:
        r.attempts += 1
    session.commit()
    if not rows:
        return {"co_tin": False, "tin": "", "ma": []}
    lines = [_line(r, f"{codes[r.client_id]}: " if r.client_id in codes else "", base) for r in rows]
    head = ("Marketing: cập nhật hệ thống" if all(r.topic == "HE_THONG" for r in rows)
            else "Marketing: có bình luận Facebook cần anh trả lời" if all(r.topic == "FB_BINH_LUAN" for r in rows)
            else "Marketing: có tin nhắn Messenger cần anh duyệt" if all(r.topic == "FB_TIN_NHAN" for r in rows)
            else "Marketing: ảnh sản phẩm cần anh chọn mã hàng" if all(r.topic == "SP_CHON_MA" for r in rows)
            else "Marketing: sản phẩm từ ảnh cần anh xem" if all(r.topic == "SP_CAN_XEM" for r in rows)
            else "Marketing: bộ ảnh sản phẩm đã lên web" if all(r.topic == "SP_BO_ANH" for r in rows)
            else "Marketing: AI đã tự đối chiếu thông số (có dòng sửa / bỏ)" if all(r.topic == "SP_THONG_SO" for r in rows)
            else "Marketing: kết quả quét SEO kỹ thuật tuần này" if all(r.topic == "SEO_KT" for r in rows)
            else "Marketing: đánh giá Google" if all(r.topic in ("DANH_GIA", "GOOGLE_LOI") for r in rows)
            else "Marketing: kênh Email" if all(r.topic == "EMAIL" for r in rows)
            else "Marketing: máy AI cần anh xem")
    tail = [f"Mở app: {base}/"] if base else []
    return {"co_tin": True, "tin": "\n".join([head] + lines + tail)[:1900], "ma": [r.id for r in rows]}


def ack(session: Session, ids: list[int]) -> int:
    if not ids:
        return 0
    n = session.execute(update(OutboxEvent).where(OutboxEvent.id.in_(ids), OutboxEvent.status == "CHO")
                        .values(status="DA_GUI", sent_at=datetime.now(timezone.utc))).rowcount
    session.commit()
    return n
