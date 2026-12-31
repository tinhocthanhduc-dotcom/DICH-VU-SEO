"""Kiểm app Marketing còn gọi được app quản lý không. scripts/len-z2.sh chạy sau mỗi lần lên bản thật (31/12/2026).

    scripts/dc.sh exec web python -m scripts.kiem_noi

Hỏi đúng cổng đang dùng, không kèm khóa: 401/403 nghĩa là đã tới nơi. Hỏng thì in lý do, xếp tin Zalo cho Chủ, mã thoát 1.
Chưa dán ERP_API_KEY thì không kiểm. ONE hỏng không tính là lỗi: app chạy đủ khi không có ONE.
"""
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

from app.config import get_settings
from scripts import bao_he_thong

THU, CHO = 6, 5   # app quản lý có thể đang khởi động lại: thử 6 lần, cách nhau 5 giây


def loi(url: str, http: httpx.Client | None = None, sleep=time.sleep) -> str:
    """"" khi gọi được app quản lý, không thì lý do."""
    http = http or httpx.Client(timeout=10)
    why = ""
    for i in range(THU):
        if i:
            sleep(CHO)
        try:
            code = http.get(url.rstrip("/") + "/marketing/v1/products").status_code
        except httpx.HTTPError as e:
            why = f"không gọi được {url} ({type(e).__name__})"
            continue
        if code in (200, 401, 403, 423):
            return ""
        why = f"{url} trả mã {code}, có thể không phải app quản lý"
    return why


def main(http: httpx.Client | None = None, sleep=time.sleep) -> int:
    s = get_settings()
    if not s.erp_api_key or s.is_staging:
        print("Chưa nối app quản lý: bỏ qua bước kiểm kết nối.")
        return 0
    why = loi(s.erp_api_url, http, sleep)
    if not why:
        print("Kết nối app quản lý: tốt.")
        return 0
    now = datetime.now(timezone(timedelta(hours=7)))
    print(f"LỖI KẾT NỐI: {why}. App Marketing vẫn chạy nhưng không đọc được giá, tồn, đơn.")
    bao_he_thong.main([f"{now:%H:%M %d/%m}: vừa lên bản nhưng {why}. Kiểm app quản lý có chạy, rồi chạy lại len-z2.sh."])
    return 1


if __name__ == "__main__":
    sys.exit(main())
