#!/bin/sh
# Z2 tự lên bản mới, thay cho việc anh SSH chạy len-z2.sh sau mỗi PR (rà soát 17/11/2026).
# Cài một lần (crontab -e), 15 phút kiểm một lần:
#   */15 * * * * /home/tuan/DICH-VU-SEO/scripts/tu-len-z2.sh >> /home/tuan/tu-len-z2.log 2>&1
# Cách chạy:
#   1. main trên GitHub chưa có commit mới so với bản thật đang chạy -> thoát, không làm gì.
#   2. Có bản thử (deploy/.env.staging) -> lên bản thử trước. Lỗi thì dừng, bản thật giữ nguyên.
#   3. Sao lưu database (~/sao-luu-dich-vu-seo/truoc-len-<commit>.dump) rồi lên bản thật bằng scripts/len-z2.sh.
#   4. Báo Zalo kết quả qua hộp thư ra của app. Commit đã lỗi thì không thử lại, chờ commit mới.
# Tắt tạm: touch ~/tu-len-z2.tat   Bật lại: rm ~/tu-len-z2.tat
# Chỉ lên commit đã nằm trên main (main chỉ nhận PR đã qua CI). Script không đọc, không in file .env.
set -eu
cd "$(dirname "$0")/.."
LOCK="$HOME/tu-len-z2.lock"
BAD="$HOME/tu-len-z2.loi"
[ -f "$HOME/tu-len-z2.tat" ] && exit 0
if ! mkdir "$LOCK" 2>/dev/null; then
  # Khóa quá 60 phút coi như lần trước chết giữa chừng.
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +60 2>/dev/null)" ]; then rmdir "$LOCK" && mkdir "$LOCK"; else exit 0; fi
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

git fetch --quiet origin main
NEW="$(git rev-parse --short=7 origin/main)"
CUR="$(curl -fsS http://127.0.0.1:8020/health 2>/dev/null | sed -n 's/.*"commit":"\([0-9a-f]*\)".*/\1/p')"
[ "$NEW" = "$CUR" ] && exit 0
[ -f "$BAD" ] && [ "$(cat "$BAD")" = "$NEW" ] && exit 0

bao() {
  docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T web \
    python -m scripts.bao_he_thong "$1" >/dev/null 2>&1 || true
}
hong() {
  echo "$NEW" > "$BAD"
  echo "$(date '+%F %T') LỖI $NEW: $1"
  bao "Z2 chưa lên được bản $NEW ($1). Bản thật vẫn chạy ${CUR:-bản cũ}. Xem ~/tu-len-z2.log."
  exit 1
}

echo "$(date '+%F %T') có bản mới $NEW (đang chạy ${CUR:-?})"
if [ -f deploy/.env.staging ]; then
  scripts/len-z2.sh "$NEW" thu || hong "bản thử không chạy"
fi
# Sao lưu riêng database trước khi lên (bản đêm 2h vẫn chạy như cũ, không đụng tới). Giữ 5 bản gần nhất.
DIR="$HOME/sao-luu-dich-vu-seo"
mkdir -p "$DIR"
if docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T db pg_dump -U seo -Fc seo \
     > "$DIR/truoc-len-$NEW.dump.tmp"; then
  mv "$DIR/truoc-len-$NEW.dump.tmp" "$DIR/truoc-len-$NEW.dump"
  ls -1t "$DIR"/truoc-len-*.dump | tail -n +6 | xargs -r rm --
else
  rm -f "$DIR/truoc-len-$NEW.dump.tmp"
  hong "sao lưu database trước khi lên bị lỗi"
fi
scripts/len-z2.sh "$NEW" that || hong "bản thật không báo đúng commit"
rm -f "$BAD"
echo "$(date '+%F %T') xong $NEW"
bao "Z2 đã tự lên bản $NEW (trước đó ${CUR:-?}), đã sao lưu trước khi lên."
