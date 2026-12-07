"""Xưởng ảnh tự động (Đợt A): máy làm hết phần lặp lại, người chỉ xem và bấm một nút.

Ngay khi tạo phiếu, app (không tốn gì) chọn mẫu và cỡ theo chỗ đăng, tìm ảnh hợp trong Thư viện, ghép thử luôn.
Sau đó giao máy AI trên Z2 (Claude hoặc Codex theo máy mặc định của khách, gói tháng, không tốn API):
- KE_HOACH (mẫu có chữ): soạn chữ trên ảnh, chọn mẫu, chọn ảnh Thư viện hoặc nhờ Codex vẽ, dặn cách vẽ.
- SOAT (ảnh nền do AI vẽ): xem ảnh đã ghép, tìm chữ lạ, máy móc méo, sai chủ đề.
  Không đạt thì tự nhờ vẽ lại, tối đa MAX_TRIES lượt; vẫn hỏng thì để người quyết.
Việc chữ không bao giờ tự duyệt hay đưa lên web: người vẫn bấm duyệt (khách nội bộ chỉ cần một nút).
"""
import base64
import io
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .clients import plain
from .errors import BusinessError
from .images import NO_TEXT, RETIRED, TEMPLATES, _clean, _load, check_text, size_dims, size_name
from .models import MEDIA_PURPOSES, BrandProfile, ImageJob, MediaAsset, MediaProject, User

MAX_TRIES = 2         # máy tự vẽ lại tối đa chừng này lượt (khi AI soát thấy lỗi hoặc Codex vẽ hỏng), quá thì báo người
STUCK_MINUTES = 20    # việc chữ đang chạy quá lâu (máy chết giữa chừng) thì đưa lại hàng chờ
TEXT_TEMPLATES = [t for t in TEMPLATES if t not in NO_TEXT and t not in RETIRED
                  and t not in ("KHUNG_SP", "KET_NOI", "CHON_MUA", "MUC")]  # mẫu bộ ảnh chỉ dùng trong bộ
DRAWABLE = ("MEO", "UU_DAI", "GIU_NGUYEN", "SP_NEN")  # mẫu dùng được ảnh AI vẽ (giống image_jobs.DRAWABLE)
PRODUCT_LOCK = ("SAN_PHAM", "CHI_LOGO", "SP_NEN", "THONG_SO", "KHUNG_SP")    # ảnh 1 là sản phẩm thật: AI không vẽ, không thay bằng ảnh món khác
# Ảnh sản phẩm đi chỗ đăng nào thì dùng mẫu nào: khổ dài (banner, bìa, story, YouTube) đặt sản phẩm lên nền AI.
PRODUCT_TEMPLATE = {"SAN_PHAM": "GIU_NGUYEN", "BANNER": "SAN_PHAM", "BIA": "SAN_PHAM", "STORY": "SAN_PHAM",
                    "YOUTUBE": "SAN_PHAM"}
AI_TASKS = {"KE_HOACH": "soạn chữ và chọn ảnh", "SOAT": "soát ảnh", "CHON_MUA": "soạn chữ tư vấn chọn mua",
            "KIEM_TS": "đối chiếu thông số"}  # KIEM_TS: app/spec_confirm.py (AI tự tick Đã xác nhận, 07/12/2026)
# Chỗ đăng → mẫu nên dùng (khi nguồn là sản phẩm thì ưu tiên mẫu Sản phẩm cho ảnh mạng xã hội).
PURPOSE_TEMPLATE = {"FACEBOOK": "MEO", "WEB": "MEO", "SAN_PHAM": "GIU_NGUYEN", "BANNER": "MEO", "STORY": "MEO",
                    "BIA": "MEO", "GOOGLE": "MEO", "YOUTUBE": "MEO", "TAT_CA": "MEO"}
# Mẫu AI được chọn cho từng chỗ đăng (ảnh web sản phẩm thì không in chữ).
PURPOSE_CHOICES = {"SAN_PHAM": ["GIU_NGUYEN", "SAN_PHAM"]}
_STOP = set("cho các của và với tại trong một những được này khi không có là thì đã để bạn anh chị em nên làm "
            "cách bao nhiêu giá rẻ uy tín tốt nhất mới hay".split())


