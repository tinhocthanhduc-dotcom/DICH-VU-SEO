"""Quy tắc khách hàng và hồ sơ thương hiệu. Trang web chỉ gọi vào đây."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import CLIENT_STATUSES, PACKAGES, WRITERS, BrandProfile, Client, ClientMember, User

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_WEEKLY_POSTS = 14  # tự lập lịch tối đa 2 bài một ngày


def plain(s: str) -> str:
    """Bỏ dấu tiếng Việt để tìm 'thanh duc' ra 'Thành Đức'."""
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


def _visible(user: User):
    q = select(Client)
    if not user.is_owner:
        q = q.where(exists().where(ClientMember.client_id == Client.id, ClientMember.user_id == user.id))
    return q


def list_clients(session: Session, user: User, q: str = "", status: str = "") -> list[Client]:
    stmt = _visible(user)
    if status:
        stmt = stmt.where(Client.status == status)
    rows = session.scalars(stmt.order_by(Client.code)).all()
    if q.strip():
        needle = plain(q.strip())
        rows = [c for c in rows if needle in plain(" ".join([c.code, c.name, c.industry, c.phone, c.website]))]
    return rows


def get_client(session: Session, user: User, client_id: int) -> Client:
    client = session.scalar(_visible(user).where(Client.id == client_id))
    if client is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy khách hàng hoặc anh/chị chưa được giao khách này.", status=404)
    return client


def _require_owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới làm được việc này.", status=403)


@dataclass
class ClientInput:
    name: str
    industry: str = ""
    website: str = ""
    contact_name: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    status: str = "PROSPECT"
    package: str = "KHAO_SAT"
    monthly_fee: str = ""
    contract_start: str = ""
    contract_end: str = ""
    notes: str = ""
    ai_writer: str = "CODEX"
    auto_write: str = "1"
    weekly_posts: str = "0"

    def clean(self) -> dict:
        name = self.name.strip()
        if not name:
            raise BusinessError("NAME_REQUIRED", "Cần nhập tên khách hàng.", field="name")
        if self.status not in CLIENT_STATUSES:
            raise BusinessError("BAD_STATUS", "Trạng thái không hợp lệ.")
        if self.ai_writer not in WRITERS:
            raise BusinessError("BAD_WRITER", "Máy viết không hợp lệ.")
        if self.package not in PACKAGES:
            raise BusinessError("BAD_PACKAGE", "Gói dịch vụ không hợp lệ.")
        website = self.website.strip()
        if website and not website.startswith(("http://", "https://")):
            website = "https://" + website
        fee_raw = re.sub(r"[.,\s]", "", self.monthly_fee or "")
        if fee_raw and not fee_raw.isdigit():
            raise BusinessError("BAD_FEE", "Phí hằng tháng chỉ gồm chữ số, ví dụ 5.000.000.", field="monthly_fee")
        weekly = str(self.weekly_posts or "0").strip()
        if not weekly.isdigit() or int(weekly) > MAX_WEEKLY_POSTS:
            raise BusinessError("BAD_WEEKLY", f"Số bài mỗi tuần từ 0 đến {MAX_WEEKLY_POSTS}.", field="weekly_posts")
        start = _date(self.contract_start, "ngày bắt đầu")
        end = _date(self.contract_end, "ngày kết thúc")
        if start and end and end < start:
            raise BusinessError("BAD_DATES", "Ngày kết thúc hợp đồng phải sau ngày bắt đầu.", field="contract_end")
        return dict(name=name, industry=self.industry.strip(), website=website, contact_name=self.contact_name.strip(),
                    phone=self.phone.strip(), email=self.email.strip(), address=self.address.strip(),
                    status=self.status, package=self.package, monthly_fee=int(fee_raw) if fee_raw else None,
                    contract_start=start, contract_end=end, notes=self.notes.strip(),
                    ai_writer=self.ai_writer, auto_write=str(self.auto_write).lower() in ("1", "on", "true"),
                    weekly_posts=int(weekly))


def _date(value: str, label: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BusinessError("BAD_DATE", f"Sai định dạng {label}.")


def create_client(session: Session, user: User, data: ClientInput) -> Client:
    _require_owner(user)
    values = data.clean()
    # Khóa bảng trong lúc cấp mã để hai người tạo cùng lúc không trùng mã KH.
    session.execute(text("lock table clients in share row exclusive mode"))
    n = session.scalar(text("select coalesce(max(substr(code, 3)::int), 0) from clients"))
    client = Client(code=f"KH{n + 1:03d}", **values)
    client.brand = BrandProfile()
    session.add(client)
    session.flush()
    audit.log(session, user.id, "client.create", client.id, code=client.code, name=client.name)
    session.commit()
    return client


def update_client(session: Session, user: User, client_id: int, data: ClientInput) -> Client:
    _require_owner(user)
    client = get_client(session, user, client_id)
    for k, v in data.clean().items():
        setattr(client, k, v)
    audit.log(session, user.id, "client.update", client.id)
    session.commit()
    return client


def _lines(value: str) -> list[str]:
    return [x.strip() for x in re.split(r"[\n,;]", value or "") if x.strip()]


def save_brand(session: Session, user: User, client_id: int, form: dict[str, str]) -> BrandProfile:
    """Chủ và biên tập viên được giao đều sửa được hồ sơ thương hiệu."""
    client = get_client(session, user, client_id)
    brand = client.brand or BrandProfile(client_id=client.id)
    colors = [c.upper() for c in _lines(form.get("colors", ""))]
    bad = [c for c in colors if not _HEX.match(c)]
    if bad:
        raise BusinessError("BAD_COLOR", f"Mã màu phải dạng #RRGGBB, ví dụ #0055A4. Sai: {', '.join(bad)}", field="colors")
    for field in ("description", "services", "customers", "voice", "selling_points", "forbidden"):
        setattr(brand, field, (form.get(field) or "").strip())
    brand.areas = _lines(form.get("areas", ""))
    brand.colors = colors
    brand.font = (form.get("font") or "").strip()
    brand.logo_url = (form.get("logo_url") or "").strip()
    brand.short_name = " ".join((form.get("short_name") or "").split())[:60]
    brand.tagline = " ".join((form.get("tagline") or "").split())[:80]
    session.add(brand)
    audit.log(session, user.id, "brand.update", client.id)
    session.commit()
    return brand


def price_ok(client: Client | None) -> bool:
    """Được ghi giá trong nội dung không (11/12/2026 anh Tuấn bỏ quy tắc "không ghi giá" cho cả dự án).
    Khách nào vẫn cấm giá thì ghi chữ "giá" vào ô "Không được nói" của Hồ sơ thương hiệu."""
    b = client.brand if client is not None else None
    return "giá" not in ((b.forbidden if b else "") or "").lower()


def brand_brief(client: Client) -> str:
    """Đoạn tóm tắt thương hiệu để dán vào yêu cầu cho AI khi viết bài (dùng ở giai đoạn viết nội dung)."""
    b = client.brand or BrandProfile()
    parts = [f"Khách hàng: {client.name}" + (f" ({client.industry})" if client.industry else "")]
    if client.website:
        parts.append(f"Website: {client.website}")
    for label, value in (("Giới thiệu", b.description), ("Dịch vụ/sản phẩm chính", b.services),
                         ("Khu vực phục vụ", ", ".join(b.areas or [])), ("Khách hàng của họ", b.customers),
                         ("Giọng văn", b.voice), ("Điểm mạnh nên nhắc", b.selling_points),
                         ("Tuyệt đối không viết", b.forbidden)):
        if value:
            parts.append(f"{label}: {value}")
    return "\n".join(parts)


def reply_scope(client: Client) -> list[str]:
    """Phạm vi bán hàng và phạm vi thợ tới tận nơi cho máy trả lời khách (Messenger, bình luận Facebook).
    Lấy từ Hồ sơ thương hiệu, không ghi cứng theo khách. Hồ sơ trống thì trả về rỗng."""
    b = client.brand
    facts = [f"{label}: {' '.join(value.split())[:500]}" for label, value in (
        ("Giới thiệu", b.description), ("Dịch vụ / sản phẩm", b.services), ("Khu vực phục vụ", ", ".join(b.areas or [])),
        ("Khách hàng", b.customers)) if (value or "").strip()] if b else []
    if not facts:
        return []
    return ["Hồ sơ cửa hàng (căn cứ để trả lời):", *(f"- {x}" for x in facts),
            "Phạm vi bán hàng và phục vụ:",
            "- Tách hai việc: BÁN sản phẩm và THỢ tới tận nơi (sửa, bảo trì, nạp mực, lắp đặt). Mỗi việc theo đúng phạm vi "
            "ghi trong hồ sơ; \"Khu vực phục vụ\" là nơi thợ hay tới, Giới thiệu ghi rộng hơn thì theo Giới thiệu.",
            "- Khách ở xa hỏi mua, hỏi có giao không: hồ sơ ghi bán tới nơi đó thì trả lời là có bán. Phí giao, cách gửi, "
            "thời gian giao, bảo hành khi ở xa: nói nhân viên sẽ báo cụ thể, KHÔNG tự đưa ra.",
            "- Khách nhờ thợ tới nơi ngoài phạm vi hồ sơ: nói nhẹ nhàng là bên em chưa có thợ tới đó, KHÔNG nhận lời, "
            "KHÔNG hẹn; hồ sơ có bán sản phẩm tới đó thì nói thêm. Dịch vụ định kỳ cũng theo đúng phạm vi hồ sơ.",
            "- Khách không nói ở đâu mà cần thợ tới: hỏi khu vực trước. Hồ sơ không ghi rõ phạm vi thì để nhân viên báo.",
            ""]


def assign_member(session: Session, user: User, client_id: int, member_id: int, assigned: bool) -> None:
    _require_owner(user)
    client = get_client(session, user, client_id)
    row = session.scalar(select(ClientMember).where(ClientMember.client_id == client.id,
                                                    ClientMember.user_id == member_id))
    if assigned and row is None:
        session.add(ClientMember(client_id=client.id, user_id=member_id))
    elif not assigned and row is not None:
        session.delete(row)
    audit.log(session, user.id, "client.assign", client.id, member_id=member_id, assigned=assigned)
    session.commit()


def members(session: Session, client_id: int) -> list[User]:
    return list(session.scalars(select(User).join(ClientMember, ClientMember.user_id == User.id)
                                .where(ClientMember.client_id == client_id).order_by(User.full_name)))
