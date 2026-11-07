import base64
import stat

from scripts import ve_anh_z2


def _fake_codex(tmp_path, body: str):
    exe = tmp_path / "codex"
    exe.write_text("#!/bin/sh\n" + body + "\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def test_ve_xong_gui_anh_ve_app(tmp_path, monkeypatch):
    monkeypatch.setattr(ve_anh_z2, "HOME", tmp_path)
    # Codex giả: đọc lệnh từ stdin, lưu ảnh anh-1.png trong thư mục hiện tại.
    exe = _fake_codex(tmp_path, "cat > /dev/null; head -c 5000 /dev/urandom > anh-1.png")
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 7, "ten": "KH001 · Bài", "lenh": "vẽ"}] if method == "GET" else {"ok": True}

    assert ve_anh_z2.mot_luot(call, exe, lambda m: None) == 1
    method, path, body = calls[1]
    assert (method, path) == ("POST", "/ai/anh/viec/7/anh") and len(base64.b64decode(body["anh_base64"])) == 5000
    assert not any((tmp_path / ".dichvuseo-ve-anh").iterdir())  # thư mục tạm đã xóa


def test_codex_khong_ve_duoc_thi_bao_loi(tmp_path, monkeypatch):
    monkeypatch.setattr(ve_anh_z2, "HOME", tmp_path)
    exe = _fake_codex(tmp_path, "cat > /dev/null; echo 'het luot' >&2; exit 1")
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        return [{"id": 3, "lenh": "vẽ"}] if method == "GET" else {"ok": True}

    assert ve_anh_z2.mot_luot(call, exe, lambda m: None) == 0
    assert calls[1][1] == "/ai/anh/viec/3/loi" and "het luot" in calls[1][2]["ly_do"]
    assert ve_anh_z2.mot_luot(lambda *a, **k: [], exe, print) == 0
