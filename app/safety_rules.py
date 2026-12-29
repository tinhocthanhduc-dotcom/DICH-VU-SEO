"""Bộ luật an toàn dùng chung (Marketing 2.0 Đợt 2, 29/12/2026): MỘT chỗ cho các luật chữ quyết định bài có được máy tự
đăng hay phải chờ người, trước đây lặp ở autopublish_policy, content, stuck_fix, zalo_article.

Luật (anh Tuấn chốt, xem ghi chú từng dòng):
- DIEN_GIA  chỗ trống "[điền giá]" AI để lại khi chưa có giá thật (11/12/2026): máy tự sửa trước (stuck_fix).
- GIA       giá tiền: số + đơn vị tiền, hoặc "giá bán / giá chỉ / giá từ / giá:" ngay sau là con số.
- GIA_OA    giá viết kiểu khác mà chỉ bài Zalo OA cấm hẳn (1.200.000₫, 1tr5, Phí nạp mực 80.000; việc #9, 15/12/2026).
- BAO_HANH  có chữ "bảo hành": câu chung chung máy tự bỏ trước (stuck_fix), bài chủ đề bảo hành chờ anh.
- THONG_SO  số + đơn vị đo (trang, ppm, dpi...). Chữ "thông số" đứng một mình không tính (09/12/2026).

Mọi chỗ khác chỉ gọi module này, không tự viết lại biểu thức. `findings()` trả luật kèm ĐÚNG CÂU bị bắt để thẻ việc ghi
rõ câu nào, người duyệt khỏi phải dò cả bài. Bộ câu mẫu thử: tests/test_luat_an_toan.py (thêm luật thì thêm câu mẫu).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Giá: số + đơn vị tiền. "k" chỉ tính khi là số nguyên từ 2 chữ số (50k, 250k): "2.6k" là số trang mực in, không phải giá.
MONEY = re.compile(r"\d[\d.,]*\s*(đ\b|đồng|vnđ|vnd|nghìn|ngàn|triệu)|(?<![\d.,])\d{2,}\s*k\b", re.I)
# "giá từ / giá:" chỉ tính là giá khi ngay sau là con số: "nhận báo giá từ Thành Đức qua Zalo" không phải giá (22/11/2026).
# 27/12/2026: "giá bán / giá chỉ" cũng vậy: "hỏi giá bán hiện tại", "xác nhận giá bán" không phải giá.
PRICE = re.compile(MONEY.pattern + r"|\bgiá\s*(bán|chỉ|từ|:)\s*(là\s*|:\s*)?\d", re.I)
PRICE_GAP = re.compile(r"\[\s*điền giá\s*\]", re.I)
WARRANTY = re.compile(r"bảo\s*hành", re.I)
# Chữ "thông số" đứng một mình (vd. "tem thông số") không còn tính là thông số: chỉ số + đơn vị đo (09/12/2026).
SPEC = re.compile(r"\b\d[\d.,]*\s*(trang|tờ|ppm|dpi|mah|gb|mb|inch|watt|kg|mm|ml|gram|g)\b|\bdpi\b|\bppm\b", re.I)
# Thêm các cách viết giá mà luật chung chưa bắt (việc #9 chỉ cho Zalo OA): 1.200.000₫, Giá 1.500.000, 1tr5, 2,5 tr,
# 350.000 d. Số nghìn có dấu chấm/phẩy (1.200.000) coi là giá; số model máy in (LBP2900, 6030) không có dấu phân cách.
# Số nghìn (1.000, 20.000) theo sau là đơn vị đếm thì không phải giá; số từ 1.000.000 trở lên luôn coi là giá.
_UNIT = r"(?!\s*(?:trang|bản|tờ|lượt|người|khách|doanh nghiệp|công ty|giờ|km|ml|gam|kg|sản phẩm|mẫu|đơn|%)(?!\w))"
PRICE_OA = re.compile(r"₫"
                      r"|\d\s*(?:tr|triệu)\d*(?!\w)"                                     # 1tr5, 2,5 tr, 2.5 triệu
                      r"|(?<!báo )\bgiá\s*(?:chỉ|từ|bán|thuê|:|là|còn)?\s*\d"             # Giá 1.500.000
                      r"|\b(?:phí|thuê|chỉ|còn|giảm|trọn gói|chỉ từ)\s+(?:\w+\s+){0,2}\d{1,3}[.,]\d{3}"  # Phí nạp mực 80.000
                      r"|(?<![\w.,])\d{1,3}(?:[.,]\d{3}){2,}(?![.,]?\d)"                  # 1.200.000 (luôn là giá)
                      r"|(?<![\w.,])\d{1,3}[.,]\d{3}(?![.,]?\d)" + _UNIT                  # 350.000 (trừ 1.000 trang)
                      + r"|(?<![\w.,])\d{1,3}(?:[.,]\d{3})+\s*d\b", re.I)

# Thứ tự = thứ tự ưu tiên khi báo lý do. Chữ lý do giữ nguyên như trước (nhiều chỗ so khớp đúng chữ này).
RULES: tuple[tuple[str, str, re.Pattern], ...] = (
    ("DIEN_GIA", "còn chỗ trống [điền giá]", PRICE_GAP),
    ("GIA", "có giá tiền", PRICE),
    ("BAO_HANH", "có nội dung bảo hành", WARRANTY),
    ("THONG_SO", "có thông số sản phẩm", SPEC),
)
OA_RULE = ("GIA_OA", "bài Zalo OA có giá", PRICE_OA)
LABELS = {code: label for code, label, _ in RULES + (OA_RULE,)}
QUOTE_MAX = 160
_END = re.compile(r"[.!?…\n]")
_MARKUP = re.compile(r"[*_`#>|]+")


@dataclass(frozen=True)
class Finding:
    rule: str      # mã luật: DIEN_GIA, GIA, GIA_OA, BAO_HANH, THONG_SO
    label: str     # lý do bằng chữ (như never_reason vẫn trả)
    hit: str       # đúng cụm chữ bị bắt
    quote: str     # cả câu chứa cụm đó, đã bỏ ký hiệu markdown, tối đa QUOTE_MAX ký tự


def sentence(text: str, start: int, end: int) -> str:
    """Câu chứa đoạn [start, end) của text: cắt ở dấu chấm câu / xuống dòng gần nhất hai bên. Dấu chấm giữa hai chữ số
    (1.200.000, 2.6k) không phải hết câu."""
    def stop(i: int) -> bool:
        if not _END.match(text[i]):
            return False
        return not (text[i] == "." and 0 < i < len(text) - 1 and text[i - 1].isdigit() and text[i + 1].isdigit())
    a = start
    while a > 0 and not stop(a - 1):
        a -= 1
    b = end
    while b < len(text) and not stop(b):
        b += 1
    s = " ".join(_MARKUP.sub(" ", text[a:b + 1]).split()).strip(" -•")
    if len(s) <= QUOTE_MAX:
        return s
    hit = " ".join(text[start:end].split())
    k = max(0, s.find(hit) - (QUOTE_MAX - len(hit)) // 2)
    return ("…" if k else "") + s[k:k + QUOTE_MAX].strip() + "…"


def findings(text: str, oa: bool = False, rules: tuple[str, ...] | None = None) -> list[Finding]:
    """Mỗi luật bị dính một dòng (chỗ dính đầu tiên), theo thứ tự ưu tiên. oa=True: thêm luật giá riêng của Zalo OA.
    rules: chỉ xét các mã này."""
    text = text or ""
    out = []
    for code, label, rx in RULES + ((OA_RULE,) if oa else ()):
        if rules is not None and code not in rules:
            continue
        m = rx.search(text)
        if m:
            out.append(Finding(code, label, " ".join(m.group(0).split()), sentence(text, m.start(), m.end())))
    return out


def first(text: str, oa: bool = False, rules: tuple[str, ...] | None = None) -> Finding | None:
    got = findings(text, oa, rules)
    return got[0] if got else None


def has_price(text: str, oa: bool = False) -> bool:
    """Bài có giá tiền hoặc chỗ trống [điền giá] (oa=True: tính cả cách viết giá Zalo OA cấm)."""
    return first(text, oa, ("DIEN_GIA", "GIA", "GIA_OA")) is not None
