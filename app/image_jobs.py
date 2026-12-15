"""Nhờ Codex trên Z2 vẽ ảnh nền (gói ChatGPT, công cụ image_gen, không tốn API), vẽ xong app tự ghép vào mẫu.

Chỉ Codex vẽ được ảnh (Claude trên Z2 không có công cụ vẽ), nên việc ảnh luôn giao cho Codex dù bài viết bằng máy nào.
Vòng đời việc: Chờ (QUEUED) → Đang vẽ (RUNNING) → xong thì xóa việc và tạo ảnh của bài; lỗi thì Lỗi (FAILED).
Ảnh làm xong vẫn phải duyệt cùng bài như mọi ảnh khác.
"""
import base64
import binascii
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session

from . import diagram, markdown
from .content import EDITABLE, _event, get_item
from .errors import BusinessError
from .images import NO_TEXT, TEMPLATES, _back_to_draft, _make, _validate, save_photo
from .models import BrandProfile, ContentItem, ImageJob, User, WorkerHeartbeat

WORKER = "codex-anh-z2"
STUCK_MINUTES = 30  # đang vẽ quá lâu (Codex chết giữa chừng) thì đưa lại vào hàng chờ
# Mẫu dùng được ảnh nền vẽ: ảnh Sản phẩm và Trước/Sau phải là ảnh chụp thật, không để AI vẽ.
DRAWABLE = ("MEO", "UU_DAI", "GIU_NGUYEN", "SP_NEN")  # SP_NEN: chỉ vẽ nền, sản phẩm là ảnh thật ghép vào
# image_gen từ chối thì dừng ngay, không thử lại (mỗi lần thử tốn hàng chục nghìn token), app tự đổi cách vẽ.
STOP_ON_REFUSAL = ("Nếu image_gen từ chối hoặc báo lỗi: KHÔNG thử lại, KHÔNG đổi mô tả để thử lần nữa; ghi một dòng"
                   " lý do (bắt đầu bằng \"image_gen từ chối:\" nếu bị từ chối) vào file loi.txt rồi dừng.")


# Anh Tuấn 10/12/2026: "ảnh tạo ra đúng kiểu AI". Đề bài tả ảnh chụp điện thoại đời thường thay vì ảnh quảng cáo
# (thay lời dặn 17/11/2026 "văn phòng hiện đại gọn gàng"; vẫn giữ ý cây kiểng nhỏ, không phải lúc nào cũng có người).
PHONE_PHOTO = [
    "Ảnh phải trông như nhân viên chụp nhanh bằng điện thoại ngay tại chỗ: góc máy ngang tầm mắt hoặc hơi chúc xuống,"
    " khung hình hơi lệch tự nhiên, ánh sáng sẵn có trong phòng (đèn trần + cửa sổ), màu trung thực, hơi có hạt"
    " nhiễu, không chỉnh màu.",
    "Bối cảnh thật ở TP.HCM: văn phòng công ty nhỏ, quầy cửa hàng máy in hoặc bàn kỹ thuật; đồ đời thường quanh chủ"
    " thể (giấy, bút, dây cáp, hộp carton, chậu cây nhỏ), hơi bề bộn như một ngày làm việc bình thường.",
    "Tránh mọi dấu hiệu ảnh AI / quảng cáo: không ánh sáng studio, không viền sáng, không xóa phông quá mức, không"
    " bóng loáng hoàn hảo, không đối xứng, không màu rực, không kiểu 3D, tranh vẽ hay CGI, da người không mịn như sáp.",
]


# Anh Tuấn 12/12/2026 (bài 151 vẽ máy in laser đời rất cũ, vỏ ngà ố vàng): ảnh chỉ dùng máy đời mới.
MODERN_DEVICE = ("Máy in, máy photocopy, máy tính trong ảnh phải là đời mới đang bán (khoảng 2020 trở lại): vỏ trắng,"
                 " xám nhạt hoặc đen sạch sẽ, kiểu dáng vuông gọn hiện đại, có bảng điều khiển / màn hình nhỏ."
                 " TUYỆT ĐỐI không vẽ máy đời cũ: vỏ màu ngà ố vàng, nhựa bạc màu, kiểu dáng bo tròn thập niên"
                 " 2000–2010. Bài nói máy in cũ / đã qua sử dụng thì vẫn là máy đời gần đây, còn đẹp, sạch.")
OLD_WORDS = ("đời cũ", "ố vàng", "đời đầu", "máy cổ")


def device_lines(title: str) -> list[str]:
    """Lời dặn thiết bị đời mới; bài nhắc model cụ thể thì vẽ giống model đó."""
    from .product_post import model_codes
    codes = sorted(c for c in model_codes(title) if not c.isdigit())
    out = [MODERN_DEVICE]
    if codes:
        out.append(f"Bài nói tới model {', '.join(codes)}: vẽ máy có hình dáng giống model này (không ghi chữ, logo).")
    return out


