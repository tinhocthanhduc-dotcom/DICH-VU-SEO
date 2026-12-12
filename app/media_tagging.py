"""Thư viện ảnh/video chụp thật Đợt 2 (18/11/2026): máy AI trên Z2 nhìn từng ảnh / video rồi viết mô tả và gắn thẻ.

- Việc "GAN_THE" theo khuôn alt ảnh: máy hỏi ở /ai/tu-lieu/viec, nhận ảnh (video thì 3 khung hình ghép ngang) kèm
  lời dặn, trả JSON. Chạy bằng gói Codex / Claude trên Z2 (0đ) hoặc khóa API riêng của khách nếu có.
- Không cần duyệt: chỉ là chữ mô tả nội bộ để AI tìm đúng ảnh. Chữ người chụp đã ghi thì giữ, thẻ người chọn thì giữ,
  AI chỉ thêm. Ảnh AI thấy không nên đăng (mờ, lộ giấy tờ / màn hình có thông tin khách, mặt khách rõ) gắn thẻ
  "Không đăng: ..." và không được tự chèn vào bài.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone

from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .errors import BusinessError
from .images import path_of
from .models import Client, MediaAsset

KIND = "GAN_THE"
AI_SIDE = 768
STUCK_MINUTES = 20
MAX_TRIES = 3
NO_POST = "Không đăng:"      # thẻ AI gắn khi ảnh không nên đăng lên web / mạng xã hội


def _now() -> datetime:
    return datetime.now(timezone.utc)


def queue(a: MediaAsset) -> None:
    """Xếp hàng cho máy gắn thẻ (ảnh vừa tải lên, video vừa nén xong)."""
    a.ai_tag, a.ai_tag_tries, a.ai_tag_error = "CHO", 0, ""


def _frames(rel: str) -> Image.Image:
    """Video: 3 khung hình (đầu, giữa, cuối) ghép ngang thành một ảnh cho máy xem."""
    src = path_of(rel)
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                       capture_output=True, text=True, timeout=60, check=False)
    try:
        dur = float((r.stdout or "0").strip() or 0)
    except ValueError:
        dur = 0
    shots = []
    for frac in (0.1, 0.5, 0.9):
        out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{dur * frac:.2f}", "-i", str(src), "-frames:v", "1",
                              "-vf", f"scale='min({AI_SIDE},iw)':-2", "-f", "image2", "-c:v", "mjpeg", "-"],
                             capture_output=True, timeout=120, check=False)
        if out.returncode == 0 and out.stdout:
            shots.append(Image.open(io.BytesIO(out.stdout)).convert("RGB"))
    if not shots:
        raise BusinessError("BAD_VIDEO", "Không lấy được khung hình của video.")
    h = min(s.height for s in shots)
    shots = [s.resize((max(1, round(s.width * h / s.height)), h)) for s in shots]
    sheet = Image.new("RGB", (sum(s.width for s in shots) + 8 * (len(shots) - 1), h), (255, 255, 255))
    x = 0
    for s in shots:
        sheet.paste(s, (x, 0))
        x += s.width + 8
    return sheet


def picture(a: MediaAsset) -> str:
    if a.kind == "VID":
        im = _frames(a.file)
        im.thumbnail((AI_SIDE * 2, AI_SIDE))
    else:
        try:
            with Image.open(path_of(a.file)) as src:
                src.draft("RGB", (AI_SIDE * 2, AI_SIDE * 2))
                im = src.convert("RGB")
        except (OSError, ValueError):
            raise BusinessError("BAD_IMAGE", "Không đọc được file ảnh trên máy chủ.")
        im.thumbnail((AI_SIDE, AI_SIDE))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def prompt(a: MediaAsset, file_name: str) -> str:
    from .field_media import DISTRICTS, SCENES, SERVICES
    what = "video (ảnh ghép 3 khung hình đầu, giữa, cuối)" if a.kind == "VID" else "ảnh"
    given = []
    if a.headline:
        given.append(f"Người chụp ghi: {a.headline}")
    if a.description and a.description not in (a.headline, "Ảnh chụp thật", "Video chụp thật", "Ảnh chụp tải lên"):
        given.append(f"Mô tả của người chụp: {a.description}")
    if a.tags:
        given.append("Thẻ người chụp chọn: " + ", ".join(a.tags))
    return (
        f"Xem file {file_name}. Đây là {what} chụp thật bằng điện thoại của {a.client.name} "
        "(cửa hàng máy in, mực in, sửa chữa máy in tại TP.HCM), lưu làm tư liệu để sau này chèn vào bài viết web, "
        "bài Facebook, Google.\n"
        + ("\n".join(given) + "\n" if given else "")
        + "\nViệc của bạn: nhìn kỹ rồi viết bằng tiếng Việt có dấu.\n"
        "- mo_ta: 1 câu 8–25 chữ tả đúng những gì THẤY trong hình (máy gì, hãng / model nếu đọc được trên máy hoặc hộp, "
        "người đang làm gì, ở đâu). Không bịa, không quảng cáo, không ghi giá. Người chụp đã ghi gì đúng thì giữ ý đó. "
        "Máy đời cũ (vỏ ngà ố vàng, kiểu dáng trước khoảng 2012) thì ghi rõ chữ \"đời cũ\" trong mô tả.\n"
        "- the: 3–8 thẻ ngắn (hãng, model, loại máy, bộ phận, việc đang làm). Không lặp lại thẻ người chụp đã chọn.\n"
        f"- canh: một trong [{', '.join(SCENES)}] hoặc \"\".\n"
        f"- dich_vu: các mục khớp trong [{', '.join(SERVICES)}].\n"
        f"- khu_vuc: chỉ ghi nếu người chụp đã ghi, trong [{', '.join(DISTRICTS)}]; không đoán.\n"
        "- khong_dang: \"\" nếu đăng lên web được; nếu không nên đăng thì ghi ngắn lý do: quá mờ / tối, "
        "lộ giấy tờ, hóa đơn, màn hình có thông tin khách, mặt khách nhìn rõ, nơi bừa bộn.\n"
        "Chỉ trả về đúng một JSON, không giải thích:\n"
        '{"mo_ta": "...", "the": ["..."], "canh": "...", "dich_vu": ["..."], "khu_vuc": "", "khong_dang": ""}'
    )


def _writer(client: Client) -> str:
    return (client.ai_writer or "CODEX").lower()


def take(session: Session, may: str, limit: int = 3) -> list[dict]:
    """Máy trên Z2 hỏi việc gắn thẻ: ảnh / video mới tải lên trước, mỗi lần tối đa `limit` file."""
    from . import ai_gate
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    session.execute(update(MediaAsset).where(MediaAsset.ai_tag == "DANG",
                                             MediaAsset.ai_tag_at < _now() - timedelta(minutes=STUCK_MINUTES))
                    .values(ai_tag="CHO"))
    blocked = ai_gate.blocked_client_ids(session)
    rows = session.scalars(select(MediaAsset).join(Client, Client.id == MediaAsset.client_id)
                           .where(MediaAsset.ai_tag == "CHO", MediaAsset.status == "READY", MediaAsset.proc == "",
                                  MediaAsset.kind.in_(["GOC", "VID"]), Client.status == "ACTIVE")
                           .order_by(MediaAsset.id.desc()).with_for_update(of=MediaAsset, skip_locked=True)
                           .limit(30)).all()
    out = []
    for a in rows:
        if _writer(a.client) != may or a.client_id in blocked:
            continue
        try:
            pic = picture(a)
        except (BusinessError, OSError, subprocess.SubprocessError) as e:
            _give_up(a, getattr(e, "message", "") or "Không mở được file")
            continue
        if not ai_gate.admit(session, a.client, KIND, a.id):
            blocked.add(a.client_id)
            continue
        name = f"tu-lieu-{a.id}.jpg"
        out.append({"id": a.id, "loai": KIND, "ten": f"{a.client.code} · gắn thẻ {'video' if a.kind == 'VID' else 'ảnh'} #{a.id}",
                    "anh_base64": pic, "ten_file": name, "lenh": prompt(a, name)})
        a.ai_tag, a.ai_tag_at = "DANG", _now()
        if len(out) >= limit:
            break
    session.commit()
    return out


def _give_up(a: MediaAsset, reason: str) -> None:
    a.ai_tag_tries = (a.ai_tag_tries or 0) + 1
    a.ai_tag = "LOI" if a.ai_tag_tries >= MAX_TRIES else "CHO"
    a.ai_tag_error, a.ai_tag_at = reason[:300], _now()


def _running(session: Session, asset_id: int) -> MediaAsset:
    a = session.get(MediaAsset, asset_id)
    if a is None or a.ai_tag != "DANG":
        raise BusinessError("NOT_RUNNING", "File này không còn chờ máy gắn thẻ.", status=409)
    return a


def _short(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n].strip(" .,;")


def parse(answer: str) -> dict:
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    if not m:
        raise BusinessError("BAD_ANSWER", "Máy không trả JSON.")
    try:
        data = json.loads(m.group(0))
    except ValueError:
        raise BusinessError("BAD_ANSWER", "JSON của máy hỏng.")
    if not isinstance(data, dict):
        raise BusinessError("BAD_ANSWER", "JSON của máy sai mẫu.")
    desc = _short(data.get("mo_ta"), 300)
    if len(desc.split()) < 4:
        raise BusinessError("BAD_ANSWER", "Mô tả quá ngắn.")

    def words(v) -> list[str]:
        items = v if isinstance(v, list) else ([v] if v else [])
        return [t for t in (_short(x, 60) for x in items) if t]

    return {"mo_ta": desc, "the": words(data.get("the")), "canh": _short(data.get("canh"), 60),
            "dich_vu": words(data.get("dich_vu")), "khu_vuc": _short(data.get("khu_vuc"), 60),
            "khong_dang": _short(data.get("khong_dang"), 80)}


def submit(session: Session, asset_id: int, answer: str) -> dict:
    """Ghi mô tả + thẻ máy viết. Mô tả người chụp đã ghi riêng thì giữ; thẻ chỉ thêm, không bỏ thẻ của người."""
    from .field_media import DISTRICTS, SCENES, SERVICES
    a = _running(session, asset_id)
    try:
        got = parse(answer)
    except BusinessError as e:
        _give_up(a, e.message)
        session.commit()
        return {"ok": False, "ly_do": e.message}
    generic = {"", "Ảnh chụp thật", "Video chụp thật", "Ảnh chụp tải lên", a.headline}
    if (a.description or "") in generic:
        a.description = got["mo_ta"][:500]
    add = [got["canh"] if got["canh"] in SCENES else ""]
    add += [s for s in got["dich_vu"] if s in SERVICES]
    add += [got["khu_vuc"] if got["khu_vuc"] in DISTRICTS else ""]
    add += got["the"]
    if got["khong_dang"]:
        add.append(f"{NO_POST} {got['khong_dang']}")
    seen = {t.lower() for t in a.tags or []}
    tags = list(a.tags or [])
    for t in add:
        if t and t.lower() not in seen and len(tags) < 20:
            tags.append(t[:80])
            seen.add(t.lower())
    a.tags = tags[:20]
    a.ai_tag, a.ai_tag_at, a.ai_tag_error = "XONG", _now(), ""
    session.commit()
    return {"ok": True}


def fail(session: Session, asset_id: int, reason: str) -> None:
    a = _running(session, asset_id)
    _give_up(a, reason or "máy báo lỗi")
    session.commit()


def postable(a: MediaAsset) -> bool:
    """Ảnh được tự chèn vào bài / chọn làm ảnh đại diện: không có thẻ "Không đăng"."""
    return not any(str(t).startswith(NO_POST) for t in a.tags or [])
