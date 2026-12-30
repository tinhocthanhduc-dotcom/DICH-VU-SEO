"""Cổng gọi ONE dùng chung (anh Tuấn 30/12/2026: ONE tắt hoặc treo không được kéo chậm app).

Mỗi lượt giờ app gọi ONE nhiều lần. ONE treo thì trước đây lần nào cũng chờ đủ 30 giây. Giờ sau một lần hết giờ chờ, app nghỉ
gọi ONE REST giây: các lần gọi trong lúc nghỉ báo lỗi mạng ngay, lượt sau tự thử lại. ONE tắt hẳn (từ chối ngay) thì không cần nghỉ.
"""
from __future__ import annotations

import time as clock

import httpx

from .config import get_settings

REST = 300
SLOW = 5   # lỗi mạng mà mất từ 5 giây trở lên (vd. không tìm ra tên máy) cũng coi là treo
_rest = {"until": 0.0}


class OneClient(httpx.Client):
    def send(self, request, **kw):
        start = clock.monotonic()
        if start < _rest["until"]:
            raise httpx.ConnectError("ONE vừa không trả lời, tạm nghỉ gọi", request=request)
        try:
            return super().send(request, **kw)
        except httpx.HTTPError as e:
            if isinstance(e, httpx.TimeoutException) or clock.monotonic() - start >= SLOW:
                _rest["until"] = clock.monotonic() + REST
            raise


def client() -> httpx.Client:
    s = get_settings()
    return OneClient(base_url=s.one_feed_url.rstrip("/"), timeout=httpx.Timeout(30, connect=5),
                     headers={"Authorization": f"Bearer {s.one_feed_key}"})
