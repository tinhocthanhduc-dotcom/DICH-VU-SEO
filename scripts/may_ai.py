#!/usr/bin/env python3
"""Máy viết bài trên Z2 cho app Marketing: Codex (gói ChatGPT) hoặc Claude Code (gói Claude), không tốn API.

Chạy trên máy Z2 (không chạy trong Docker), chỉ dùng thư viện có sẵn của Python. Mỗi máy một dòng cron, 5 phút:
    */5 * * * * python3 ~/DICH-VU-SEO/scripts/may_ai.py --may codex >> ~/may-ai-codex.log 2>&1
    */5 * * * * python3 ~/DICH-VU-SEO/scripts/may_ai.py --may claude >> ~/may-ai-claude.log 2>&1
Mỗi lần chạy hỏi app có bài nào giao cho máy này mỗi 30 giây trong ~4,5 phút, đưa yêu cầu cho `codex exec`
(chỉ đọc) hoặc `claude -p`, rồi gửi bài về app. Bài về ở trạng thái Có nháp, người vẫn phải duyệt như thường.
Máy codex còn nhận việc vẽ ảnh nền (scripts/ve_anh_z2.py), máy claude thì không vì Claude không vẽ được ảnh.
Cả hai máy nhận việc chữ của Xưởng ảnh (khách dùng máy nào thì máy đó làm): soạn chữ, chọn ảnh; xem ảnh đã ghép để soát lỗi.

Khóa đọc từ ~/.dichvuseo-ai-key (chmod 600), trùng với AI_WORKER_KEY trong deploy/.env.
App ở http://127.0.0.1:8020 (đổi bằng SEO_AI_URL). Xem docs/MAY-VIET-BAI.md.
"""
import argparse
import base64
import fcntl
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

try:  # chạy bằng `python3 scripts/may_ai.py` hoặc import trong test
    import dung_video_z2
    import ve_anh_z2
except ImportError:
    from scripts import dung_video_z2, ve_anh_z2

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
            sys.exit(f"Chưa có khóa: lưu khóa AI_WORKER_KEY vào {path} (chmod 600). Xem docs/MAY-VIET-BAI.md.")
    return raw


class LoiApp(Exception):
    def __init__(self, code, message):
        super().__init__(f"Lỗi {code}: {message}")
        self.code = code


def call(method, path, body=None, claim=""):
    url = os.environ.get("SEO_AI_URL", "http://127.0.0.1:8020").rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": "Bearer " + _key(), "Content-Type": "application/json", "Accept": "application/json"}
    if claim:  # mã giữ chỗ của việc (Đợt 4): app từ chối kết quả nếu việc đã giao cho lượt khác
        headers["X-Claim"] = claim
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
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


def _url(path):
    return os.environ.get("SEO_AI_URL", "http://127.0.0.1:8020").rstrip("/") + path


def _loi_http(exc):
    try:
        message = json.loads(exc.read()).get("message", exc.reason)
    except ValueError:
        message = exc.reason
    return LoiApp(exc.code, message)


