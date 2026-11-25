"""Sản phẩm từ ảnh Đợt 2 (25/11/2026, anh chọn phương án A: tự đăng không giá, không số tháng bảo hành).

Phiếu MOI (web chưa có mã này) được gửi sang màn Đăng web của app quản lý: ảnh + mã TD qua khóa
"Growth OS · Gửi ảnh sản phẩm lên Đăng web" (ERP_PUBLISH_API_KEY, gọi trong Z2). Máy đăng web bên đó kiểm trùng, tách
nền, Codex viết (0đ), rồi dừng ở Xem trước. App này theo dõi việc đó:

- Soạn xong, không có lý do chặn: nhắn Zalo cho anh (link Xem/Hoãn), nhắn được rồi mới báo app quản lý "đã báo";
  bên đó hẹn 4 giờ sau tự đăng công khai. Không nhắn được Zalo thì KHÔNG báo, nên không bao giờ tự đăng âm thầm.
- Có lý do chặn (AI còn điểm chưa chắc, có thể trùng, lỗi, anh hoãn, tự đăng đang dừng): CAN_XEM, hộp thư ra nhắn anh
  một lần kèm link Đăng web.
- Đã lên web: DA_DANG, giữ link trang. Anh Gỡ về nháp bên đó: DA_GO.

Chạy cùng lượt n8n mỗi giờ (/n8n/dong-bo-erp) và ngay khi một phiếu thành MOI.
"""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, outbox, zalo
from .config import get_settings
from .images import path_of
from .models import MediaAsset, Product, ProductIntake

PREFIX = "/marketing/v1/dang-web"
MAX_PHOTOS = 6
SEND_PER_RUN = 3          # trần tự đăng bên kia cũng 3/ngày; gửi nhiều hơn chỉ làm dài hàng chờ
FOLLOW = ("GUI", "CHO_DANG", "CAN_XEM")
WAIT_HOURS = 4
GO_DAYS = 7
LONG_SIDE = 2400          # thu nhỏ ảnh điện thoại trước khi gửi (bên kia tách nền, làm ảnh web 1080)
VN = timezone(timedelta(hours=7))
ERRORS = {401: "Khóa gửi ảnh sản phẩm sai hoặc đã thu hồi (ERP_PUBLISH_API_KEY).",
          403: "Khóa gửi ảnh sản phẩm không đúng loại, hoặc gọi từ ngoài Z2.",
          423: "Giám đốc đang tạm dừng khóa gửi ảnh sản phẩm ở app quản lý."}


def enabled() -> bool:
    s = get_settings()
    return bool(s.erp_publish_api_key) and not s.is_staging


def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(base_url=s.erp_api_url.rstrip("/"), timeout=60,
                        headers={"Authorization": f"Bearer {s.erp_publish_api_key}"})


def erp_link(job: str) -> str:
    return f"{get_settings().erp_web_url.rstrip('/')}/dang-web/viec/{job}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _why(r: httpx.Response) -> str:
    if r.status_code in ERRORS:
        return ERRORS[r.status_code]
    try:
        msg = str(r.json().get("message") or "")
    except ValueError:
        msg = ""
    return f"App quản lý trả lỗi {r.status_code}{': ' + msg[:200] if msg else ''}."


def _shrink(data: bytes) -> tuple[bytes, str]:
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        if max(im.size) <= LONG_SIDE and im.format == "JPEG":
            return data, "image/jpeg"
        im.thumbnail((LONG_SIDE, LONG_SIDE))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=90)
        return out.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001  (ảnh lạ: gửi nguyên, bên kia tự xử lý)
        return data, "application/octet-stream"


def _photos(session: Session, row: ProductIntake) -> list[tuple[str, bytes, str]]:
    ids = [int(i) for i in (row.asset_ids or [])]
    found = {a.id: a for a in session.scalars(select(MediaAsset).where(MediaAsset.id.in_(ids),
                                                                       MediaAsset.client_id == row.client_id))}
    out = []
    for i in ids:
        a = found.get(i)
        if a is None or a.kind != "GOC" or not a.file:
            continue
        try:
            data, mime = _shrink(path_of(a.file).read_bytes())
        except Exception:  # noqa: BLE001
            continue
        out.append((f"anh-{len(out) + 1}.jpg", data, mime))
        if len(out) >= MAX_PHOTOS:
            break
    return out


