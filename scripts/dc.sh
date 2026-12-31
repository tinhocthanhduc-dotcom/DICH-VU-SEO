#!/bin/sh
# docker compose của bản thật, luôn đủ file nối mạng. Dùng khi chỉ dựng lại một dịch vụ, ví dụ sau khi sửa deploy/.env:
#   scripts/dc.sh up -d tai-len
#   scripts/dc.sh logs web --tail 50
# Đừng gõ tay "docker compose -f deploy/docker-compose.yml ... up": thiếu file nối mạng, app Marketing mất kết nối app quản lý.
# Lên bản mới thì dùng scripts/len-z2.sh.
set -eu
cd "$(dirname "$0")/.."
. scripts/_compose.sh
GIT_COMMIT="$(git rev-parse --short=7 HEAD)"
export GIT_COMMIT
# shellcheck disable=SC2086
exec docker compose $FILES --env-file deploy/.env "$@"
