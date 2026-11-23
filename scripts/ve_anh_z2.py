"""Phần vẽ ảnh nền của máy AI trên Z2: Codex vẽ bằng công cụ image_gen của gói ChatGPT (không tốn phí API).

Chỉ chạy với máy Codex (scripts/may_ai.py --may codex gọi `mot_luot` mỗi lần hỏi việc). Mỗi việc một thư mục tạm
riêng, Codex chỉ được ghi trong thư mục đó; ảnh gửi về app dạng base64, app tự ghép chữ, logo, hotline theo mẫu.
Chỉ dùng thư viện chuẩn của Python.
"""
import base64
import os
import shlex
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

HOME = Path.home()
CHO_GIAY = int(os.environ.get("SEO_CODEX_VE_TIMEOUT", "600"))  # một ảnh tối đa 10 phút
DUOI_ANH = (".png", ".jpg", ".jpeg", ".webp")
TOI_DA_BYTE = 15 * 1024 * 1024
TOI_DA_SVG = 300_000


def _chay(exe: str, lenh: str, thu_muc: Path) -> subprocess.CompletedProcess:
    cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "--color", "never", "-C", str(thu_muc)]
    cmd += shlex.split(os.environ.get("SEO_CODEX_THEM", ""))
    cmd.append("-")
    try:
        return subprocess.run(cmd, input=lenh, text=True, capture_output=True, cwd=thu_muc, timeout=CHO_GIAY)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"codex vẽ quá {CHO_GIAY} giây") from exc


def _ly_do(kq: subprocess.CompletedProcess, thu_muc: Path, mac_dinh: str) -> str:
    """Lý do Codex tự ghi ở loi.txt (vd. image_gen từ chối), không có thì lấy vài dòng cuối, bỏ dòng đếm token."""
    loi = thu_muc / "loi.txt"
    if loi.is_file():
        chu = " ".join(loi.read_text(errors="replace").split())[:250]
        if chu:
            return chu
    dong = [d for d in (kq.stderr or kq.stdout or "").strip().splitlines()
            if d.strip() and "tokens used" not in d.lower() and not d.strip().replace(",", "").replace(".", "").isdigit()]
    return f"{mac_dinh} (mã {kq.returncode}): " + " | ".join(dong[-3:])[:250]


def ve_so_do(exe: str, lenh: str, thu_muc: Path) -> str:
    """Việc kiểu "svg": Codex viết so-do.svg (không dùng image_gen), trả về chữ SVG để app tự vẽ ra PNG."""
    kq = _chay(exe, lenh, thu_muc)
    svg = sorted(p for p in thu_muc.iterdir() if p.suffix.lower() == ".svg" and p.stat().st_size > 50)
    if not svg:
        raise RuntimeError(_ly_do(kq, thu_muc, "codex không viết ra sơ đồ"))
    if svg[0].stat().st_size > TOI_DA_SVG:
        raise RuntimeError("sơ đồ Codex viết quá lớn (trên 300 KB)")
    return svg[0].read_text(errors="replace")


def ve(exe: str, lenh: str, thu_muc: Path) -> Path:
    """Cho Codex vẽ trong thư mục riêng. Codex quên lưu ảnh ra thư mục thì lấy ảnh nó vừa tạo trong
    ~/.codex/generated_images."""
    bat_dau = datetime.now().timestamp()
    kq = _chay(exe, lenh, thu_muc)
    anh = sorted(p for p in thu_muc.iterdir() if p.suffix.lower() in DUOI_ANH and p.stat().st_size > 1000)
    if not anh:
        sinh = HOME / ".codex" / "generated_images"
        if sinh.exists():
            anh = sorted((p for p in sinh.rglob("*") if p.is_file() and p.suffix.lower() in DUOI_ANH
                          and p.stat().st_mtime >= bat_dau - 5), key=lambda p: p.stat().st_mtime)
    if not anh:
        raise RuntimeError(_ly_do(kq, thu_muc, "codex không tạo ra ảnh"))
    if anh[0].stat().st_size > TOI_DA_BYTE:
        raise RuntimeError("ảnh Codex vẽ quá lớn (trên 15 MB)")
    return anh[0]


def mot_luot(call, exe: str | None, log, giu_cho=None) -> int:
    """Hỏi app việc vẽ ảnh, vẽ từng việc, gửi ảnh về. `call(method, path, body)` là hàm gọi app của may_ai.py.
    Lần hỏi này cũng báo app "Codex vẽ ảnh còn chạy". giu_cho: lớp GiuCho của may_ai (báo sống mỗi phút khi vẽ)."""
    viec = call("GET", "/ai/anh/viec")
    if not viec:
        return 0
    goc = HOME / ".dichvuseo-ve-anh"
    goc.mkdir(mode=0o700, exist_ok=True)
    xong = 0
    for v in viec:
        ten = f"vẽ ảnh {v['id']} · {v.get('ten', '')}"
        thu_muc = Path(tempfile.mkdtemp(prefix=f"ve-{v['id']}-", dir=goc))
        claim = v.get("claim", "")
        kem = {"claim": claim} if claim else {}  # mã giữ chỗ (Đợt 4); app bản cũ không cấp thì gọi như trước
        try:
            if not exe:
                raise RuntimeError("Không thấy lệnh codex trên máy chủ.")
            lam = ve_so_do if v.get("kieu") == "svg" else ve
            if giu_cho is not None and claim:
                with giu_cho(call, claim, ten):
                    kq = lam(exe, v["lenh"], thu_muc)
            else:
                kq = lam(exe, v["lenh"], thu_muc)
            gui = {"svg": kq} if isinstance(kq, str) else {"anh_base64": base64.b64encode(kq.read_bytes()).decode()}
            call("POST", f"/ai/anh/viec/{v['id']}/anh", gui, **kem)
            log(f"{ten}: đã gửi ảnh")
            xong += 1
        except Exception as exc:  # Codex lỗi / hết lượt vẽ / app không nhận: báo app để anh bấm vẽ lại
            log(f"{ten}: không vẽ được ({exc})")
            try:
                call("POST", f"/ai/anh/viec/{v['id']}/loi", {"ly_do": str(exc)[:300]}, **kem)
            except Exception as e2:
                log(f"{ten}: {e2}")
        finally:
            shutil.rmtree(thu_muc, ignore_errors=True)
    return xong