def ratio_text(size: str) -> str:
    """Khổ ảnh nói cho Codex: vuông / ngang / dọc, ảnh rất dài (banner) thì dặn chừa khoảng hai đầu để cắt."""
    from .images import size_dims
    w, h = size_dims(size) or (1080, 1080)
    r = w / h
    if 0.9 <= r <= 1.1:
        return "khổ vuông 1:1"
    if r > 2.2:
        return (f"khổ ngang 16:9 (ảnh sẽ được cắt thành dải ngang rất dài {w}×{h}: đặt chủ thể ngay giữa theo chiều"
                " dọc, trên dưới để trống, cảnh trải rộng theo chiều ngang)")
    if r > 1.1:
        return "khổ ngang 16:9"
    if r < 0.65:
        return f"khổ dọc 9:16 ({w}×{h}, chủ thể ở giữa)"
    return "khổ dọc 4:5"


def _outline(body: str, limit: int = 1200) -> str:
    """Các tiêu đề phụ và đoạn đầu của bài, để ảnh vẽ sát nội dung, không chung chung."""
    lines = [f"- {m.group(1).strip()}" for m in re.finditer(r"^#{2,3}\s+(.+)$", body or "", flags=re.M)]
    first = next((p.strip() for p in markdown.to_text(body or "").split("\n") if len(p.strip()) > 40), "")
    if first:
        lines.append(f"Mở bài: {first[:300]}")
    return "\n".join(lines)[:limit]


def wants_svg(job: ImageJob) -> bool:
    """Ảnh giữa bài dạng sơ đồ / biểu đồ / bản vẽ, hoặc ảnh image_gen đã từ chối một lần: Codex viết SVG, app tự vẽ."""
    return bool(job.slot) and (diagram.is_diagram(job.slot) or job.note.startswith(diagram.FALLBACK_NOTE))


def build_prompt(item: ContentItem, job: ImageJob) -> str:
    if wants_svg(job):
        return _svg_prompt(item, job)
    return _prompt(item.client, item.title, _outline(item.body), job)


def _svg_prompt(item: ContentItem, job: ImageJob) -> str:
    """Không dùng image_gen (hay từ chối sơ đồ, vẽ chữ sai): Codex viết file SVG gọn, app vẽ ra PNG theo màu thương hiệu."""
    from .images import size_dims
    brand = item.client.brand or BrandProfile()
    w, h = size_dims(job.sizes[0] if job.sizes else "NGANG") or (1200, 630)
    colors = ", ".join(brand.colors) if brand.colors else "#0B3A82 (xanh đậm), #E30613 (đỏ)"
    outline = _outline(item.body)
    parts = [
        f"KHÔNG dùng công cụ tạo ảnh image_gen. Hãy tự viết một file SVG tên {diagram.FILE_NAME} trong thư mục hiện tại:"
        f" sơ đồ minh họa phẳng, rõ ràng, khung viewBox=\"0 0 {w} {h}\".",
        f"Sơ đồ cần vẽ: {job.slot}",
        f"Bài viết: {item.title}" + (f" của {item.client.name}" if item.client.name else ""),
    ]
    if outline:
        parts.append("Nội dung bài (để sơ đồ đúng ý bài):\n" + outline)
    if job.note and not job.note.startswith(diagram.FALLBACK_NOTE):
        parts.append(f"Yêu cầu thêm: {job.note}")
    parts += [
        f"Màu thương hiệu: {colors}. Nền trắng hoặc xám rất nhạt, nét đậm vừa, bố cục thoáng, dễ đọc trên điện thoại.",
        "Chỉ dùng các thẻ: svg, g (chỉ được transform=\"translate(x,y)\"), rect, circle, ellipse, line, polyline, polygon, text."
        " Thuộc tính dùng được: fill, stroke, stroke-width, stroke-dasharray, opacity, fill-opacity, rx, font-size,"
        " font-weight=\"bold\", text-anchor. Không dùng path, tspan, image, filter, gradient, style, script, font-family.",
        "Nhãn chữ tiếng Việt có dấu, ngắn (1–4 chữ), cỡ chữ từ 20 trở lên; mỗi thẻ text là một dòng."
        " Vùng nhìn của camera, hướng đi... vẽ bằng polygon màu mờ (fill-opacity 0.25) hoặc đường nét đứt.",
        "Không ghi giá, số điện thoại, tên hãng, logo hay địa chỉ web trong sơ đồ.",
        f"Chỉ tạo đúng file {diagram.FILE_NAME}. Không tạo hay sửa file nào khác, không chạy lệnh nào khác.",
    ]
    return "\n".join(parts)


def build_project_prompt(project, job: ImageJob) -> str:
    return _prompt(project.client, project.source_title, _outline(project.source_text), job)


