FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    API_HOST=0.0.0.0 \
    PORT=8100

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . ./api

RUN addgroup --system appuser && adduser --system --ingroup appuser appuser \
    && mkdir -p /app/data /app/data/uploads /app/data/backups \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8100\")}/api/health')" || exit 1

CMD ["sh", "-c", "uvicorn api.main:app --host ${API_HOST:-0.0.0.0} --port ${PORT:-8100}"]
