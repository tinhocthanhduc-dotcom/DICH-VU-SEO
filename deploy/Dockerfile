FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# ffmpeg: nén video chụp thật trong Thư viện (H.264, ảnh bìa).
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini .
ARG GIT_COMMIT=unknown
ENV SEO_GIT_COMMIT=$GIT_COMMIT
# Thư mục ảnh (ổ dữ liệu "media" trong docker-compose), tạo sẵn để người dùng seo ghi được.
RUN useradd --system --uid 1000 seo && mkdir -p /data/media && chown -R seo /app /data/media
USER seo
# Mỗi lần khởi động: nâng cấp cấu trúc database rồi chạy web.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --proxy-headers --forwarded-allow-ips='*'"]
