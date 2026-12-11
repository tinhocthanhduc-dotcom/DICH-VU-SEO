#!/bin/sh
# Triển khai một commit cố định lên Z2, thay cho "git pull && docker compose up".
#   scripts/len-z2.sh <commit> thu     -> bản thử  (127.0.0.1:8021, deploy/.env.staging)
#   scripts/len-z2.sh <commit> that    -> bản thật (marketing.quanlythanhduc.com, deploy/.env)
# Bản thật chỉ nhận commit đã nằm trên main của GitHub. Xong thì đọc /health để chắc đúng commit đang chạy.
# Script không đọc, không in nội dung file .env.
set -eu
COMMIT="${1:-}"
WHERE="${2:-}"
if [ -z "$COMMIT" ] || { [ "$WHERE" != "thu" ] && [ "$WHERE" != "that" ]; }; then
  echo "Cách dùng: scripts/len-z2.sh <commit> thu|that"; exit 2
fi
cd "$(dirname "$0")/.."
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Thư mục có file đã sửa tay. Dừng để không mất thay đổi. Xem: git status"; exit 1
fi
git fetch --quiet origin main
FULL="$(git rev-parse --verify "$COMMIT^{commit}")"
SHORT="$(git rev-parse --short=7 "$FULL")"
if [ "$WHERE" = "that" ]; then
  if ! git merge-base --is-ancestor "$FULL" origin/main; then
    echo "Commit $SHORT chưa có trên main. Bản thật chỉ chạy commit đã merge."; exit 1
  fi
  COMPOSE=deploy/docker-compose.yml; ENVFILE=deploy/.env; PORT=8020
else
  COMPOSE=deploy/docker-compose.staging.yml; ENVFILE=deploy/.env.staging; PORT=8021
fi
[ -f "$ENVFILE" ] || { echo "Thiếu $ENVFILE (xem docs/BAN-THU-VA-TRIEN-KHAI.md)"; exit 1; }
git checkout --quiet --detach "$FULL"
echo "$(date '+%F %T') $WHERE $SHORT" >> "$HOME/len-z2.log"
FILES="-f $COMPOSE"
# Bản thật: có app quản lý trên Z2 thì nối vào mạng của nó để đọc /marketing/v1 (docs/NOI-APP-QUAN-LY.md).
if [ "$WHERE" = "that" ] && docker network inspect deploy_default >/dev/null 2>&1; then
  FILES="$FILES -f deploy/docker-compose.erp.yml"
fi
# Bản thật: có ONE trên Z2 thì nối vào mạng của nó để đọc khách hỏi /feeds/inquiries (docs/NOI-ONE.md).
if [ "$WHERE" = "that" ] && docker network inspect one_inquiry_feed >/dev/null 2>&1; then
  FILES="$FILES -f deploy/docker-compose.one.yml"
fi
# shellcheck disable=SC2086
GIT_COMMIT="$SHORT" docker compose $FILES --env-file "$ENVFILE" up -d --build
i=0
while [ $i -lt 30 ]; do
  OUT="$(curl -fsS "http://127.0.0.1:$PORT/health" 2>/dev/null || true)"
  case "$OUT" in *"\"commit\":\"$SHORT\""*) echo "Xong: $WHERE đang chạy $SHORT -> $OUT"; exit 0;; esac
  i=$((i + 1)); sleep 4
done
echo "Đã build nhưng /health chưa báo commit $SHORT sau 2 phút. Xem: docker compose $FILES logs web --tail 50"
exit 1