def _now():
    return datetime.now(timezone.utc)


def _log(p: MediaProject, actor: str, action: str, note: str = "") -> None:
    from .studio import _log as log
    log(p, actor, action, note)


def _is_offer(title: str) -> bool:
    low = (title or "").lower()
    return "ưu đãi" in low or "khuyến mãi" in low or "giảm giá" in low


def default_template(source_type: str, title: str, purpose: str) -> str:
    if _is_offer(title):
        return "MEO"  # mẫu Ưu đãi đã bỏ: dùng mẫu Mẹo / bài viết, nhãn "Ưu đãi"
    if source_type == "SAN_PHAM":
        return PRODUCT_TEMPLATE.get(purpose, "SAN_PHAM")
    return PURPOSE_TEMPLATE.get(purpose, "MEO")


def apply_purpose(p: MediaProject, purpose: str) -> None:
    """Đổi chỗ đăng: cỡ và mẫu theo gợi ý của chỗ đó (người vẫn chỉnh lại được)."""
    if purpose not in MEDIA_PURPOSES:
        raise BusinessError("BAD_PURPOSE", "Chọn chỗ đăng ảnh.")
    p.purpose = purpose
    p.sizes = list(MEDIA_PURPOSES[purpose][1])
    p.template = default_template(p.source_type, p.source_title, purpose)
    p.tag = "Ưu đãi" if _is_offer(p.source_title) and p.template not in NO_TEXT else TEMPLATES[p.template][3]


# ---------- Tìm ảnh hợp trong Thư viện (không tốn gì) ----------

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", plain(text or "")) if len(w) >= 3 and w not in _STOP}


def candidates(session: Session, p: MediaProject, limit: int = 12) -> list[tuple[int, MediaAsset]]:
    """Tư liệu gốc của khách xếp theo độ hợp với chủ đề phiếu (số từ trùng giữa chủ đề và câu mô tả, nhãn ảnh)."""
    want = _words(f"{p.source_title} {p.headline}")
    rows = session.scalars(select(MediaAsset).where(MediaAsset.client_id == p.client_id, MediaAsset.kind == "GOC",
                                                    MediaAsset.status == "READY")
                           .order_by(MediaAsset.id.desc()).limit(300)).all()
    scored = [(len(want & _words(" ".join([a.headline, a.description, *(a.tags or [])]))), a) for a in rows]
    from .media_tagging import postable
    scored = [x for x in scored if x[0] > 0 and x[1].file != p.photo1 and postable(x[1])]
    scored.sort(key=lambda x: (-x[0], -x[1].id))
    return scored[:limit]


def pick_photo(session: Session, p: MediaProject) -> MediaAsset | None:
    """Ảnh thật trong Thư viện trùng ít nhất 2 từ khóa với chủ đề: dùng luôn, khỏi nhờ AI vẽ."""
    best = candidates(session, p, 1)
    return best[0][1] if best and best[0][0] >= 2 else None


# ---------- Giao việc ----------

def queue_ai(p: MediaProject, task: str) -> None:
    p.ai_task, p.ai_status, p.ai_error, p.ai_changed_at = task, "QUEUED", "", func.now()


def queue_draw(p: MediaProject, actor: str, note: str = "") -> ImageJob | None:
    """Nhờ Codex vẽ ảnh nền (không commit). Đang có việc vẽ thì thôi."""
    if p.template not in DRAWABLE or any(j.status in ("QUEUED", "RUNNING") for j in p.image_jobs):
        return None
    for j in [j for j in p.image_jobs if j.status == "FAILED"]:
        p.image_jobs.remove(j)
    job = ImageJob(template=p.template, sizes=list(p.sizes), headline=p.headline, subline=p.subline, tag=p.tag,
                   show_phone=p.show_phone, note=" ".join((note or "").split())[:300], status="QUEUED",
                   changed_at=func.now(), created_by=actor)
    p.image_jobs.append(job)
    _log(p, actor, "Nhờ Codex vẽ ảnh nền", job.note)
    return job


