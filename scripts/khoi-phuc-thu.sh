#!/bin/sh
# Diễn tập khôi phục (Đợt 1 Growth OS, D1-5): nạp một bản sao lưu vào BẢN THỬ, không bao giờ đụng bản thật.
#   scripts/khoi-phuc-thu.sh <file seo-....dump> <file anh-....tar.gz>
# Trước đó: bản thử đã cài (docs/BAN-THU-VA-TRIEN-KHAI.md) và deploy/.env.staging có SECRET_KEY của bản thật
# (lấy từ chỗ cất khóa) để kiểm giải mã được kết nối web. Xem docs/SAO-LUU-KHOI-PHUC.md.
set -eu
DUMP="${1:-}"; ANH="${2:-}"
[ -f "$DUMP" ] && [ -f "$ANH" ] || { echo "Cách dùng: scripts/khoi-phuc-thu.sh <seo-....dump> <anh-....tar.gz>"; exit 2; }
DUMP="$(cd "$(dirname "$DUMP")" && pwd)/$(basename "$DUMP")"
ANH="$(cd "$(dirname "$ANH")" && pwd)/$(basename "$ANH")"
cd "$(dirname "$0")/.."
# Cố định bản thử: dự án dichvuseo-staging, không nhận tham số chọn nơi khác.
DC="docker compose -f deploy/docker-compose.staging.yml --env-file deploy/.env.staging"
$DC up -d db
$DC stop web
echo "Nạp database vào bản thử..."
$DC exec -T db sh -c 'dropdb -U seo --if-exists seo && createdb -U seo seo'
$DC exec -T db pg_restore -U seo -d seo --no-owner < "$DUMP"
echo "Nạp ảnh vào bản thử..."
$DC run --rm -T --no-deps --entrypoint sh web -c 'rm -rf /data/media/* && tar -xzf - -C /data' < "$ANH"
$DC up -d web
i=0
while [ $i -lt 30 ]; do
  if curl -fsS http://127.0.0.1:8021/health > /dev/null 2>&1; then
    echo "Bản thử đã chạy bằng dữ liệu khôi phục: http://127.0.0.1:8021"
    echo "Tiếp theo: đăng nhập, mở một khách, bấm 'Kiểm tra kết nối' web (chỉ đọc), mở vài ảnh trong Thư viện."
    exit 0
  fi
  i=$((i + 1)); sleep 4
done
echo "Bản thử chưa lên sau 2 phút. Xem: $DC logs web --tail 50"; exit 1
