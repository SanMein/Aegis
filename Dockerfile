FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/app/data

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --upgrade pip && python -m pip install -r requirements.txt

COPY main.py .
COPY aegis ./aegis

RUN useradd --system --uid 10001 --create-home aegis && \
    mkdir -p /app/data && \
    chown -R aegis:aegis /app

USER aegis

VOLUME ["/app/data"]

CMD ["python", "main.py"]