def _try_render(session: Session, p: MediaProject, actor: str) -> bool:
    from .studio import render_preview
    need = TEMPLATES[p.template][2]
    if need >= 1 and not p.photo1 or need >= 2 and not p.photo2:
        return False
    try:
        with session.begin_nested():
            render_preview(session, p, actor)
        return True
    except BusinessError as e:
        _log(p, actor, "Chưa ghép thử được", e.message)
        return False


def autoplan(session: Session, p: MediaProject, actor: str = "Máy") -> None:
    """Gọi ngay sau khi tạo phiếu (phiếu đã add vào session). Không commit.

    Chọn ảnh Thư viện nếu hợp, ghép thử ngay để có ảnh xem; mẫu có chữ thì giao AI soạn chữ (và quyết định vẽ hay
    không); mẫu không chữ mà chưa có ảnh thì nhờ Codex vẽ luôn.
    """
    session.flush()
    # Sản phẩm cụ thể thì không lấy ảnh của món khác trong Thư viện (giữ đúng hàng thật).
    if not p.photo1 and TEMPLATES[p.template][2] <= 1 and p.source_type != "SAN_PHAM" \
            and p.template not in PRODUCT_LOCK:
        hit = pick_photo(session, p)
        if hit is not None:
            p.photo1 = hit.file
            _log(p, "Máy", f"Chọn ảnh #{hit.id} trong Thư viện", (hit.description or hit.headline)[:200])
    if p.template in TEXT_TEMPLATES:
        queue_ai(p, "KE_HOACH")
        _log(p, "Máy", "Giao AI trên Z2 soạn chữ và chọn ảnh")
    if p.template == "SP_NEN":
        if p.photo1 and not p.background:  # có ảnh sản phẩm thật: nhờ vẽ nền luôn, khỏi đợi AI soạn chữ
            queue_draw(p, "Máy")
    elif p.template not in TEXT_TEMPLATES and not p.photo1 and p.template in DRAWABLE:
        queue_draw(p, "Máy")
    _try_render(session, p, "Máy")


# ---------- Máy AI trên Z2 hỏi việc chữ ----------

def writer_of(p: MediaProject) -> str:
    if p.ai_task == "CHON_MUA":  # chữ ảnh 04 của bộ ảnh sản phẩm: luôn để Codex trên Z2 soạn (anh Tuấn 12/11/2026)
        return "codex"
    return (p.client.ai_writer or "CODEX").lower()


def _brand_lines(p: MediaProject) -> list[str]:
    brand = p.client.brand or BrandProfile()
    out = [f"Doanh nghiệp: {p.client.name}" + (f" ({p.client.industry})" if p.client.industry else "")
           + (f", khu vực {', '.join(brand.areas)}" if brand.areas else "") + "."]
    if brand.selling_points:
        out.append("Điểm mạnh nên nhắc: " + " ".join(brand.selling_points.split())[:400])
    if brand.forbidden:
        out.append("ĐIỀU CẤM (không được ghi): " + " ".join(brand.forbidden.split())[:300])
    return out