def _prompt(client, title: str, outline: str, job: ImageJob) -> str:
    brand = client.brand or BrandProfile()
    ratio = ratio_text(job.sizes[0] if job.sizes else "VUONG")
    parts = [
        f"Dùng công cụ tạo ảnh image_gen vẽ đúng 1 ảnh, {ratio}, làm ảnh nền cho bài đăng của doanh nghiệp dưới đây.",
        f"Doanh nghiệp: {client.name}" + (f" ({client.industry})" if client.industry else "")
        + (f", khu vực {', '.join(brand.areas)}" if brand.areas else "") + ".",
        f"Chủ đề bài: {title}",
    ]
    if job.template == "SP_NEN":
        return _background_prompt(client, title, job, ratio)
    if job.template not in NO_TEXT and job.headline:
        parts.append(f"Dòng chữ sẽ đặt lên ảnh: {job.headline}")
    if outline:
        parts.append("Nội dung bài (để vẽ đúng tình huống, đúng loại thiết bị):\n" + outline)
    if brand.colors:
        parts.append(f"Tông màu hài hòa với màu thương hiệu: {', '.join(brand.colors)}.")
    if job.note:
        parts.append(f"Yêu cầu thêm (ưu tiên hơn các ý trên): {job.note}")
    parts += PHONE_PHOTO + [
        "Bối cảnh bám sát nội dung bài: chụp cận đúng thiết bị và tình huống bài nói tới (vd. máy in trên bàn, hộp "
        "mực, khay giấy, tờ giấy in bị lỗi), không vẽ cảnh chung chung.",
        "Không bắt buộc có người: chỉ vẽ người khi nội dung thật sự cần (vd. thợ đang sửa máy); khi có thì là người "
        "Việt Nam bình thường, quần áo làm việc, tư thế tự nhiên, không nhìn vào ống kính, không tạo dáng.",
        "Chủ thể nằm ở nửa trên ảnh; nửa dưới là mặt bàn / sàn bình thường, ít chi tiết, để đặt chữ lên."
        if job.template not in NO_TEXT else "Ảnh dùng nguyên khung (không ghép chữ), chủ thể rõ, ở giữa ảnh.",
        "Thiết bị, máy móc vẽ đúng hình dáng thực tế, không bịa chi tiết lạ.",
        *device_lines(title),
        "TUYỆT ĐỐI không có chữ, số, logo, tên hãng hay watermark trong ảnh.",
        "Lưu ảnh vào thư mục hiện tại với tên anh-1.png. Không tạo hay sửa file nào khác, không chạy lệnh nào khác.",
        STOP_ON_REFUSAL,
    ]
    return "\n".join(parts)


def _background_prompt(client, title: str, job: ImageJob, ratio: str) -> str:
    """Khóa sản phẩm: Codex chỉ vẽ phông nền trống, sản phẩm thật (ảnh chụp, đã tách nền) được app ghép vào sau."""
    from .images import size_dims
    brand = client.brand or BrandProfile()
    w, h = size_dims(job.sizes[0] if job.sizes else "VUONG") or (1080, 1080)
    spot = ("nửa bên phải ảnh có mặt bàn / kệ trống để đặt sản phẩm; nửa bên trái đơn giản, hơi tối, để in chữ"
            if w / h > 1.3 else "phần giữa và dưới ảnh có mặt bàn / kệ trống để đặt sản phẩm; phần trên đơn giản để in chữ")
    parts = [
        f"Dùng công cụ tạo ảnh image_gen vẽ đúng 1 ảnh, {ratio}: PHÔNG NỀN TRỐNG cho ảnh quảng cáo sản phẩm.",
        f"Doanh nghiệp: {client.name}" + (f" ({client.industry})" if client.industry else "") + ".",
        f"Sản phẩm sẽ được ghép vào sau (ảnh chụp thật): {title}",
        f"Bố cục: {spot}.",
        "Bối cảnh hợp sản phẩm: bàn làm việc trong văn phòng công ty hoặc quầy cửa hàng ở TP.HCM, có thể có chậu"
        " cây nhỏ; trông như ảnh chụp bằng điện thoại: ánh sáng trong phòng (đèn trần + cửa sổ), màu trung thực,"
        " hậu cảnh rõ vừa phải (không xóa phông kiểu studio), đồ vật đời thường.",
        "Tránh kiểu ảnh quảng cáo / studio: không ánh sáng viền, không mặt bàn bóng loáng, không màu rực, không 3D.",
    ]
    if brand.colors:
        parts.append(f"Tông màu hài hòa với màu thương hiệu: {', '.join(brand.colors)}.")
    if job.note:
        parts.append(f"Yêu cầu thêm (ưu tiên hơn các ý trên): {job.note}")
    parts += [
        "TUYỆT ĐỐI không vẽ máy in, hộp mực, linh kiện, máy tính hay bất kỳ sản phẩm nào ở chỗ đặt sản phẩm.",
        "TUYỆT ĐỐI không có chữ, số, logo, tên hãng hay watermark trong ảnh.",
        "Lưu ảnh vào thư mục hiện tại với tên anh-1.png. Không tạo hay sửa file nào khác, không chạy lệnh nào khác.",
        STOP_ON_REFUSAL,
    ]
    return "\n".join(parts)


