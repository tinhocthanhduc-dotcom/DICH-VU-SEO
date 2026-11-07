#!/usr/bin/env python3
"""Codex trên Z2 viết bài cho app Dịch vụ SEO bằng gói ChatGPT, không tốn phí API.

Chạy trên máy Z2 (không chạy trong Docker), chỉ dùng thư viện có sẵn của Python. Cron gọi mỗi 5 phút:
    */5 * * * * python3 ~/DICH-VU-SEO/scripts/codex_viet_bai.py >> ~/codex-viet-bai.log 2>&1
Mỗi lần chạy hỏi app có bài nào đang chờ mỗi 30 giây trong ~4,5 phút, đưa yêu cầu cho `codex exec` (chỉ đọc,
không sửa file nào), rồi gửi bài về app. Bài về app ở trạng thái Có nháp, người vẫn phải duyệt như thường.

Khóa đọc từ ~/.dichvuseo-ai-key (chmod 600), trùng với AI_WORKER_KEY trong deploy/.env.
App ở http://127.0.0.1:8020 (đổi bằng SEO_AI_URL). Xem docs/CODEX-VIET-BAI.md.
"""
import fcntl
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path.home()
CHO_GIAY = int(os.environ.get("SEO_CODEX_TIMEOUT", "600"))   # một bài tối đa 10 phút
HOI_GIAY = int(os.environ.get("SEO_CODEX_HOI_GIAY", "30"))
CHAY_GIAY = int(os.environ.get("SEO_CODEX_CHAY_GIAY", "270"))  # dừng trước lần cron sau
DAN_DAU = ("Bạn là người viết nội dung marketing. Chỉ trả về bài viết đúng mẫu được yêu cầu ở cuối, không giải thích, "
           "không hỏi lại. Không sửa hay tạo file nào, không chạy lệnh nào.\n\n")


def log(msg):
    print(datetime.now().strftime("%d/%m %H:%M:%S"), msg, flush=True)


def _key():
    raw = os.environ.get("SEO_AI_WORKER_KEY", "").strip()
    if not raw:
        path = HOME / ".dichvuseo-ai-key"
        try:
            raw = path.read_text().strip()
        except OSError:
            sys.exit(f"Chưa có khóa: lưu khóa AI_WORKER_KEY vào {path} (chmod 600). Xem docs/CODEX-VIET-BAI.md.")
    return raw


class LoiApp(Exception):
    def __init__(self, code, message):
        super().__init__(f"Lỗi {code}: {message}")
        self.code = code


def call(method, path, body=None):
    url = os.environ.get("SEO_AI_URL", "http://127.0.0.1:8020").rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + _key(), "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read()).get("message", exc.reason)
        except ValueError:
            message = exc.reason
        raise LoiApp(exc.code, message) from exc
    except urllib.error.URLError as exc:
        raise LoiApp(0, f"Không kết nối được app ở {url}: {exc.reason}") from exc


def codex_bin():
    found = os.environ.get("SEO_CODEX_BIN") or shutil.which("codex")
    if found:
        return found
    for p in (HOME / ".local/bin/codex", HOME / ".npm-global/bin/codex", Path("/usr/local/bin/codex"), Path("/usr/bin/codex")):
        if p.exists():
            return str(p)
    nvm = sorted((HOME / ".nvm/versions/node").glob("*/bin/codex"))
    return str(nvm[-1]) if nvm else None


def hoi_codex(lenh: str, thu_muc: Path) -> str:
    exe = codex_bin()
    if not exe:
        raise RuntimeError("Không thấy lệnh codex trên máy chủ.")
    with tempfile.NamedTemporaryFile("r", suffix=".txt", dir=thu_muc, delete=False) as f:
        ra = Path(f.name)
    try:
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-o", str(ra)]
        cmd += shlex.split(os.environ.get("SEO_CODEX_THEM", ""))
        cmd.append("-")
        kq = subprocess.run(cmd, input=DAN_DAU + lenh, text=True, capture_output=True, cwd=thu_muc, timeout=CHO_GIAY)
        tra_loi = ra.read_text(encoding="utf-8").strip() if ra.exists() else ""
        if kq.returncode != 0 or not tra_loi:
            duoi = (kq.stderr or kq.stdout or "").strip().splitlines()[-3:]
            raise RuntimeError(f"codex thoát mã {kq.returncode}: " + " | ".join(duoi)[:250])
        return tra_loi
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"codex chạy quá {CHO_GIAY} giây") from exc
    finally:
        ra.unlink(missing_ok=True)


def mot_luot() -> int:
    viec = call("GET", "/ai/viec")  # lần hỏi này cũng báo app "Codex còn chạy"
    if not viec:
        return 0
    thu_muc = HOME / ".dichvuseo-codex"
    thu_muc.mkdir(mode=0o700, exist_ok=True)
    xong = 0
    for v in viec:
        ten = f"{v['id']} · {v.get('ten', '')}"
        try:
            tra_loi = hoi_codex(v["lenh"], thu_muc)
        except Exception as exc:  # Codex lỗi / hết lượt: báo app để người bấm nhờ lại hoặc chép tay
            log(f"{ten}: không viết được ({exc})")
            try:
                call("POST", f"/ai/viec/{v['id']}/loi", {"ly_do": str(exc)[:300]})
            except LoiApp as e2:
                log(f"{ten}: {e2}")
            continue
        try:
            call("POST", f"/ai/viec/{v['id']}/tra-loi", {"tra_loi": tra_loi})
            log(f"{ten}: đã gửi bài")
            xong += 1
        except LoiApp as exc:
            log(f"{ten}: app không nhận ({exc})")
    return xong


def main() -> int:
    khoa = open(HOME / ".dichvuseo-codex.lock", "w")
    try:
        fcntl.flock(khoa, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0  # lần chạy trước còn đang viết
    bat_dau = time.monotonic()
    while True:
        try:
            mot_luot()
        except LoiApp as exc:
            log(str(exc))
            if exc.code in (401, 404):
                return 1  # sai khóa hoặc app chưa bật cổng: thử lại ở lần cron sau
        if time.monotonic() - bat_dau + HOI_GIAY > CHAY_GIAY:
            return 0
        time.sleep(HOI_GIAY)


if __name__ == "__main__":
    sys.exit(main())