def plan_prompt(session: Session, p: MediaProject) -> str:
    from .image_jobs import _outline
    choices = PURPOSE_CHOICES.get(p.purpose, TEXT_TEMPLATES)
    if p.template not in choices:
        choices = [p.template] + choices
    lib = candidates(session, p)
    parts = [
        "Bạn là người thiết kế ảnh quảng cáo. Lên phương án cho MỘT ảnh, trả về đúng một khối JSON, không giải thích.",
        *_brand_lines(p),
        f"Chủ đề / sản phẩm: {p.source_title}",
        f"Ảnh dùng cho: {MEDIA_PURPOSES.get(p.purpose, ('',))[0]}, cỡ: {', '.join(size_name(s) for s in p.sizes)}.",
    ]
    outline = _outline(p.source_text)
    if outline:
        parts.append("Nội dung nguồn:\n" + outline)
    parts.append("Mẫu được chọn (mã: mô tả):\n" + "\n".join(f"- {t}: {TEMPLATES[t][0]}, {TEMPLATES[t][1]}"
                                                             for t in choices))
    if p.photo1:
        parts.append("Phiếu đang có sẵn một ảnh gốc (ghi \"giu\" để giữ).")
    if lib:
        parts.append("Ảnh chụp thật trong Thư viện của khách (mã: mô tả). Ưu tiên ảnh thật nếu hợp chủ đề:\n"
                     + "\n".join(f"- {a.id}: {(a.description or a.headline)[:150]}" for _, a in lib))
    parts += [
        "Quy tắc: chữ tiếng Việt có dấu, chữ lớn tối đa 60 ký tự, đọc rõ trên điện thoại, nói đúng lợi ích cho khách;"
        " chữ nhỏ tối đa 90 ký tự hoặc để trống; nhãn tối đa 20 ký tự hoặc để trống. Không ghi giá tiền, không hứa"
        " \"... phút\", không bịa ưu đãi không có trong nguồn.",
        "Bài kỹ thuật cụ thể (thay linh kiện, sửa lỗi, mã máy) thì ưu tiên ảnh chụp thật; chỉ cho AI vẽ cảnh chung"
        " (văn phòng, người dùng máy, cửa hàng). Sản phẩm cụ thể thì KHÔNG vẽ sản phẩm: dùng mẫu SAN_PHAM (nền trắng)"
        " hoặc THONG_SO.",
        'Mẫu JSON: {"mau": "MEO", "chu_lon": "...", "chu_nho": "...", "nhan": "...", '
        '"anh": "giu" hoặc "ve" hoặc mã ảnh Thư viện, "mo_ta_ve": "nếu anh = ve: tả cảnh cần vẽ, 1-2 câu"}',
    ]
    return "\n".join(parts)


def _preview_b64(p: MediaProject, max_side: int = 1024) -> str:
    from .studio import previews
    shots = previews(p)
    im = _load(shots[0].file) if shots else None
    if im is None:
        return ""
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def qc_prompt(p: MediaProject, file_name: str) -> str:
    text = "" if p.template in NO_TEXT else f" Chữ do máy chèn (đúng chính tả, không tính là lỗi): \"{p.headline}\"."
    return "\n".join([
        "Bạn là người kiểm định ảnh quảng cáo. Xem kỹ file ảnh trong thư mục hiện tại rồi chấm đạt / không đạt.",
        f"File ảnh: {file_name}",
        f"Ảnh của {p.client.name}, dùng cho {MEDIA_PURPOSES.get(p.purpose, ('',))[0]}, chủ đề: {p.source_title}.{text}",
        "Không đạt nếu có một trong các lỗi: chữ, số, logo hay watermark lạ do AI vẽ ra (ngoài chữ máy chèn và logo"
        " góc ảnh); máy in, linh kiện, đồ vật hoặc người bị méo, thừa thiếu bộ phận, sai hình dạng; cảnh không hợp chủ"
        " đề; chữ máy chèn bị che hoặc khó đọc."
        + (" Sản phẩm ghép vào là ảnh chụp thật: không đạt nếu sản phẩm bị cắt cụt, còn sót nền cũ quanh viền,"
           " lơ lửng sai phối cảnh, hoặc nền AI có vẽ thêm máy in / hộp mực khác." if p.template in PRODUCT_LOCK else ""),
        'Trả về đúng một dòng JSON: {"dat": true hoặc false, "loi": "lỗi thấy được, ngắn gọn, để trống nếu đạt",'
        ' "dan_ve_lai": "dặn AI vẽ lại thế nào để tránh lỗi"}',
    ])