def queue(session: Session, user: User, item_id: int, template: str, sizes: list[str], headline: str,
          subline: str = "", tag: str = "", show_phone: bool = True, note: str = "") -> ImageJob:
    item = get_item(session, user, item_id)
    if template not in DRAWABLE or template == "SP_NEN":  # ảnh của bài chưa có chỗ giữ nền riêng: làm ở Xưởng ảnh
        raise BusinessError("NOT_DRAWABLE", f"Mẫu \"{TEMPLATES.get(template, ('?',))[0]}\" cần ảnh chụp thật. "
                                            "Nhờ Codex vẽ dùng cho mẫu Mẹo / bài viết, Ưu đãi, Giữ nguyên ảnh (Sản phẩm trên nền AI: vẽ nền ở Xưởng ảnh).")
    sizes, headline, subline, tag = _validate(item, template, sizes, headline, subline, tag)
    if any(j.status in ("QUEUED", "RUNNING") and not j.slot for j in item.image_jobs):
        raise BusinessError("ALREADY_QUEUED", "Bài này đang chờ Codex vẽ một ảnh rồi, đợi xong hoặc hủy trước.")
    job = ImageJob(template=template, sizes=sizes, headline=headline, subline=subline, tag=tag,
                   show_phone=show_phone, note=" ".join((note or "").split())[:300], status="QUEUED",
                   changed_at=func.now(), created_by=user.full_name)
    item.image_jobs.append(job)
    _event(item, user.full_name, "Nhờ Codex vẽ ảnh nền")
    session.commit()
    return job


def auto_featured(item: ContentItem, session: Session | None = None) -> ImageJob | None:
    """Máy vừa viết xong bài web chưa có ảnh: tự làm ảnh đại diện (mẫu Mẹo, cỡ ngang) để lúc anh mở bài duyệt là đã
    có ảnh. Chữ trên ảnh không qua kiểm tra (vd. lỡ ghi giá) thì bỏ qua, người làm ảnh tay.

    Anh Tuấn 10/12/2026 (ảnh vẽ "đúng kiểu AI"): Thư viện có ảnh chụp thật hợp bài thì dùng ảnh thật trước:
    - Gemini đang bật và còn tiền tháng: Gemini chỉnh từ ảnh thật (giữ nguyên thiết bị, chỉ cắt khung, cân sáng);
    - không thì app ghép thẳng ảnh thật vào mẫu, không vẽ.
    Không có ảnh thật hợp thì nhờ vẽ như cũ (Gemini / Codex)."""
    if any(j.status in ("QUEUED", "RUNNING") and not j.slot for j in item.image_jobs):
        return None
    try:
        sizes, headline, subline, tag = _validate(item, "MEO", ["NGANG"], item.title, "", TEMPLATES["MEO"][3])
    except BusinessError:
        return None
    session = session or object_session(item)
    real = None
    if session is not None:
        from .inline_images import real_photo_for
        real = real_photo_for(session, item)
    if real is not None:
        from . import gemini_images
        if not gemini_images.can_edit(session, item):
            made = _make(item, "Tự động", "MEO", sizes, headline, subline, tag, True, real.file, "")
            real.used_count = (real.used_count or 0) + 1
            _event(item, "Tự động", f"Dùng ảnh chụp thật #{real.id} trong Thư viện làm ảnh đại diện ({len(made)} ảnh)")
            return None
    job = ImageJob(template="MEO", sizes=sizes, headline=headline, subline=subline, tag=tag, show_phone=True,
                   note="", status="QUEUED", changed_at=func.now(), created_by="Tự động",
                   base_asset_id=real.id if real is not None else None)
    item.image_jobs.append(job)
    _event(item, "Tự động", f"Nhờ Gemini chỉnh ảnh chụp thật #{real.id} làm ảnh đại diện" if real is not None
           else "Nhờ Codex vẽ ảnh đại diện")
    return job


def use_real_photo(session: Session, job_id: int, why: str = "") -> int:
    """Việc có ảnh thật làm gốc mà Gemini không chỉnh được (lỗi, hết tiền, máy API không chạy): dùng thẳng ảnh thật,
    không nhờ Codex vẽ. Ảnh gốc mất / ngừng dùng thì việc trở thành việc vẽ mới như cũ."""
    from .images import path_of
    from .models import MediaAsset
    job = session.get(ImageJob, job_id)
    a = session.get(MediaAsset, job.base_asset_id) if job is not None and job.base_asset_id else None
    if job is None:
        return 0
    try:
        data = path_of(a.file).read_bytes() if a is not None and a.status == "READY" else None
    except (OSError, BusinessError):
        data = None
    if data is None:
        job.base_asset_id, job.status, job.changed_at = None, "QUEUED", func.now()
        session.commit()
        return 0
    job.status = "RUNNING"
    session.flush()
    item = session.get(ContentItem, job.content_id)
    if item is not None and why:
        _event(item, "Tự động", "Gemini không chỉnh được ảnh, dùng thẳng ảnh chụp thật", why[:300])
    a.used_count = (a.used_count or 0) + 1
    return submit(session, job_id, base64.b64encode(data).decode(), by="Tự động (ảnh thật)")


