"""Xưởng dựng video của máy Codex trên Z2 (19/12/2026): dựng MP4 từ bộ kịch bản người tải lên app Marketing.

may_ai.py --may codex gọi `mot_luot` mỗi lần hỏi việc. Mỗi việc một thư mục tạm riêng dưới ~/.dichvuseo-dung-video:
    vao/   bộ kịch bản tải từ app (JSON, ảnh, clip, nhạc, logo thật)
    fonts/ font Be Vietnam Pro chép từ repo
    ra/    Codex ghi video.mp4 + ghi-chu.txt
Codex chạy `codex exec --sandbox workspace-write` trong thư mục đó: chỉ ghi được trong thư mục việc, không có mạng
(mặc định của sandbox), không đụng app / database. Xong thì gửi MP4 về app; app kiểm khung + độ dài, nén, đưa vào
Chờ duyệt như video thành phẩm tải tay. Chỉ dùng thư viện chuẩn của Python.

Cần trên Z2 (máy thật, ngoài Docker): ffmpeg + ffprobe, python3 + Pillow (tùy chọn python3-opencv để ghép logo bám
chuyển động). Xem docs/VIDEO-NGAN.md mục "Dựng theo kịch bản bằng Codex".
"""
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

HOME = Path.home()
GOC = Path(__file__).resolve().parent.parent
CHO_GIAY = int(os.environ.get("SEO_CODEX_DUNG_TIMEOUT", "1800"))  # một video tối đa 30 phút
TOI_DA_BYTE = 600 * 1024 * 1024
TOI_THIEU_BYTE = 20 * 1024


def _chay(exe: str, lenh: str, thu_muc: Path) -> subprocess.CompletedProcess:
    cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "--color", "never", "-C", str(thu_muc)]
    cmd += shlex.split(os.environ.get("SEO_CODEX_THEM", ""))
    cmd.append("-")
    try:
        return subprocess.run(cmd, input=lenh, text=True, capture_output=True, cwd=thu_muc, timeout=CHO_GIAY)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"codex dựng quá {CHO_GIAY // 60} phút") from exc


def _ly_do(kq: subprocess.CompletedProcess, thu_muc: Path) -> str:
    loi = thu_muc / "loi.txt"
    if loi.is_file():
        chu = " ".join(loi.read_text(errors="replace").split())[:250]
        if chu:
            return chu
    dong = [d for d in (kq.stderr or kq.stdout or "").strip().splitlines()
            if d.strip() and "tokens used" not in d.lower() and not d.strip().replace(",", "").replace(".", "").isdigit()]
    return f"codex không dựng ra video (mã {kq.returncode}): " + " | ".join(dong[-3:])[:250]


def chuan_bi(thu_muc: Path, ten_file: list[str], tai_ve) -> None:
    """Tải bộ kịch bản về vao/, chép font vào fonts/, tạo ra/."""
    vao = thu_muc / "vao"
    vao.mkdir()
    (thu_muc / "ra").mkdir()
    for ten in ten_file:
        ten = Path(ten).name  # app đã làm sạch tên; chặn thêm đường dẫn lạ
        if ten:
            tai_ve(ten, vao / ten)
    fonts = GOC / "app" / "fonts"
    if fonts.is_dir():
        shutil.copytree(fonts, thu_muc / "fonts")


def dung(exe: str, lenh: str, thu_muc: Path) -> tuple[Path, str]:
    kq = _chay(exe, lenh, thu_muc)
    video = thu_muc / "ra" / "video.mp4"
    if not video.is_file() or video.stat().st_size < TOI_THIEU_BYTE:
        raise RuntimeError(_ly_do(kq, thu_muc))
    if video.stat().st_size > TOI_DA_BYTE:
        raise RuntimeError("video Codex dựng quá lớn (trên 600 MB)")
    ghi = thu_muc / "ra" / "ghi-chu.txt"
    return video, (" ".join(ghi.read_text(errors="replace").split())[:600] if ghi.is_file() else "")


def mot_luot(call, tai_file, gui_file, exe: str | None, log, giu_cho=None) -> int:
    """Hỏi app việc dựng video, dựng từng việc, gửi MP4 về.
    call(method, path, body, claim=) gọi JSON; tai_file(path, dest) tải file; gui_file(path, file, claim) gửi file thô."""
    viec = call("GET", "/ai/video-dung/viec?may=codex")
    if not viec:
        return 0
    goc = HOME / ".dichvuseo-dung-video"
    goc.mkdir(mode=0o700, exist_ok=True)
    xong = 0
    for v in viec:
        ten = f"dựng video {v['id']} · {v.get('ten', '')}"
        thu_muc = Path(tempfile.mkdtemp(prefix=f"dung-{v['id']}-", dir=goc))
        claim = v.get("claim", "")
        kem = {"claim": claim} if claim else {}
        try:
            if not exe:
                raise RuntimeError("Không thấy lệnh codex trên máy chủ.")
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                raise RuntimeError("Z2 (máy thật) chưa cài ffmpeg: chạy sudo apt install ffmpeg")

            def lam():
                chuan_bi(thu_muc, v.get("files") or [],
                         lambda t, dest: tai_file(f"/ai/video-dung/viec/{v['id']}/file/{t}", dest))
                return dung(exe, v["lenh"], thu_muc)

            if giu_cho is not None and claim:
                with giu_cho(call, claim, ten):
                    video, ghi = lam()
            else:
                video, ghi = lam()
            from urllib.parse import quote
            gui_file(f"/ai/video-dung/viec/{v['id']}/video?ghi_chu={quote(ghi)}", video, claim)
            log(f"{ten}: đã gửi video ({video.stat().st_size // 1024} KB)")
            xong += 1
        except Exception as exc:  # Codex lỗi / hết lượt / thiếu ffmpeg: báo app, người xem lý do ở trang video
            log(f"{ten}: không dựng được ({exc})")
            try:
                call("POST", f"/ai/video-dung/viec/{v['id']}/loi", {"ly_do": str(exc)[:300]}, **kem)
            except Exception as e2:
                log(f"{ten}: {e2}")
        finally:
            shutil.rmtree(thu_muc, ignore_errors=True)
    return xong