def take(session: Session, may: str, limit: int = 2) -> list[dict]:
    """Máy trên Z2 hỏi việc chữ của Xưởng ảnh: chỉ nhận việc của khách dùng đúng máy này."""
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    stuck = _now() - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(MediaProject).where(MediaProject.ai_status == "RUNNING",
                                               MediaProject.ai_changed_at < stuck).values(ai_status="QUEUED"))
    rows = session.scalars(select(MediaProject).where(MediaProject.ai_status == "QUEUED")
                           .order_by(MediaProject.ai_changed_at, MediaProject.id)
                           .with_for_update(skip_locked=True).limit(50)).all()
    from .studio import EDITABLE
    from . import ai_gate
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for p in rows:
        if writer_of(p) != may or p.client_id in blocked:
            continue
        if p.status not in EDITABLE:  # đã duyệt trong lúc chờ: thôi
            p.ai_task = p.ai_status = ""
            continue
        job = {"id": p.id, "loai": p.ai_task, "ten": f"{p.client.code} · Xưởng ảnh · {p.source_title}"}
        if p.ai_task == "SOAT":
            pic = _preview_b64(p)
            if not pic:
                p.ai_task = p.ai_status = ""
                continue
            job.update(anh_base64=pic, ten_file=f"soat-{p.id}.jpg", lenh=qc_prompt(p, f"soat-{p.id}.jpg"))
        elif p.ai_task == "KIEM_TS":
            from . import spec_confirm
            try:
                job["lenh"] = spec_confirm.prompt(session, p)
            except BusinessError:
                p.ai_task = p.ai_status = ""  # không còn dòng chờ (người đã tick, hoặc luật đã xử lý)
                continue
        elif p.ai_task == "CHON_MUA":
            from .product_sets import choose_prompt
            try:
                job["lenh"] = choose_prompt(session, p)
            except BusinessError as e:
                p.ai_status, p.ai_error = "FAILED", e.message
                continue
        else:
            job["lenh"] = plan_prompt(session, p)
        if not ai_gate.admit(session, p.client, "CHU_ANH", p.id):
            blocked.add(p.client_id)
            continue
        p.ai_status, p.ai_changed_at = "RUNNING", func.now()
        out.append(job)
        if len(out) >= limit:
            break
    session.commit()
    return out


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", flags=re.S)
    if not m:
        raise BusinessError("BAD_ANSWER", "câu trả lời không có JSON")
    try:
        data = json.loads(m.group(0))
    except ValueError:
        raise BusinessError("BAD_ANSWER", "JSON sai cú pháp")
    if not isinstance(data, dict):
        raise BusinessError("BAD_ANSWER", "JSON không đúng mẫu")
    return data


def _running(session: Session, project_id: int) -> MediaProject:
    p = session.get(MediaProject, project_id)
    if p is None or p.ai_status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Phiếu này không còn chờ máy (đã hủy hoặc đã có người sửa).", status=409)
    return p


def _actor(p: MediaProject) -> str:
    return "Claude (Z2)" if writer_of(p) == "claude" else "Codex (Z2)"


def submit(session: Session, project_id: int, answer: str) -> dict:
    p = _running(session, project_id)
    task, actor = p.ai_task, _actor(p)
    try:
        data = _json(answer)
        if task == "CHON_MUA":
            from .product_sets import apply_choose
            result = apply_choose(session, p, data, actor)
        elif task == "KIEM_TS":
            from .spec_confirm import apply_answer
            result = apply_answer(session, p, data, actor)
        else:
            result = apply_plan(session, p, data, actor) if task == "KE_HOACH" else apply_qc(session, p, data, actor)
    except BusinessError as e:
        session.rollback()
        p = session.get(MediaProject, project_id)
        p.ai_status, p.ai_error = "FAILED", f"Kết quả {actor} không dùng được: {e.message}"[:500]
        _log(p, actor, f"Không {AI_TASKS.get(task, 'làm')} được", p.ai_error)
        if task == "KIEM_TS":  # không chờ người: máy đối chiếu thẳng với web
            from .spec_confirm import after_fail
            after_fail(session, p, e.message)
        session.commit()
        raise BusinessError(e.code, e.message, status=422)
    session.commit()
    return result


def fail(session: Session, project_id: int, reason: str) -> None:
    p = _running(session, project_id)
    p.ai_status, p.ai_error = "FAILED", (reason or "Máy không làm được.")[:500]
    _log(p, _actor(p), f"Không {AI_TASKS.get(p.ai_task, 'làm')} được", p.ai_error)
    if p.ai_task == "KIEM_TS":  # không chờ người: máy đối chiếu thẳng với web
        from .spec_confirm import after_fail
        after_fail(session, p, p.ai_error)
    session.commit()