MAX_SLOT_DRAWS = 2  # mỗi bài tự vẽ tối đa chừng này ảnh giữa bài (anh Tuấn chốt 17/11/2026)
MAX_SLOT_DRAWS_CHAT = 6  # bài nhập từ chat ChatGPT: giữ đủ hình + sơ đồ của cuộc chat (anh dặn 04/12/2026)


def auto_slots(item: ContentItem) -> list[ImageJob]:
    """Chỗ [ẢNH: mô tả] máy viết để lại mà Thư viện không có ảnh khớp: nhờ Codex vẽ ảnh minh họa (không chữ, không
    số, không logo), tối đa MAX_SLOT_DRAWS chỗ. Vẽ xong ảnh vào Thư viện và thay đúng dòng đó. Bài giới thiệu sản
    phẩm cần ảnh chụp thật nên không vẽ."""
    if item.channel != "WEB" or item.product_ref:
        return []
    have = {j.slot for j in item.image_jobs if j.slot}
    out = []
    for about in markdown.image_slots(item.body or ""):
        if len(have) + len(out) >= (MAX_SLOT_DRAWS_CHAT if item.chat_source else MAX_SLOT_DRAWS):
            break
        about = " ".join(about.split())[:300]
        if not about or about in have or any(j.slot == about for j in out):
            continue
        job = ImageJob(template="GIU_NGUYEN", sizes=["NGANG"], headline=about[:200], subline="", tag="",
                       show_phone=False, note=f"Ảnh minh họa giữa bài cho đoạn: {about}"[:300], slot=about,
                       status="QUEUED", changed_at=func.now(), created_by="Tự động")
        item.image_jobs.append(job)
        out.append(job)
    if out:
        _event(item, "Tự động", f"Nhờ Codex vẽ {len(out)} ảnh giữa bài cho chỗ chưa có ảnh Thư viện khớp")
    return out


def _submit_slot(session: Session, job: ImageJob, item: ContentItem, image_b64: str) -> int:
    """Ảnh giữa bài vẽ xong: lưu vào Thư viện (tư liệu gốc) rồi thay dòng [ẢNH: ...] tương ứng. Chỗ đó đã bị người
    sửa / xóa thì ảnh vẫn nằm trong Thư viện để chọn tay."""
    from .inline_images import _clean_alt
    from .studio import save_raw
    data = _decode(session, job, image_b64)
    a = save_raw(session, item.client_id, "Codex (Z2)", data, "ảnh Codex vẽ", f"Ảnh giữa bài: {job.slot}"[:200])
    a.description = job.slot[:500]
    a.tags = ["Ảnh giữa bài AI vẽ"]
    session.flush()
    lines = (item.body or "").split("\n")
    for i, x in enumerate(lines):
        m = markdown.SLOT_LINE.match(x.strip())
        if m and " ".join(m.group(1).split())[:300] == job.slot:
            lines[i] = f"![{_clean_alt(job.slot)}](thu-vien:{a.id})"
            item.body = "\n".join(lines)
            _event(item, "Codex (Z2)", "Vẽ xong ảnh giữa bài, đã chèn vào chỗ gợi ý", job.slot)
            break
    else:
        _event(item, "Codex (Z2)", "Vẽ xong ảnh giữa bài nhưng chỗ gợi ý không còn: ảnh để trong Thư viện", job.slot)
    item.image_jobs.remove(job)
    session.delete(job)
    session.commit()
    return len(item.images)


def _get(session: Session, user: User, job_id: int) -> tuple[ImageJob, ContentItem]:
    job = session.get(ImageJob, job_id)
    if job is None or job.content_id is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy việc vẽ ảnh.", status=404)
    return job, get_item(session, user, job.content_id)


def cancel(session: Session, user: User, job_id: int) -> ContentItem:
    """Hủy việc đang chờ/đang vẽ, hoặc bỏ thông báo lỗi."""
    job, item = _get(session, user, job_id)
    item.image_jobs.remove(job)
    session.delete(job)
    _event(item, user.full_name, "Hủy việc nhờ Codex vẽ ảnh" if job.status != "FAILED" else "Bỏ việc vẽ ảnh bị lỗi")
    session.commit()
    return item


