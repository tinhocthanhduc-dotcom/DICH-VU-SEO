# Dùng chung cho len-z2.sh và dc.sh (gọi bằng ". scripts/_compose.sh" khi đang ở thư mục repo): FILES = đủ file compose
# của bản thật. Thiếu file nối mạng là app Marketing rời app quản lý và ONE (sự cố 31/12/2026).
FILES="-f deploy/docker-compose.yml"
# App quản lý trên Z2: đọc /marketing/v1 (docs/NOI-APP-QUAN-LY.md).
if docker network inspect thanhduc_one_feed >/dev/null 2>&1; then
  FILES="$FILES -f deploy/docker-compose.erp.yml"
else
  echo "LƯU Ý: máy này không có mạng của app quản lý (thanhduc_one_feed). App Marketing chạy không nối app quản lý." >&2
fi
# ONE trên Z2: đọc khách hỏi /feeds/inquiries (docs/NOI-ONE.md). Không có ONE thì app vẫn chạy đủ.
if docker network inspect one_inquiry_feed >/dev/null 2>&1; then
  FILES="$FILES -f deploy/docker-compose.one.yml"
fi