def apply_plan(session: Session, p: MediaProject, data: dict, actor: str) -> dict:
    from .studio import EDITABLE, _drop_previews
    p.ai_task = p.ai_status = p.ai_error = ""
    if p.status not in EDITABLE:
        return {"ok": True, "bo_qua": "phiếu đã gửi duyệt"}
    if p.status == "TEAM_OK":  # đổi chữ sau khi nhóm duyệt thì phải duyệt lại
        p.status = "DRAFT"
    choices = PURPOSE_CHOICES.get(p.purpose, TEXT_TEMPLATES)
    template = str(data.get("mau", "")).strip().upper()
    if template in TEMPLATES and (template in choices or template == p.template) and not p.set_slot \
            and (template not in RETIRED or template == p.template):
        p.template = template
    if p.template not in NO_TEXT:
        headline = _clean(str(data.get("chu_lon", "")), 120)
        subline, tag = _clean(str(data.get("chu_nho", "")), 200), _clean(str(data.get("nhan", "")), 30)
        if headline:
            try:
                check_text(p, headline, subline, tag)
                p.headline, p.subline, p.tag = headline, subline, tag
            except BusinessError as e:  # AI lỡ ghi giá / hứa phút: giữ chữ cũ, ghi lại cho người biết
                _log(p, actor, "Bỏ chữ AI soạn vì vi phạm điều khách cấm", e.message)
    pick = str(data.get("anh", "giu")).strip().lower()
    drew = None
    if pick.isdigit():
        a = session.get(MediaAsset, int(pick))
        if a is not None and a.client_id == p.client_id and a.kind == "GOC" and a.status == "READY" \
                and not (p.source_type == "SAN_PHAM" and p.photo1):  # khóa sản phẩm: không đổi sang ảnh món khác
            p.photo1 = a.file
    elif pick == "ve" and p.template in DRAWABLE:
        if p.template not in ("GIU_NGUYEN", "SP_NEN"):  # SP_NEN: chỉ vẽ nền, giữ ảnh sản phẩm thật
            p.photo1 = ""
        drew = queue_draw(p, actor, str(data.get("mo_ta_ve", "")))
    _drop_previews(session, p)
    _log(p, actor, "Soạn chữ, chọn mẫu và ảnh", f"{TEMPLATES[p.template][0]}: {p.headline}")
    rendered = _try_render(session, p, actor)
    return {"ok": True, "ghep_thu": rendered, "nho_ve": drew is not None}


def apply_qc(session: Session, p: MediaProject, data: dict, actor: str) -> dict:
    from .studio import EDITABLE, _drop_previews
    p.ai_task = p.ai_status = p.ai_error = ""
    ok = data.get("dat") in (True, "true", "True", 1, "1")
    note = _clean(str(data.get("loi", "")), 400)
    p.qc = {"ok": ok, "note": "" if ok else (note or "AI thấy ảnh chưa đạt"), "at": _now().isoformat(timespec="seconds"),
            "by": actor, "tries": p.ai_tries}
    if ok:
        _log(p, actor, "Soát ảnh: đạt")
        return {"ok": True, "dat": True}
    _log(p, actor, "Soát ảnh: chưa đạt", p.qc["note"])
    if p.status in EDITABLE and p.status == "DRAFT" and p.ai_tries < MAX_TRIES and p.template in DRAWABLE:
        p.ai_tries += 1
        hint = _clean(str(data.get("dan_ve_lai", "")), 200)
        _drop_previews(session, p)
        queue_draw(p, "Máy", f"Lần trước bị lỗi: {p.qc['note'][:150]}. {hint}".strip())
        _log(p, "Máy", f"Tự nhờ vẽ lại (lượt {p.ai_tries}/{MAX_TRIES})")
        return {"ok": True, "dat": False, "ve_lai": True}
    return {"ok": True, "dat": False, "ve_lai": False}


def after_draw(p: MediaProject) -> None:
    """Codex vẽ xong và đã ghép thử: giao AI soát ảnh (không chặn người duyệt)."""
    p.qc = {}
    queue_ai(p, "SOAT")


def retry_failed_draw(p: MediaProject, job: ImageJob) -> bool:
    """Codex vẽ hỏng: còn lượt thì tự đưa lại hàng chờ thay vì báo lỗi."""
    if p.status != "DRAFT" or p.ai_tries >= MAX_TRIES:
        return False
    p.ai_tries += 1
    job.status, job.changed_at = "QUEUED", func.now()
    _log(p, "Máy", f"Codex vẽ hỏng, tự thử lại (lượt {p.ai_tries}/{MAX_TRIES})", (job.error or "")[:200])
    job.error = ""
    return True