def queue_project(session: Session, user: User, project_id: int, note: str = "") -> ImageJob:
    """Phiếu Xưởng ảnh: nhờ Codex vẽ ảnh nền theo mẫu, cỡ, chữ đã lưu trên phiếu; vẽ xong tự ghép thử."""
    from .studio import _log, _need_editable, get_project
    p = get_project(session, user, project_id)
    _need_editable(p)
    if p.template not in DRAWABLE:
        raise BusinessError("NOT_DRAWABLE", f"Mẫu \"{TEMPLATES[p.template][0]}\" cần ảnh chụp thật. "
                                            "Nhờ Codex vẽ dùng cho mẫu Mẹo / bài viết, Ưu đãi, Giữ nguyên ảnh (Sản phẩm trên nền AI: vẽ nền ở Xưởng ảnh).")
    if not p.headline and p.template not in NO_TEXT or not p.sizes:
        raise BusinessError("HEADLINE_REQUIRED", "Lưu chữ và cỡ ảnh trước khi nhờ vẽ.")
    if any(j.status in ("QUEUED", "RUNNING") for j in p.image_jobs):
        raise BusinessError("ALREADY_QUEUED", "Phiếu này đang chờ Codex vẽ rồi, đợi xong hoặc hủy trước.")
    job = ImageJob(template=p.template, sizes=list(p.sizes), headline=p.headline, subline=p.subline, tag=p.tag,
                   show_phone=p.show_phone, note=" ".join((note or "").split())[:300], status="QUEUED",
                   changed_at=func.now(), created_by=user.full_name)
    p.image_jobs.append(job)
    _log(p, user.full_name, "Nhờ Codex vẽ ảnh nền")
    session.commit()
    return job


def cancel_project_job(session: Session, user: User, job_id: int) -> int:
    from .studio import _log, get_project
    job = session.get(ImageJob, job_id)
    if job is None or job.project_id is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy việc vẽ ảnh.", status=404)
    p = get_project(session, user, job.project_id)
    p.image_jobs.remove(job)
    session.delete(job)
    _log(p, user.full_name, "Hủy việc nhờ Codex vẽ ảnh" if job.status != "FAILED" else "Bỏ việc vẽ ảnh bị lỗi")
    session.commit()
    return p.id