def tai_file(path, dest):
    """Tải một file (bộ kịch bản dựng video) từ app về dest, đọc từng khúc, không giữ cả file trong bộ nhớ."""
    req = urllib.request.Request(_url(path), headers={"Authorization": "Bearer " + _key()})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as f:
            shutil.copyfileobj(resp, f, 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raise _loi_http(exc) from exc
    except urllib.error.URLError as exc:
        raise LoiApp(0, f"Không kết nối được app: {exc.reason}") from exc


def gui_file(path, file, claim=""):
    """Gửi file thô (MP4 đã dựng) về app, kèm mã giữ chỗ."""
    headers = {"Authorization": "Bearer " + _key(), "Content-Type": "video/mp4", "Accept": "application/json"}
    if claim:
        headers["X-Claim"] = claim
    req = urllib.request.Request(_url(path), data=Path(file).read_bytes(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        raise _loi_http(exc) from exc
    except urllib.error.URLError as exc:
        raise LoiApp(0, f"Không kết nối được app: {exc.reason}") from exc


def _tim(ten, bien):
    found = os.environ.get(bien) or shutil.which(ten)
    if found:
        return found
    for p in (HOME / ".local/bin" / ten, HOME / ".npm-global/bin" / ten, HOME / ".claude/local" / ten,
              Path("/usr/local/bin") / ten, Path("/usr/bin") / ten):
        if p.exists():
            return str(p)
    nvm = sorted((HOME / ".nvm/versions/node").glob(f"*/bin/{ten}"))
    return str(nvm[-1]) if nvm else None


def hoi_claude(lenh: str, thu_muc: Path, anh: Path | None = None) -> str:
    """Claude Code chạy một lần (claude -p), dùng gói Claude đã đăng nhập. Bỏ ANTHROPIC_API_KEY để không bị tính tiền API.

    anh: file ảnh trong thu_muc cần xem (soát ảnh): chỉ cho phép công cụ đọc file.
    """
    exe = _tim("claude", "SEO_CLAUDE_BIN")
    if not exe:
        raise RuntimeError("Không thấy lệnh claude trên máy chủ.")
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    cmd = [exe, "-p", "--output-format", "text"] + shlex.split(os.environ.get("SEO_CLAUDE_THEM", ""))
    if anh is not None:
        cmd += ["--allowedTools", "Read"]
    try:
        kq = subprocess.run(cmd, input=DAN_DAU + lenh, text=True, capture_output=True, cwd=thu_muc, env=env,
                            timeout=CHO_GIAY)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"claude chạy quá {CHO_GIAY} giây") from exc
    tra_loi = (kq.stdout or "").strip()
    if kq.returncode != 0 or not tra_loi:
        duoi = (kq.stderr or kq.stdout or "").strip().splitlines()[-3:]
        raise RuntimeError(f"claude thoát mã {kq.returncode}: " + " | ".join(duoi)[:250])
    return tra_loi


def codex_bin():
    return _tim("codex", "SEO_CODEX_BIN")


def hoi_codex(lenh: str, thu_muc: Path, anh: Path | None = None) -> str:
    exe = codex_bin()
    if not exe:
        raise RuntimeError("Không thấy lệnh codex trên máy chủ.")
    with tempfile.NamedTemporaryFile("r", suffix=".txt", dir=thu_muc, delete=False) as f:
        ra = Path(f.name)
    try:
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-o", str(ra)]
        cmd += shlex.split(os.environ.get("SEO_CODEX_THEM", ""))
        if anh is not None:  # soát ảnh: đính kèm ảnh cho Codex xem
            cmd += ["-i", str(anh)]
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


MAY = {"codex": hoi_codex, "claude": hoi_claude}
BAO_SONG_GIAY = int(os.environ.get("SEO_BAO_SONG_GIAY", "60"))


class GiuCho:
    """Trong lúc AI làm một lô việc, mỗi phút báo app "còn đang làm" (POST /ai/giu-cho) cho từng việc chưa xong,
    kể cả việc đang xếp hàng sau, để không việc nào mất giữ chỗ khi việc trước chạy lâu.

    App trả 409 (việc đã giao lại cho lượt khác) thì ghi claim vào `mat`; kết quả gửi sau đó sẽ bị app từ chối.
    Mạng chập chờn thì ghi log và thử lại phút sau."""

    def __init__(self, ham_goi, claims, ten: str = ""):
        if isinstance(claims, str):
            claims = [claims]
        self.ham_goi, self.ten = ham_goi, ten
        self.con = [c for c in claims if c]
        self.mat: set[str] = set()
        self._khoa = threading.Lock()
        self._dung = threading.Event()
        self._luong = None

    def __enter__(self):
        if self.con:
            self._luong = threading.Thread(target=self._chay, daemon=True)
            self._luong.start()
        return self

    def xong(self, claim: str) -> None:
        with self._khoa:
            if claim in self.con:
                self.con.remove(claim)

    def bao_mot_lan(self) -> None:
        with self._khoa:
            claims = list(self.con)
        for claim in claims:
            try:
                self.ham_goi("POST", "/ai/giu-cho", {}, claim=claim)
            except LoiApp as exc:
                if exc.code == 409:
                    self.mat.add(claim)
                    self.xong(claim)
                    log(f"{self.ten}: một việc mất giữ chỗ ({exc}), kết quả việc đó sẽ bị bỏ")
                else:
                    log(f"{self.ten}: báo sống lỗi ({exc}), thử lại sau")

    def _chay(self):
        while not self._dung.wait(BAO_SONG_GIAY):
            self.bao_mot_lan()

    def __exit__(self, *exc):
        self._dung.set()
        if self._luong is not None:
            self._luong.join(timeout=5)
        return False


def _gui(path, body, claim):
    """Gửi kết quả / lỗi; chỉ kèm claim khi app có cấp (giữ cách gọi cũ cho hàm call giả trong test)."""
    return call("POST", path, body, claim=claim) if claim else call("POST", path, body)


def mot_luot(may: str = "codex") -> int:
    viec = call("GET", f"/ai/viec?may={may}")  # lần hỏi này cũng báo app "máy còn chạy"
    if not viec:
        return 0
    viet = globals()[MAY[may].__name__]  # tra theo tên để test thay được hàm
    thu_muc = HOME / f".dichvuseo-{may}"
    thu_muc.mkdir(mode=0o700, exist_ok=True)
    with GiuCho(globals()["call"], [v.get("claim", "") for v in viec], f"máy {may}") as giu:
        return _lam_lo(viec, giu, lambda v: viet(v["lenh"], thu_muc))


def _lam_lo(viec, giu, lam) -> int:
    xong = 0
    for v in viec:
        ten = f"{v['id']} · {v.get('ten', '')}"
        claim = v.get("claim", "")
        if claim in giu.mat:
            log(f"{ten}: bỏ qua, việc đã giao cho lượt khác")
            continue
        try:
            tra_loi = lam(v)
        except Exception as exc:  # máy lỗi / hết lượt gói: báo app để người bấm viết lại hoặc đổi máy
            log(f"{ten}: không viết được ({exc})")
            try:
                _gui(f"/ai/viec/{v['id']}/loi", {"ly_do": str(exc)[:300]}, claim)
            except LoiApp as e2:
                log(f"{ten}: {e2}")
            continue
        finally:
            giu.xong(claim)
        try:
            _gui(f"/ai/viec/{v['id']}/tra-loi", {"tra_loi": tra_loi}, claim)
            log(f"{ten}: đã gửi bài")
            xong += 1
        except LoiApp as exc:
            log(f"{ten}: app không nhận ({exc})")
    return xong


def _viec_co_anh(goc: str, may: str, nhan: str) -> int:
    """Việc hỏi AI kèm (hoặc không kèm) một ảnh: hỏi {goc}?may=, trả lời về {goc}/<mã>/tra-loi hoặc /loi."""
    viec = call("GET", f"{goc}?may={may}")
    if not viec:
        return 0
    hoi = globals()[MAY[may].__name__]
    thu_muc = HOME / f".dichvuseo-{may}"
    thu_muc.mkdir(mode=0o700, exist_ok=True)
    with GiuCho(globals()["call"], [v.get("claim", "") for v in viec], nhan) as giu:
        return _lam_lo_anh(goc, nhan, viec, giu, hoi, thu_muc)


def _lam_lo_anh(goc, nhan, viec, giu, hoi, thu_muc) -> int:
    xong = 0
    for v in viec:
        ten = f"{nhan} {v['id']} · {v.get('ten', '')}"
        claim = v.get("claim", "")
        if claim in giu.mat:
            log(f"{ten}: bỏ qua, việc đã giao cho lượt khác")
            continue
        anh = None
        try:
            if v.get("anh_base64"):
                anh = thu_muc / Path(v.get("ten_file") or f"anh-{v['id']}.jpg").name
                anh.write_bytes(base64.b64decode(v["anh_base64"]))
            tra_loi = hoi(v["lenh"], thu_muc, anh) if anh else hoi(v["lenh"], thu_muc)
        except Exception as exc:
            log(f"{ten}: không làm được ({exc})")
            try:
                _gui(f"{goc}/{v['id']}/loi", {"ly_do": str(exc)[:300]}, claim)
            except LoiApp as e2:
                log(f"{ten}: {e2}")
            continue
        finally:
            giu.xong(claim)
            if anh is not None:
                anh.unlink(missing_ok=True)
        try:
            _gui(f"{goc}/{v['id']}/tra-loi", {"tra_loi": tra_loi}, claim)
            log(f"{ten}: xong {v.get('loai', '')}")
            xong += 1
        except LoiApp as exc:
            log(f"{ten}: app không nhận ({exc})")
    return xong


def viec_chu_anh(may: str = "codex") -> int:
    """Việc chữ của Xưởng ảnh: soạn chữ / chọn ảnh (KE_HOACH) hoặc xem ảnh đã ghép để soát lỗi (SOAT)."""
    return _viec_co_anh("/ai/anh/chu", may, "ảnh")


def viec_alt(may: str = "codex") -> int:
    """Alt ảnh trên web khách: nhìn ảnh, viết alt; app tự ghi lên web."""
    return _viec_co_anh("/ai/alt/viec", may, "alt")


def viec_bai_trung(may: str = "codex") -> int:
    """Đội AI: đọc 2 bài trùng chủ đề trên web, chọn Gộp / Tách hướng / Bỏ qua (app tự tạo bài viết lại)."""
    return _viec_co_anh("/ai/bai-trung/viec", may, "bài trùng")


def viec_gan_the(may: str = "codex") -> int:
    """Thư viện ảnh/video chụp thật: nhìn ảnh (video thì 3 khung hình), viết mô tả + gắn thẻ để AI tìm đúng ảnh."""
    return _viec_co_anh("/ai/tu-lieu/viec", may, "gắn thẻ")


def viec_video_ngan(may: str = "codex") -> int:
    """Video ngắn Reels/TikTok/Shorts: xem khung hình các clip, soạn tiêu đề, chữ trên hình, caption + hashtag."""
    return _viec_co_anh("/ai/video-ngan/viec", may, "video ngắn")


def viec_danh_gia(may: str = "codex") -> int:
    """Soạn câu trả lời đánh giá Google (bản nháp, người duyệt rồi tự chép lên Google)."""
    return _viec_co_anh("/ai/danh-gia/viec", may, "đánh giá")


def viec_facebook(may: str = "codex") -> int:
    """Bình luận Facebook: phân loại + soạn câu trả lời (app tự gửi câu thường, câu hỏi giá / khiếu nại báo anh)."""
    return _viec_co_anh("/ai/facebook/viec", may, "bình luận Facebook")


def viec_tin_nhan(may: str = "codex") -> int:
    """Tin nhắn Messenger: phân loại + soạn câu trả lời (câu thường app tự gửi trong 24 giờ, hỏi giá / đặt hàng báo anh)."""
    return _viec_co_anh("/ai/facebook/tin-nhan/viec", may, "tin nhắn Messenger")


def viec_soat(may: str = "codex") -> int:
    """Đội AI: soát chéo bài web máy kia vừa viết (chỉ ra lỗi, không viết lại; app quyết định viết lại hay chờ duyệt)."""
    return _viec_co_anh("/ai/soat/viec", may, "soát")


def viec_ke_hoach(may: str = "codex") -> int:
    """Giám đốc AI: soạn bản nháp kế hoạch chiến dịch (Chủ vẫn phải duyệt trong app)."""
    return _viec_co_anh("/ai/chien-dich/viec", may, "kế hoạch")


def viec_nhan_xet(may: str = "codex") -> int:
    """Trợ lý phân tích: 3–5 câu nhận xét cho đề xuất tuần và phiếu chấm chiến dịch (chỉ có số tổng)."""
    return (_viec_co_anh("/ai/nhan-xet/tuan/viec", may, "nhận xét tuần")
            + _viec_co_anh("/ai/nhan-xet/chien-dich/viec", may, "nhận xét cuối kỳ"))


def viec_landing(may: str = "codex") -> int:
    """Soạn landing page chiến dịch (bản nháp, Chủ duyệt rồi app đẩy lên web dạng nháp)."""
    return _viec_co_anh("/ai/landing/viec", may, "landing")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Máy viết bài trên Z2")
    ap.add_argument("--may", choices=sorted(MAY), default="codex")
    may = ap.parse_args(argv).may
    khoa = open(HOME / f".dichvuseo-{may}.lock", "w")
    try:
        fcntl.flock(khoa, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0  # lần chạy trước còn đang viết
    bat_dau = time.monotonic()
    while True:
        try:
            mot_luot(may)
            viec_chu_anh(may)
            viec_alt(may)
            viec_gan_the(may)
            viec_video_ngan(may)
            viec_danh_gia(may)
            viec_facebook(may)
            viec_tin_nhan(may)
            viec_soat(may)
            viec_bai_trung(may)
            viec_ke_hoach(may)
            viec_landing(may)
            viec_nhan_xet(may)
            if may == "codex":  # chỉ Codex vẽ được ảnh (image_gen của gói ChatGPT)
                ve_anh_z2.mot_luot(call, codex_bin(), log, GiuCho)
                dung_video_z2.mot_luot(call, tai_file, gui_file, codex_bin(), log, GiuCho)
        except LoiApp as exc:
            log(str(exc))
            if exc.code in (401, 404):
                return 1  # sai khóa hoặc app chưa bật cổng: thử lại ở lần cron sau
        if time.monotonic() - bat_dau + HOI_GIAY > CHAY_GIAY:
            return 0
        time.sleep(HOI_GIAY)


if __name__ == "__main__":
    sys.exit(main())