def ask_again(session: Session, user: User, project_id: int, note: str = "", draw: bool = False) -> MediaProject:
    """Nút "AI làm lại": soạn lại chữ và chọn ảnh (mẫu có chữ), hoặc vẽ lại ảnh nền (draw), có thể dặn thêm."""
    from .studio import _drop_previews, _need_editable, get_project
    p = get_project(session, user, project_id)
    _need_editable(p)
    note = " ".join((note or "").split())[:300]
    if not draw and p.template in TEXT_TEMPLATES:
        if p.ai_status in ("QUEUED", "RUNNING"):
            raise BusinessError("ALREADY_QUEUED", "AI đang làm phiếu này rồi, đợi xong đã.")
        queue_ai(p, "KE_HOACH")
        if note:
            p.source_text = (f"Người duyệt dặn: {note}\n\n" + (p.source_text or ""))[:5000]
        _log(p, user.full_name, "Nhờ AI soạn lại chữ và chọn ảnh", note)
    elif p.template in DRAWABLE:
        if any(j.status in ("QUEUED", "RUNNING") for j in p.image_jobs):
            raise BusinessError("ALREADY_QUEUED", "Phiếu đang chờ AI vẽ rồi.")
        from .studio import queue_size, QUEUE_MAX
        if queue_size(session) >= QUEUE_MAX:
            raise BusinessError("QUEUE_FULL", f"Hàng chờ AI vẽ đang đầy ({QUEUE_MAX} việc), đợi bớt rồi bấm lại.")
        if p.status == "TEAM_OK":
            p.status = "DRAFT"
        _drop_previews(session, p)
        p.qc = {}
        queue_draw(p, user.full_name, note)
    else:
        raise BusinessError("NOT_DRAWABLE", f"Mẫu \"{TEMPLATES[p.template][0]}\" dùng ảnh chụp thật: đổi ảnh hoặc đổi mẫu.")
    session.commit()
    return p


def cancel_ai(session: Session, user: User, project_id: int) -> MediaProject:
    from .studio import get_project
    p = get_project(session, user, project_id)
    if p.ai_status:
        _log(p, user.full_name, f"Hủy việc AI {AI_TASKS.get(p.ai_task, '')}".strip())
        p.ai_task = p.ai_status = p.ai_error = ""
        session.commit()
    return p


def busy(p: MediaProject) -> str:
    """Máy đang làm gì trên phiếu (để trang tự tải lại và hiện tiến độ), rỗng là xong."""
    from .cutout import state
    if p.template in PRODUCT_LOCK and p.photo1 and state(p.photo1) == "pending":
        return "Máy đang tách nền ảnh sản phẩm"
    if any(j.status == "RUNNING" for j in p.image_jobs):
        return "Codex đang vẽ ảnh nền"
    if any(j.status == "QUEUED" for j in p.image_jobs):
        return "Chờ Codex vẽ ảnh nền"
    if p.ai_status in ("QUEUED", "RUNNING"):
        who = "Claude" if writer_of(p) == "claude" else "Codex"
        return f"{who} đang {AI_TASKS.get(p.ai_task, 'làm')}" if p.ai_status == "RUNNING" else \
            f"Chờ {who} {AI_TASKS.get(p.ai_task, 'làm')}"
    return ""


# ---------- Khách nội bộ: một nút duyệt và đưa lên web ----------