def project_worker_note(project) -> str:
    if not any(j.status in ("QUEUED", "RUNNING") for j in project.image_jobs):
        return ""
    session = object_session(project)
    seen = worker_seen(session) if session else None
    if seen is None:
        return "Codex trên Z2 chưa hỏi việc vẽ ảnh lần nào. Kiểm tra cron máy AI trên Z2 (docs/LAM-ANH.md)."
    minutes = int((datetime.now(timezone.utc) - seen).total_seconds() // 60)
    return f"Codex trên Z2 không hỏi việc vẽ ảnh đã {minutes} phút. Kiểm tra cron máy AI trên Z2." if minutes > 10 else ""


def worker_seen(session: Session) -> datetime | None:
    hb = session.get(WorkerHeartbeat, WORKER)
    return hb.seen_at if hb else None


def worker_note(item: ContentItem) -> str:
    """Nhắc khi bài có việc đang chờ vẽ mà Codex trên Z2 lâu rồi không hỏi việc (cron chưa chạy)."""
    if not any(j.status in ("QUEUED", "RUNNING") for j in item.image_jobs):
        return ""
    session = object_session(item)
    seen = worker_seen(session) if session else None
    if seen is None:
        return "Codex trên Z2 chưa hỏi việc vẽ ảnh lần nào. Kiểm tra cron máy AI trên Z2 (docs/LAM-ANH.md)."
    minutes = int((datetime.now(timezone.utc) - seen).total_seconds() // 60)
    return f"Codex trên Z2 không hỏi việc vẽ ảnh đã {minutes} phút. Kiểm tra cron máy AI trên Z2." if minutes > 10 else ""


def take_jobs(session: Session, limit: int = 2) -> list[dict]:
    """Codex hỏi việc vẽ: ghi nhận còn chạy, nhận tối đa `limit` việc đang chờ (chuyển sang Đang vẽ)."""
    hb = session.get(WorkerHeartbeat, WORKER) or WorkerHeartbeat(name=WORKER)
    hb.seen_at = func.now()
    session.add(hb)
    stuck = datetime.now(timezone.utc) - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(ImageJob).where(ImageJob.status == "RUNNING", ImageJob.changed_at < stuck)
                    .values(status="QUEUED"))
    jobs = session.scalars(select(ImageJob).where(ImageJob.status == "QUEUED")
                           .order_by(ImageJob.changed_at, ImageJob.id).limit(limit * 5)
                           .with_for_update(skip_locked=True)).all()
    from . import ai_gate, gemini_images
    out, real_jobs = [], []
    for job in jobs:
        if len(out) >= limit:
            break
        if job.project_id is not None:
            from .models import MediaProject
            from .studio import EDITABLE as P_EDITABLE
            p = session.get(MediaProject, job.project_id)
            if p.status not in P_EDITABLE:
                job.status, job.error = "FAILED", "Phiếu đã gửi duyệt nên không ghép ảnh nữa. Đưa về đang làm rồi nhờ vẽ lại."
                continue
            if not ai_gate.admit(session, p.client, "VE_ANH", job.id):
                continue
            job.status, job.changed_at = "RUNNING", func.now()
            out.append({"id": job.id, "ten": f"{p.client.code} · Xưởng ảnh · {p.source_title}",
                        "lenh": build_project_prompt(p, job), "so_anh": 1})
            continue
        item = session.get(ContentItem, job.content_id)
        if item.status not in EDITABLE:  # bài đã gửi khách/duyệt trong lúc chờ: không vẽ nữa
            job.status, job.error = "FAILED", "Bài đã gửi duyệt nên không ghép ảnh nữa. Đưa về nháp rồi nhờ vẽ lại."
            continue
        if gemini_images.reserved(session, job, item):  # ảnh đại diện / ảnh FB: để Gemini vẽ (29/11/2026)
            continue
        if job.base_asset_id:  # có ảnh thật làm gốc mà Gemini không nhận: dùng thẳng ảnh thật, Codex không vẽ
            real_jobs.append(job.id)
            continue
        if not ai_gate.admit(session, item.client, "VE_ANH", job.id):
            continue
        job.status, job.changed_at = "RUNNING", func.now()
        task = {"id": job.id, "ten": f"{item.client.code} · {item.title}", "lenh": build_prompt(item, job), "so_anh": 1}
        if wants_svg(job):
            task["kieu"] = "svg"  # Codex viết so-do.svg, máy gửi về chữ SVG, app tự vẽ ra PNG
        out.append(task)
    session.commit()
    for jid in real_jobs:
        try:
            use_real_photo(session, jid, "Gemini không nhận việc (chưa bật, hết tiền tháng hoặc máy API không chạy)")
        except BusinessError:
            session.rollback()
    return out


def _running(session: Session, job_id: int) -> tuple[ImageJob, ContentItem | None]:
    job = session.get(ImageJob, job_id)
    if job is None or job.status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Việc vẽ này không còn chờ Codex (đã hủy hoặc đã xong).", status=409)
    return job, session.get(ContentItem, job.content_id) if job.content_id else None


def _decode(session: Session, job: ImageJob, image_b64: str) -> bytes:
    try:
        try:
            data = base64.b64decode(image_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            raise BusinessError("BAD_IMAGE", "ảnh gửi về không đúng dạng base64.")
        from .images import _open_upload
        _open_upload(data, "ảnh Codex vẽ")
        return data
    except BusinessError as e:
        job.status, job.error = "FAILED", f"Ảnh Codex gửi về không dùng được: {e.message}"
        session.commit()
        raise BusinessError(e.code, e.message, status=422)


def _submit_project(session: Session, job: ImageJob, image_b64: str) -> int:
    from .models import MediaProject
    from .studio import EDITABLE as P_EDITABLE, _log, render_preview, save_raw
    p = session.get(MediaProject, job.project_id)
    if p.status not in P_EDITABLE:
        job.status, job.error = "FAILED", "Phiếu đã gửi duyệt trong lúc Codex vẽ. Đưa về đang làm rồi nhờ vẽ lại."
        session.commit()
        raise BusinessError("LOCKED", job.error, status=409)
    data = _decode(session, job, image_b64)
    raw = save_raw(session, p.client_id, "Codex (Z2)", data, "ảnh Codex vẽ", f"Ảnh nền Codex vẽ: {p.source_title}")
    if p.template == "SP_NEN":  # khóa sản phẩm: ảnh vẽ chỉ làm nền, ảnh 1 vẫn là sản phẩm thật
        raw.tags = ["Nền AI vẽ"]
        p.background = raw.file
    else:
        p.photo1 = raw.file
    p.image_jobs.remove(job)
    session.delete(job)
    made = render_preview(session, p, "Codex (Z2)")
    _log(p, "Codex (Z2)", f"Vẽ ảnh nền xong, ghép thử {len(made)} cỡ")
    from .studio_auto import after_draw
    after_draw(p)  # AI soát lại ảnh vừa vẽ, lỗi thì tự vẽ lại
    session.commit()
    return len(made)


def submit(session: Session, job_id: int, image_b64: str, svg: str = "", by: str = "Codex (Z2)") -> int:
    """Codex gửi ảnh nền về: lưu làm ảnh 1 rồi ghép theo mẫu và các cỡ đã chọn, việc xong thì xóa.
    Sơ đồ (svg): app tự vẽ ra PNG đúng cỡ rồi làm như ảnh thường.

    Trả về số ảnh của bài (việc của bài) hoặc số cỡ đã ghép thử (việc của phiếu Xưởng ảnh).
    """
    job, item = _running(session, job_id)
    if svg:
        from .images import size_dims
        w, h = size_dims(job.sizes[0] if job.sizes else "NGANG") or (1200, 630)
        try:
            png = diagram.render(svg, w, h)
        except BusinessError as e:
            job.status, job.error = "FAILED", f"Sơ đồ Codex gửi về không vẽ được: {e.message}"
            session.commit()
            raise BusinessError(e.code, e.message, status=422)
        image_b64 = base64.b64encode(png).decode()
    if item is None:
        return _submit_project(session, job, image_b64)
    if item.status not in EDITABLE:
        job.status, job.error = "FAILED", "Bài đã gửi duyệt trong lúc Codex vẽ. Đưa về nháp rồi nhờ vẽ lại."
        session.commit()
        raise BusinessError("LOCKED", job.error, status=409)
    if job.slot:
        return _submit_slot(session, job, item, image_b64)
    try:
        try:
            data = base64.b64decode(image_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            raise BusinessError("BAD_IMAGE", "ảnh gửi về không đúng dạng base64.")
        photo = save_photo(item.client_id, data, f"ảnh {by} vẽ")
    except BusinessError as e:
        job.status, job.error = "FAILED", f"Ảnh {by} gửi về không dùng được: {e.message}"
        session.commit()
        raise BusinessError(e.code, e.message, status=422)
    made = _make(item, by, job.template, job.sizes, job.headline, job.subline, job.tag, job.show_phone,
                 photo, "")
    _back_to_draft(item, by, f"Vẽ ảnh nền xong, tạo {len(made)} ảnh mẫu {TEMPLATES[job.template][0]}")
    from .facebook import REDRAW_NOTE
    redraw = job.note.startswith(REDRAW_NOTE) and item.channel == "FACEBOOK"
    from . import post_image
    waiting_by = job.created_by if post_image.is_ours(job) else ""  # bài chờ ảnh để đăng (quy tắc 15/12/2026)
    item.image_jobs.remove(job)
    session.delete(job)
    session.commit()
    n = len(item.images)
    if redraw:  # bài đăng lại Facebook kèm ảnh (22/11/2026): vẽ xong tự duyệt + hẹn đăng
        from .facebook import after_redraw
        after_redraw(session, item)
    elif waiting_by:  # người đã bấm duyệt / đăng mà bài chưa có ảnh: vẽ xong đăng tiếp
        post_image.after_draw(session, item, waiting_by)
    return n


def fail(session: Session, job_id: int, reason: str) -> None:
    job, item = _running(session, job_id)
    job.status, job.error = "FAILED", (reason or "Codex không vẽ được.")[:500]
    if item is None:
        from .models import MediaProject
        from .studio import _log
        from .studio_auto import retry_failed_draw
        p = session.get(MediaProject, job.project_id)
        _log(p, "Codex (Z2)", "Không vẽ được ảnh", job.error)
        retry_failed_draw(p, job)
    elif job.slot and not wants_svg(job) and diagram.refused(reason):
        # image_gen từ chối ảnh giữa bài: không bắt anh bấm lại, tự chuyển sang vẽ sơ đồ minh họa bằng SVG (một lần).
        job.note = (diagram.FALLBACK_NOTE + " " + job.note)[:300]
        job.status, job.error, job.changed_at = "QUEUED", "", func.now()
        _event(item, "Codex (Z2)", "image_gen từ chối vẽ ảnh giữa bài, chuyển sang tự vẽ sơ đồ minh họa", job.slot)
    else:
        job.error = friendly_error(job.error)
        _event(item, "Codex (Z2)", "Không vẽ được ảnh", job.error)
    session.commit()


def friendly_error(reason: str) -> str:
    """Lý do lỗi dễ hiểu cho anh: bỏ dòng đếm token, nói rõ khi bị từ chối / hết lượt / quá giờ."""
    r = re.sub(r"\|?\s*tokens? used\s*\|?\s*[\d.,]*", "", reason or "", flags=re.I).strip(" |")
    if diagram.refused(r):
        return "Công cụ vẽ ảnh của Codex từ chối vẽ cảnh này. Sửa mô tả cho đơn giản hơn rồi bấm Vẽ lại, hoặc chọn ảnh Thư viện."
    if re.search(r"quá \d+ giây|timeout", r, re.I):
        return "Codex vẽ quá lâu nên đã dừng. Bấm Vẽ lại để thử lần nữa."
    if re.search(r"usage limit|rate limit|hết lượt|quota", r, re.I):
        return "Codex đã hết lượt vẽ trong gói ChatGPT, thường có lại sau vài giờ. Bấm Vẽ lại sau."
    return r or "Codex không vẽ được."


def retry(session: Session, user: User, job_id: int) -> ContentItem:
    """Vẽ lại việc bị lỗi: đưa về hàng chờ. Ảnh giữa bài dạng sơ đồ thì lần này Codex viết SVG, không gọi image_gen."""
    job, item = _get(session, user, job_id)
    if job.status != "FAILED":
        raise BusinessError("NOT_FAILED", "Việc vẽ này đang chạy, không cần vẽ lại.")
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đã gửi duyệt. Đưa về nháp rồi vẽ lại.")
    job.status, job.error, job.changed_at = "QUEUED", "", func.now()
    _event(item, user.full_name, "Nhờ Codex vẽ lại ảnh" + (" (vẽ sơ đồ)" if wants_svg(job) else ""))
    session.commit()
    return item
