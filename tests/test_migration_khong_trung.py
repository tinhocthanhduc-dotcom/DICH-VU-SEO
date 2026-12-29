"""CI chặn migration trùng số (Marketing 2.0 Đợt 4): nhiều nhánh làm song song dễ cùng tạo một số migration hoặc cùng
nối vào một bản; gộp vào main rồi thì Z2 lên bản sẽ hỏng (alembic báo nhiều đầu). Test này bắt ngay ở PR."""
import re
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "migrations" / "versions"
_REV = re.compile(r'^revision\s*(?::\s*str\s*)?=\s*["\']([^"\']+)["\']', re.M)
_DOWN = re.compile(r'^down_revision\s*(?::[^=]+)?=\s*(None|["\'][^"\']+["\'])', re.M)


def _read():
    rows = []
    for f in sorted(DIR.glob("*.py")):
        text = f.read_text(encoding="utf-8")
        rev, down = _REV.search(text), _DOWN.search(text)
        assert rev and down, f"{f.name}: thiếu revision / down_revision (hoặc down_revision là nhiều bản, không cho phép)"
        rows.append((f.name, rev.group(1), None if down.group(1) == "None" else down.group(1).strip("\"'")))
    return rows


def test_moi_migration_mot_so_va_mot_chuoi_duy_nhat():
    rows = _read()
    assert len(rows) >= 80
    revs = [r for _, r, _ in rows]
    dup = sorted({r for r in revs if revs.count(r) > 1})
    assert not dup, f"Mã revision bị trùng: {dup}"
    prefixes = [name.split("_")[0] for name, _, _ in rows]
    dup = sorted({p for p in prefixes if prefixes.count(p) > 1})
    assert not dup, f"Số đầu tên tệp migration bị trùng: {dup}. Đổi số tệp mới thành số kế tiếp và nối down_revision vào bản cuối."
    downs = [d for _, _, d in rows]
    assert downs.count(None) == 1, "Chỉ được có một migration gốc (down_revision = None)."
    missing = sorted({d for d in downs if d is not None and d not in revs})
    assert not missing, f"down_revision trỏ tới bản không có: {missing}"
    forks = sorted({d for d in downs if d is not None and downs.count(d) > 1})
    assert not forks, f"Hai migration cùng nối vào một bản: {forks}. Nối bản mới hơn vào bản kia."
    heads = [r for r in revs if r not in downs]
    assert len(heads) == 1, f"Phải có đúng một đầu migration, đang có: {heads}"
    by_rev = {r: name for name, r, _ in rows}
    assert by_rev[heads[0]] == rows[-1][0], "Đầu migration phải là tệp có số lớn nhất."