def send(session: Session, row: ProductIntake, http: httpx.Client) -> str:
    """Gửi một phiếu MOI sang Đăng web. Trả "" nếu được, còn không lý do (phiếu vẫn MOI, lượt sau gửi lại). Commit."""
    if row.status != "MOI" or row.product is None:
        return "Phiếu không ở bước chờ tạo trang."
    if row.product.source != "ERP":
        return "Mã nhập tay, app quản lý không có mã này."
    files = _photos(session, row)
    if not files:
        row.note = "Không đọc được file ảnh nào của đợt này trên Z2."
        session.commit()
        return row.note
    note = "Ảnh chụp thật tại cửa hàng." + (f" Model anh gõ: {row.model_text}." if row.model_text else "")
    try:
        r = http.post(f"{PREFIX}/san-pham", data={"ref": str(row.id), "ma": row.product.ext_code, "ghi_chu": note},
                      files=[("anh", f) for f in files])
    except httpx.HTTPError as e:
        row.note = f"Chưa gửi được sang app quản lý ({type(e).__name__}), lượt sau gửi lại."
        session.commit()
        return row.note
    if r.status_code != 200:
        row.note = _why(r)[:300]
        session.commit()
        return row.note
    j = r.json()
    row.ext_job = str(j.get("viec_id", ""))[:40]
    row.ext_state = str(j.get("trang_thai", ""))[:20]
    row.status = "GUI"
    row.sent_at = _now()
    row.note = f"Đã gửi {len(files)} ảnh sang Đăng web, máy đang soạn (không giá, không số tháng bảo hành)."
    audit.log(session, None, "intake.send", row.client_id, intake_id=row.id, job=row.ext_job)
    session.commit()
    return ""


def _need_look(session: Session, row: ProductIntake, why: str) -> None:
    first = row.status != "CAN_XEM"
    row.status = "CAN_XEM"
    row.note = why[:300]
    if first:
        outbox.add(session, "SP_CAN_XEM", {"ma": row.product.ext_code if row.product else "", "ly_do": why[:160],
                                           "link": erp_link(row.ext_job)},
                   client_id=row.client_id, dedupe_key=f"sp-can-xem:{row.id}:{row.ext_state}")


def _zalo_text(row: ProductIntake, j: dict) -> str:
    at = (datetime.now(VN) + timedelta(hours=WAIT_HOURS)).strftime("%H:%M %d/%m")
    name = j.get("ten") or (row.product.name if row.product else "")
    return (f"Thành Đức: khoảng {at} máy sẽ tự đăng sản phẩm {j.get('ma', '')} {name[:120]} lên thanhduc.vn "
            f"(không giá, không ghi số tháng bảo hành).\nXem trước hoặc bấm Hoãn: {erp_link(row.ext_job)}\n"
            f"Đăng rồi vẫn gỡ về nháp được trong 7 ngày.")


def _notify(session: Session, row: ProductIntake, j: dict, http: httpx.Client, zalo_http=None) -> None:
    chat = zalo.owner_chat(session)
    why = "Chưa cài Zalo trong app (token bot, mã chat của Chủ)." if not (zalo.enabled(session) and chat) \
        else zalo.try_send(session, chat, _zalo_text(row, j), zalo_http)
    if why:  # không nhắn được thì không hẹn tự đăng; lượt sau thử lại
        row.note = f"Soạn xong nhưng chưa nhắn Zalo được: {why}"[:300]
        return
    row.notified_at = _now()
    try:
        r = http.post(f"{PREFIX}/viec/{row.ext_job}/da-bao")
    except httpx.HTTPError as e:
        row.note = f"Đã nhắn Zalo nhưng chưa báo được app quản lý ({type(e).__name__}); lượt sau báo lại."
        return
    if r.status_code != 200:
        _need_look(session, row, f"Đã nhắn Zalo nhưng app quản lý không hẹn tự đăng: {_why(r)}")
        return
    j = r.json()
    row.status = "CHO_DANG"
    row.note = f"Đã nhắn Zalo. Máy tự đăng lúc {_vn(j.get('tu_dang_luc', ''))} nếu anh không hoãn."
    audit.log(session, None, "intake.notify", row.client_id, intake_id=row.id, job=row.ext_job)


def _vn(iso: str) -> str:
    return f"{iso[11:16]} {iso[8:10]}/{iso[5:7]}" if len(iso) >= 16 else iso


