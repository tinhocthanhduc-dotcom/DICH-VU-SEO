"""BYOK (B31): máy gọi API bằng khóa AI riêng của khách. Chạy trong Docker trên Z2 (dịch vụ `ai-api`):

    python -m app.api_worker          # chạy mãi, mỗi HOI_GIAY hỏi việc một lần
    python -m app.api_worker --mot-lan

Nhận đúng những việc mà máy gói đăng nhập không được nhận: khách đặt chính sách BYOK và có khóa đã kiểm tra được.
Dùng chung đường đi với máy trên Z2 (take → ai_runs.taken → submitted / failed), chỉ khác làn (ai_gate.api_lane):
cùng giữ chỗ ngân sách, cùng claim + báo sống, cùng kiểm kết quả trước khi lưu. Không có khóa dùng được thì việc nằm
chờ (CHO_KEY), không bao giờ chuyển sang gói đăng nhập hay khóa khác.

Khóa giải mã ngay trước khi gọi, chỉ nằm trong bộ nhớ của lượt gọi; không ghi log. Bản thử (SEO_ENV=staging) không
gọi nhà cung cấp thật.
"""
from __future__ import annotations

import argparse
import base64
import logging
import sys
import threading
import time

from . import ai_gate, ai_keys, ai_runs
from .ai_providers import ProviderError, adapter
from .config import get_settings
from .db import new_session
from .errors import BusinessError
from .models import AiRun, Client

log = logging.getLogger("api_worker")
HOI_GIAY = 30
MAYS = ("codex", "claude")  # máy được giao ghi trong dữ liệu; làn API nhận việc của cả hai
DAN_DAU = ("Bạn là người viết nội dung marketing. Chỉ trả về kết quả đúng mẫu được yêu cầu ở cuối, không giải thích, "
           "không hỏi lại.\n\n")
ERROR_CLASS = {"KEY_LOI": "CAN_NGUOI", "HET_HAN_MUC": "HET_LUOT", "TAM_THOI": "TAM_THOI", "TU_CHOI": "MAY_LOI",
               "KHAC": "MAY_LOI"}


def handlers() -> dict:
    """Loại việc -> (take(session, may), submit(session, id, text), fail(session, id, reason))."""
    from . import (alt_seo, analyst_ai, campaign_ai, campaign_landing, content, cross_check, dup_fix, facebook_comments, facebook_messages,
                   media_tagging, review_replies, short_video, studio_auto)
    return {
        "VIET_BAI": (content.ai_take_jobs, content.ai_submit, content.ai_fail),
        "SOAT_CHEO": (cross_check.take, cross_check.submit, cross_check.fail),
        "KE_HOACH_CD": (campaign_ai.take, campaign_ai.submit, campaign_ai.fail),
        "LANDING_CD": (campaign_landing.take, campaign_landing.submit, campaign_landing.fail),
        "NHAN_XET_TUAN": (analyst_ai.take_week, analyst_ai.submit_week, analyst_ai.fail_week),
        "NHAN_XET_CD": (analyst_ai.take_campaign, analyst_ai.submit_campaign, analyst_ai.fail_campaign),
        "ALT": (alt_seo.take, alt_seo.submit, alt_seo.fail),
        "TRA_LOI_DANH_GIA": (review_replies.take, review_replies.submit, review_replies.fail),
        "CHU_ANH": (studio_auto.take, studio_auto.submit, studio_auto.fail),
        "TRA_LOI_FB": (facebook_comments.take, facebook_comments.submit, facebook_comments.fail),
        "TRA_LOI_TIN": (facebook_messages.take, facebook_messages.submit, facebook_messages.fail),
        "PHAN_LOAI_TRUNG": (dup_fix.take, dup_fix.submit, dup_fix.fail),
        "GAN_THE": (media_tagging.take, media_tagging.submit, media_tagging.fail),
        "VIDEO_NGAN": (short_video.take, short_video.submit, short_video.fail),
    }


class _KeepAlive:
    """Báo sống cho mọi claim của lô (mỗi phút) trong lúc gọi API, bằng phiên DB riêng (luồng riêng)."""

    def __init__(self, claims: list[str], every: float = 60.0):
        self.claims = {c for c in claims if c}
        self.every = every
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def done(self, claim: str) -> None:
        self.claims.discard(claim)

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            for claim in list(self.claims):
                with new_session() as s:
                    try:
                        ai_runs.heartbeat(s, claim)
                    except BusinessError:
                        self.claims.discard(claim)

    def __enter__(self):
        if self.claims:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        return False


def _image(job: dict) -> tuple[bytes | None, str]:
    if not job.get("anh_base64"):
        return None, ""
    name = (job.get("ten_file") or "").lower()
    media = "image/png" if name.endswith(".png") else "image/webp" if name.endswith(".webp") else "image/jpeg"
    return base64.b64decode(job["anh_base64"]), media


