#!/bin/sh
# Sao lưu database mỗi đêm (cron 2h): 0 2 * * * /home/tuan/DICH-VU-SEO/scripts/sao-luu.sh
# Giữ 30 bản database và 7 bản ảnh gần nhất trong ~/sao-luu-dich-vu-seo.
set -eu
cd "$(dirname "$0")/.."
DIR="$HOME/sao-luu-dich-vu-seo"
mkdir -p "$DIR"
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T db pg_dump -U seo -Fc seo \
  > "$DIR/seo-$(date +%Y%m%d-%H%M).dump"
ls -1t "$DIR"/seo-*.dump | tail -n +31 | xargs -r rm --
# Ảnh (ảnh chụp tải lên, logo, ảnh đã ghép).
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T web tar -czf - -C /data media \
  > "$DIR/anh-$(date +%Y%m%d-%H%M).tar.gz"
ls -1t "$DIR"/anh-*.tar.gz | tail -n +8 | xargs -r rm --
