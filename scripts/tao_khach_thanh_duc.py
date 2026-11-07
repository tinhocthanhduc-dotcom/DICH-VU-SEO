"""Tạo Thành Đức làm khách số 1 (nội bộ, không thu phí) để chạy thử toàn bộ quy trình.

Chạy lại nhiều lần không tạo trùng: đã có khách website thanhduc.vn thì bỏ qua.

    docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web python -m scripts.tao_khach_thanh_duc
"""
import sys

from sqlalchemy import select

from app import clients
from app.db import new_session
from app.models import Client, User

WEBSITE = "https://thanhduc.vn"

BRAND = {
    "description": "Công ty TNHH TMDV Tin Học Thành Đức, cửa hàng ở Bình Tân, TP.HCM. Bán máy in mới và đã qua "
                   "sử dụng, mực in, linh kiện; sửa chữa, bảo trì máy in; nạp mực và giao mực định kỳ cho văn phòng.",
    "services": "Nạp mực máy in tại nơi\nSửa chữa, bảo trì máy in\nMáy in cũ có bảo hành\nMáy in mới\n"
                "Mực in, hộp mực, linh kiện\nGói mực in định kỳ cho văn phòng",
    "areas": "Bình Tân\nTân Phú\nQuận 6",
    "customers": "Văn phòng, công ty nhỏ và vừa, cửa hàng, trường học, hộ gia đình ở TP.HCM, nhất là khu Bình Tân "
                 "và các quận gần.",
    "voice": "Thân thiện, rõ ràng, thực tế. Xưng Thành Đức, gọi khách là anh/chị. Câu ngắn, dễ hiểu với người "
             "không rành kỹ thuật.",
    "selling_points": "Thợ có mặt trong ngày\nKinh nghiệm thực tế với các dòng máy Canon, Brother, HP phổ biến\n"
                      "Máy in cũ có bảo hành\nGói mực định kỳ, không lo hết mực giữa chừng\n"
                      "Hotline 0888.304.668, nhắn Zalo để được báo giá",
    "forbidden": "Không ghi giá cụ thể (mời khách gọi hoặc nhắn Zalo để báo giá)\n"
                 "Không hứa thời gian tới nơi tính bằng phút, chỉ ghi \"có mặt trong ngày\"\n"
                 "Không nhắc tên đối thủ",
    "colors": "",
    "font": "Be Vietnam Pro",
    "logo_url": "",
}


def main() -> int:
    with new_session() as s:
        owner = s.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id))
        if owner is None:
            print("Chưa có tài khoản Chủ. Chạy scripts.tao_tai_khoan với --chu trước.")
            return 1
        found = s.scalar(select(Client).where(Client.website.in_([WEBSITE, WEBSITE + "/", "https://www.thanhduc.vn"])))
        if found:
            print(f"Đã có {found.code} {found.name}, bỏ qua.")
            return 0
        c = clients.create_client(s, owner, clients.ClientInput(
            name="Tin Học Thành Đức", industry="Máy in, mực in, sửa chữa máy in", website=WEBSITE,
            phone="0888.304.668", address="Bình Tân, TP.HCM", status="ACTIVE", package="NOI_BO",
            notes="Khách nội bộ để chạy thử quy trình trước khi nhận khách ngoài."))
        clients.save_brand(s, owner, c.id, BRAND)
        print(f"Đã tạo {c.code} {c.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