def _do_job(session, kind: str, job: dict, submit, fail, creds: dict) -> bool:
    ref, claim = int(job["id"]), job.get("claim", "")
    tier = ai_keys.KIND_TIER[kind]
    client_id = ai_runs._client_of(session, kind, ref)
    cred = creds.get(client_id)
    if cred is None:  # khóa bị tắt / lỗi giữa lúc nhận việc và lúc gọi
        why = "Không còn khóa API dùng được cho việc này."
        ai_runs.failed(session, kind, ref, lambda: fail(session, ref, why), why, claim=claim, error_class="CAN_NGUOI")
        return False
    model = cred.models.get(tier, "")
    image, media = _image(job)
    prompt = DAN_DAU + job["lenh"] + (f"\n\n(Ảnh {job.get('ten_file', '')} đính kèm trong tin này.)" if image else "")
    try:
        result = adapter(cred.provider).generate(ai_keys._secret(cred), model, prompt, tier, ai_keys.MAX_OUT[kind],
                                                 image=image, media_type=media or "image/jpeg")
    except ProviderError as e:
        if e.kind in ("KEY_LOI", "HET_HAN_MUC"):
            ai_keys.mark(session, cred, "LOI" if e.kind == "KEY_LOI" else "HET_HAN_MUC", e.message)
            session.commit()
        ai_runs.failed(session, kind, ref, lambda: fail(session, ref, e.message), e.message, claim=claim,
                       error_class=ERROR_CLASS[e.kind])
        log.warning("%s %s: %s", kind, ref, e.message)
        return False
    run = session.query(AiRun).filter(AiRun.claim_token == claim).one_or_none() if claim else None
    if run is not None:  # ghi token + chi phí ước tính trước khi đối soát ngân sách (finished → settle)
        run.tokens_in, run.tokens_out = result.tokens_in, result.tokens_out
        run.cost_vnd = ai_keys.cost_vnd(ai_keys.price(session, cred.provider, model), result.tokens_in,
                                        result.tokens_out)
        session.commit()
    try:
        ai_runs.submitted(session, kind, ref, lambda: submit(session, ref, result.text), result.text, claim=claim)
    except BusinessError as e:
        log.warning("%s %s: app không nhận kết quả (%s)", kind, ref, e.message)
        return False
    return True


def run_once(session) -> int:
    """Một vòng: mỗi loại việc, mỗi máy được giao, nhận việc ở làn API, gọi nhà cung cấp, trả kết quả. Trả số việc xong."""
    if get_settings().is_staging:
        return 0
    done = 0
    try:  # Gemini vẽ ảnh đại diện / ảnh FB bằng khóa công ty (app/gemini_images.py); không có khóa thì bỏ qua
        from . import gemini_images
        done += gemini_images.run_once(session)
    except Exception:  # noqa: BLE001
        session.rollback()
        log.exception("gemini vẽ ảnh")
    for kind, (take, submit, fail) in handlers().items():
        tier = ai_keys.KIND_TIER[kind]
        for may in MAYS:
            creds: dict[int, object] = {}

            def credential_of(client_id, _creds=creds, _tier=tier):
                client = session.get(Client, client_id) if client_id else None
                cred = ai_keys.for_tier(session, client, _tier) if client else None
                _creds[client_id] = cred
                return (cred.id, cred.models.get(_tier, "")) if cred else (None, "")

            with ai_gate.api_lane():
                jobs = take(session, may)
            if not jobs:
                continue
            jobs = ai_runs.taken(session, kind, jobs, "api", provider="API", credential_of=credential_of)
            with _KeepAlive([j.get("claim", "") for j in jobs]) as keep:
                for job in jobs:
                    try:
                        done += _do_job(session, kind, job, submit, fail, creds)
                    except Exception:  # noqa: BLE001 - một việc lỗi không làm dừng cả vòng
                        session.rollback()
                        log.exception("%s %s", kind, job.get("id"))
                    finally:
                        keep.done(job.get("claim", ""))
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Máy gọi API AI bằng khóa riêng của khách (BYOK)")
    ap.add_argument("--mot-lan", action="store_true", help="chạy một vòng rồi thoát")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # không in URL/headers từng yêu cầu
    logging.getLogger("anthropic").setLevel(logging.WARNING)
    if get_settings().is_staging:
        log.info("Bản thử: không gọi nhà cung cấp AI thật.")
        if args.mot_lan:
            return 0
    while True:
        try:
            with new_session() as s:
                n = run_once(s)
            if n:
                log.info("xong %s việc", n)
        except Exception:  # noqa: BLE001
            log.exception("vòng lỗi")
        if args.mot_lan:
            return 0
        time.sleep(HOI_GIAY)


if __name__ == "__main__":
    sys.exit(main())