def approve_publish(session: Session, user: User, project_id: int, http=None) -> MediaProject:
    """Khách nội bộ: Nhóm duyệt + ghi nhận khách duyệt + đưa lên web (nếu phiếu thay/thêm ảnh trên web) một lần bấm."""
    from .studio import _finish, get_project, ready_to_send, replace_on_web
    p = get_project(session, user, project_id)
    from . import permissions
    permissions.require_approve(session, user, f"media:{p.id}")
    if p.client.package != "NOI_BO":
        raise BusinessError("NOT_INTERNAL", "Duyệt một lần chỉ dành cho khách nội bộ. Khách ngoài: Nhóm duyệt rồi gửi link.")
    if p.status not in ("DRAFT", "TEAM_OK", "CHANGES"):
        raise BusinessError("BAD_STEP", "Phiếu đã duyệt rồi.")
    if busy(p) and not ready_to_send(p):
        raise BusinessError("BUSY", "Máy đang làm ảnh, đợi ghép xong rồi duyệt.")
    if not ready_to_send(p):
        raise BusinessError("NO_PREVIEW", "Chưa có ảnh ghép thử đủ các cỡ.")
    p.ai_task = p.ai_status = ""
    for j in [j for j in p.image_jobs if j.status != "RUNNING"]:
        p.image_jobs.remove(j)
    _finish(p, user.full_name, "Duyệt một lần (khách nội bộ), ảnh vào thư viện")
    session.commit()
    if p.target_kind and not p.replaced:
        try:
            replace_on_web(session, user, p.id, http)
        except BusinessError as e:
            session.rollback()
            raise BusinessError("WEB_FAILED", f"Đã duyệt, ảnh đã vào Thư viện, nhưng chưa đưa lên web được: {e.message} "
                                              "Bấm \"Đưa ảnh lên web\" để thử lại.")
    return p


def waiting_review(session: Session, owner: User) -> list[MediaProject]:
    """Phiếu ảnh máy đã làm xong, chờ người duyệt (cho tin nhắn Zalo n8n)."""
    from .studio import list_projects, ready_to_send
    return [p for p in list_projects(session, owner, None, "DRAFT") if ready_to_send(p) and not busy(p)]


def checks_for(p: MediaProject) -> list[tuple[str, str]]:
    """Máy kiểm theo đúng mẫu: không hỏi logo / hotline với mẫu không có chúng."""
    from .studio import MIN_PHOTO, previews
    out: list[tuple[str, str]] = []
    brand = p.client.brand or BrandProfile()
    done = {a.size for a in previews(p)}
    if not done:
        out.append(("warn", "Chưa có ảnh ghép thử"))
    elif set(p.sizes) - done:
        out.append(("warn", "Thiếu ảnh ghép của cỡ: " + ", ".join(size_name(s) for s in p.sizes if s not in done)))
    else:
        out.append(("ok", f"Đủ {len(done)} cỡ: " + ", ".join(size_name(s) for s in p.sizes)))
    has_text = p.template not in NO_TEXT
    if has_text:
        out.append(("ok", "Có màu thương hiệu") if brand.colors else
                   ("warn", "Khách chưa có màu thương hiệu, đang dùng màu mặc định"))
    if p.template != "GIU_NGUYEN":
        out.append(("ok", "Có logo") if brand.logo_file else ("warn", "Khách chưa có logo, ảnh chỉ ghi tên"))
    if has_text and p.show_phone:
        out.append(("ok", f"Hotline {p.client.phone}") if p.client.phone else
                   ("warn", "Bật hotline nhưng khách chưa có số điện thoại"))
    if has_text and len(p.headline) > 70:
        out.append(("warn", f"Chữ lớn dài {len(p.headline)} ký tự, nên dưới 70 để đọc rõ trên điện thoại"))
    for slot in ("photo1", "photo2") if TEMPLATES[p.template][2] >= 2 else ("photo1",):
        im = _load(getattr(p, slot))
        if im is not None and min(im.size) < MIN_PHOTO:
            out.append(("warn", f"Ảnh gốc nhỏ ({im.size[0]}×{im.size[1]}), ảnh ghép có thể bị mờ"))
        if im is not None:
            for s in p.sizes:
                dims = size_dims(s)
                if dims and max(dims[0] / im.size[0], dims[1] / im.size[1]) > 1.6:
                    out.append(("warn", f"Ảnh gốc nhỏ hơn nhiều so với cỡ {size_name(s)}, có thể bị mờ"))
                    break
    if p.qc:
        out.append(("ok", f"AI soát ảnh: đạt ({p.qc.get('by', '')})") if p.qc.get("ok") else
                   ("warn", f"AI soát ảnh thấy lỗi: {p.qc.get('note', '')}"))
    if p.ai_status == "FAILED":
        out.append(("warn", f"AI chưa {AI_TASKS.get(p.ai_task, 'làm')} được: {p.ai_error}"))
    return out
