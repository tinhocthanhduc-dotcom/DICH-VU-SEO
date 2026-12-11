#!/bin/sh
# Sao lưu mỗi đêm (cron 2h): 0 2 * * * /home/tuan/DICH-VU-SEO/scripts/sao-luu.sh >> /home/tuan/sao-luu.log 2>&1
# Giữ 30 bản database và 7 bản ảnh gần nhất trong ~/sao-luu-dich-vu-seo.
# Có rclone và remote "saoluu" (docs/SAO-LUU-KHOI-PHUC.md) thì chép thêm bản mới nhất lên Google Drive,
# để Z2 hỏng ổ cứng vẫn còn bản sao. Script không đọc, không chép file .env và khóa giải mã.
set -eu
cd "$(dirname "$0")/.."
DIR="$HOME/sao-luu-dich-vu-seo"
STAMP="$(date +%Y%m%d-%H%M)"
REMOTE="${SAO_LUU_REMOTE:-saoluu:DichVuSEO-sao-luu}"
mkdir -p "$DIR"
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T db pg_dump -U seo -Fc seo \
  > "$DIR/seo-$STAMP.dump.tmp"
mv "$DIR/seo-$STAMP.dump.tmp" "$DIR/seo-$STAMP.dump"
ls -1t "$DIR"/seo-*.dump | tail -n +31 | xargs -r rm --
# Ảnh (logo, ảnh đã ghép, ảnh đã sửa). Tư liệu gốc chụp thật (kh*/goc), video (kh*/video) và video ngắn đã dựng (kh*/video-ngan, dựng lại được) CHỈ lưu trên Z2,
# không sao lưu (anh Tuấn chốt 18/11/2026: Drive để việc quan trọng hơn, video làm đầy Drive rất nhanh).
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T web tar -czf - -C /data \
  --exclude='media/kh*/goc' --exclude='media/kh*/video' --exclude='media/kh*/video-ngan' --exclude='media/_tam' media \
  > "$DIR/anh-$STAMP.tar.gz.tmp"
mv "$DIR/anh-$STAMP.tar.gz.tmp" "$DIR/anh-$STAMP.tar.gz"
ls -1t "$DIR"/anh-*.tar.gz | tail -n +8 | xargs -r rm --
# Kiểm bản database đọc được (danh mục bảng), hỏng thì báo lỗi để cron ghi log.
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T db pg_restore -l < "$DIR/seo-$STAMP.dump" > /dev/null
echo "$(date '+%F %T') sao lưu trên Z2 xong: seo-$STAMP.dump, anh-$STAMP.tar.gz"

if command -v rclone > /dev/null 2>&1 && rclone listremotes | grep -q "^${REMOTE%%:*}:$"; then
  rclone copy "$DIR/seo-$STAMP.dump" "$REMOTE/database/"
  rclone copy "$DIR/anh-$STAMP.tar.gz" "$REMOTE/anh/"
  # Trên Drive giữ 60 ngày database, 14 ngày ảnh.
  rclone delete --min-age 60d "$REMOTE/database/"
  rclone delete --min-age 14d "$REMOTE/anh/"
  echo "$(date '+%F %T') đã chép lên $REMOTE"
else
  echo "$(date '+%F %T') CHƯA chép ra ngoài Z2: chưa cài rclone hoặc chưa có remote ${REMOTE%%:*}" >&2
  exit 3
fi
