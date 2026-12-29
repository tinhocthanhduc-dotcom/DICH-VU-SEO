"""BYOK (B31): bộ nối nhà cung cấp AI. Mỗi nhà cung cấp một adapter cùng giao diện (SAD 6.5):

    generate(secret, model, prompt, tier, max_tokens, image=None) -> Result(text, tokens_in, tokens_out)
    check(secret, models) -> None   (lỗi thì ném ProviderError)

Khóa gốc chỉ đi qua tham số `secret`, không lưu vào biến toàn cục, không ghi log. Lời báo lỗi trả ra đã được lọc
(`scrub`) để không lộ khóa dù nhà cung cấp có lặp lại khóa trong thông báo.

Nhà cung cấp đầu tiên: Anthropic (SDK chính thức `anthropic`). Thêm nhà cung cấp: viết một lớp có `generate`/`check`,
đăng ký vào ADAPTERS và AI_PROVIDERS (app/models/growth.py).
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

# Loại lỗi để router quyết định: KEY_LOI (khóa sai / không có quyền / model sai) -> khóa LOI, việc chờ khóa;
# HET_HAN_MUC (hết tiền / hết hạn mức tài khoản) -> khóa HET_HAN_MUC; TAM_THOI (mạng, quá tải, 429) -> thử lại sau;
# TU_CHOI (AI từ chối nội dung) và KHAC -> lượt lỗi, người xem.
ERROR_KINDS = ("KEY_LOI", "HET_HAN_MUC", "TAM_THOI", "TU_CHOI", "KHAC")


class ProviderError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind if kind in ERROR_KINDS else "KHAC"
        self.message = message


@dataclass
class Result:
    text: str
    tokens_in: int
    tokens_out: int


def scrub(text: str, secret: str) -> str:
    """Bỏ khóa (và mọi đoạn dài 12+ ký tự của khóa) khỏi chuỗi trước khi lưu / hiện."""
    text = str(text or "")
    if secret:
        text = text.replace(secret, "***")
        for i in range(0, max(0, len(secret) - 12) + 1, 6):
            text = text.replace(secret[i:i + 12], "***")
    return text[:500]


class Anthropic:
    name = "ANTHROPIC"
    # Gợi ý khi thêm khóa (SAD 6.6: rẻ cho alt/chữ ảnh, vừa cho bài, mạnh cho kế hoạch / soát chéo). Khách đổi được.
    default_models = {"RE": "claude-haiku-5-5", "VUA": "claude-sonnet-5-5", "MANH": "claude-opus-5-5"}
    effort = {"RE": "low", "VUA": "medium", "MANH": "high"}
    # Model có tầng dự phòng phía máy chủ khi bị từ chối nhầm (server-side fallback).
    fallback_models = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}

    def _client(self, secret: str):
        import anthropic  # nạp khi dùng: web không cần thư viện này để chạy
        return anthropic.Anthropic(api_key=secret, max_retries=1, timeout=900.0)

    def _error(self, exc: Exception, secret: str) -> ProviderError:
        import anthropic
        msg = scrub(getattr(exc, "message", "") or str(exc) or type(exc).__name__, secret)
        if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
            return ProviderError("KEY_LOI", f"Khóa bị từ chối: {msg}")
        if isinstance(exc, anthropic.NotFoundError):
            return ProviderError("KEY_LOI", f"Không có model này với khóa đã nhập: {msg}")
        if isinstance(exc, anthropic.RateLimitError):
            return ProviderError("TAM_THOI", f"Nhà cung cấp giới hạn tốc độ (429): {msg}")
        if isinstance(exc, anthropic.BadRequestError):
            low = msg.lower()
            if "credit" in low or "billing" in low or "balance" in low:
                return ProviderError("HET_HAN_MUC", f"Tài khoản nhà cung cấp hết tiền / hết hạn mức: {msg}")
            return ProviderError("KHAC", f"Yêu cầu bị từ chối: {msg}")
        if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError, anthropic.InternalServerError)):
            return ProviderError("TAM_THOI", f"Lỗi mạng / nhà cung cấp bận: {msg}")
        if isinstance(exc, anthropic.APIStatusError) and exc.status_code >= 500:
            return ProviderError("TAM_THOI", f"Nhà cung cấp lỗi {exc.status_code}: {msg}")
        return ProviderError("KHAC", msg)

    def check(self, secret: str, models: dict) -> None:
        """Kiểm khóa bằng cách hỏi thông tin từng model đã chọn (không tốn token)."""
        import anthropic
        client = self._client(secret)
        try:
            for model in sorted({m for m in models.values() if m}):
                client.models.retrieve(model)
        except anthropic.APIError as exc:
            raise self._error(exc, secret) from None

    def generate(self, secret: str, model: str, prompt: str, tier: str, max_tokens: int,
                 image: bytes | None = None, media_type: str = "image/jpeg") -> Result:
        import anthropic
        content: list[dict] = []
        if image:
            content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                        "data": base64.standard_b64encode(image).decode()}})
        content.append({"type": "text", "text": prompt})
        kwargs = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}],
                  "output_config": {"effort": self.effort.get(tier, "medium")}}
        client = self._client(secret)
        try:
            if model in self.fallback_models:
                with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                                                 **kwargs) as stream:
                    msg = stream.get_final_message()
            else:
                with client.messages.stream(**kwargs) as stream:
                    msg = stream.get_final_message()
        except anthropic.APIError as exc:
            raise self._error(exc, secret) from None
        if msg.stop_reason == "refusal":
            raise ProviderError("TU_CHOI", "AI từ chối yêu cầu này (bộ lọc an toàn của nhà cung cấp).")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
        if msg.stop_reason == "max_tokens":
            raise ProviderError("KHAC", f"Kết quả bị cắt vì vượt {max_tokens} token đầu ra.")
        if not text:
            raise ProviderError("KHAC", "AI không trả chữ nào.")
        usage = msg.usage
        tokens_in = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        return Result(text, tokens_in, usage.output_tokens or 0)


ADAPTERS: dict[str, object] = {"ANTHROPIC": Anthropic()}


def adapter(provider: str):
    a = ADAPTERS.get(provider)
    if a is None:
        raise ProviderError("KEY_LOI", f"Chưa có bộ nối cho nhà cung cấp {provider}.")
    return a
