FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/app/data \
    DATABASE_PATH=/app/data/aegis.sqlite3

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --upgrade pip && \
    python -m pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY verna ./verna

RUN useradd --system --uid 10001 --create-home verna && \
    mkdir -p /app/data && \
    chown -R verna:verna /app

USER verna

VOLUME ["/app/data"]

CMD ["python", "main.py"]