def follow(session: Session, row: ProductIntake, http: httpx.Client, zalo_http=None) -> None:
    """Đọc trạng thái việc bên Đăng web và chuyển phiếu. Commit."""
    try:
        r = http.get(f"{PREFIX}/viec/{row.ext_job}")
    except httpx.HTTPError:
        return
    if r.status_code == 404:
        row.status, row.note = "BO_QUA", "Việc bên Đăng web không còn (đã xóa). Muốn làm lại với đúng ảnh này: bấm Làm lại."
        session.commit()
        return
    if r.status_code != 200:
        return
    j = r.json()
    st = str(j.get("trang_thai", ""))
    row.ext_state = st[:20]
    if st == "da_dang":
        row.ext_link = str(j.get("link_xem") or "")[:300]
        if j.get("da_go"):
            row.status, row.note = "DA_GO", "Anh đã gỡ sản phẩm này về Nháp trên web."
        else:
            row.status = "DA_DANG"
            row.note = ("Đã lên web công khai." if j.get("trang_thai_web") == "publish"
                        else "Đã lên web ở dạng Nháp (anh chưa bấm đăng công khai).")
    elif st == "bo":
        row.status, row.note = "BO_QUA", "Đã bỏ ở màn Đăng web. Muốn làm lại với đúng ảnh này: bấm Làm lại."
    elif st in ("cho_soan", "dang_soan"):
        row.status, row.note = "GUI", "App quản lý đang soạn trang sản phẩm."
        row.notified_at = None   # anh bấm Viết lại: bản mới soạn xong phải nhắn Zalo lại rồi mới hẹn tự đăng
    elif st in ("cho_dang", "dang_dang"):
        row.status, row.note = "CHO_DANG", "Đang đăng lên web."
    elif st == "co_the_trung":
        _need_look(session, row, f"Web có thể đã có sản phẩm này ({j.get('so_trung', 0)} trang giống): anh chọn ở Đăng web.")
    elif st == "loi":
        _need_look(session, row, f"Đăng web báo lỗi: {str(j.get('loi') or '')[:200]}")
    elif st == "xem_truoc":
        if j.get("tu_dang_luc"):
            row.status = "CHO_DANG"
            row.note = f"Đã nhắn Zalo. Máy tự đăng lúc {_vn(j['tu_dang_luc'])} nếu anh không hoãn."
        elif not j.get("tu_dang"):
            _need_look(session, row, "Anh đã hoãn tự đăng: chờ anh bấm Duyệt và đăng ở Đăng web.")
        elif j.get("ly_do_khong_tu_dang"):
            _need_look(session, row, f"Không tự đăng: {j['ly_do_khong_tu_dang']}")
        elif j.get("dung_tu_dang"):
            _need_look(session, row, "Tự đăng đang dừng ở màn Đăng web: anh xem rồi bấm Bật lại hoặc tự duyệt.")
        elif row.notified_at is None:
            _notify(session, row, j, http, zalo_http)
        else:  # đã nhắn mà chưa báo được: báo lại, không nhắn Zalo lần nữa
            try:
                rr = http.post(f"{PREFIX}/viec/{row.ext_job}/da-bao")
                if rr.status_code == 200:
                    row.status = "CHO_DANG"
                    row.note = f"Đã nhắn Zalo. Máy tự đăng lúc {_vn(rr.json().get('tu_dang_luc', ''))} nếu anh không hoãn."
            except httpx.HTTPError:
                pass
    else:  # cho_dan (dán tay ChatGPT) hoặc trạng thái lạ
        _need_look(session, row, f"Việc đang ở bước \"{j.get('nhan') or st}\" bên Đăng web.")
    session.commit()


def run(session: Session, http: httpx.Client | None = None, zalo_http=None, client_id: int | None = None) -> dict:
    """Gửi phiếu MOI mới và theo dõi phiếu đang chạy. Không bật khóa thì không làm gì."""
    if not enabled():
        return {"gui": 0, "theo_doi": 0}
    own = http is None
    http = http or _client()
    sent = followed = 0
    try:
        q = (select(ProductIntake).join(Product, (Product.id == ProductIntake.product_id)
                                        & (Product.client_id == ProductIntake.client_id))
             .where(ProductIntake.status == "MOI", Product.source == "ERP"))
        if client_id:
            q = q.where(ProductIntake.client_id == client_id)
        for row in session.scalars(q.order_by(ProductIntake.id).limit(SEND_PER_RUN)).all():
            sent += send(session, row, http) == ""
        recent = _now() - timedelta(days=GO_DAYS + 1)   # đã đăng: theo thêm ít ngày để biết anh có gỡ về nháp
        q = select(ProductIntake).where(ProductIntake.ext_job != "", ProductIntake.status.in_(FOLLOW)
                                        | ((ProductIntake.status == "DA_DANG") & (ProductIntake.sent_at > recent)))
        if client_id:
            q = q.where(ProductIntake.client_id == client_id)
        for row in session.scalars(q.order_by(ProductIntake.id)).all():
            follow(session, row, http, zalo_http)
            followed += 1
    finally:
        if own:
            http.close()
    return {"gui": sent, "theo_doi": followed}


def run_quietly(session: Session, client_id: int | None = None) -> None:
    """Gọi từ trang tải / nút chọn mã: lỗi không làm hỏng thao tác của người dùng."""
    try:
        run(session, client_id=client_id)
    except Exception:  # noqa: BLE001
        session.rollback()
