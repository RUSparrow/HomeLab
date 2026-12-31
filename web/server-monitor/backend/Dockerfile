FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    curl \
    systemd \
    docker.io \
    ieee-data \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Страны по IP — база DB-IP Lite (db-ip.com, CC BY 4.0) прямо в образе: адреса гостей никуда не отправляются.
# Обновить: docker compose build --no-cache server-monitor. В начале месяца свежей может ещё не быть — берём прошлую.
RUN for m in "$(date +%Y-%m)" "$(date -d "$(date +%Y-%m-01) -1 day" +%Y-%m)"; do \
        curl -fsSL "https://download.db-ip.com/free/dbip-country-lite-$m.mmdb.gz" -o /tmp/c.gz && break; \
    done && gunzip -c /tmp/c.gz > /country.mmdb && rm /tmp/c.gz

COPY backend/app/ ./app/
COPY frontend/ /frontend

ENV SYSFS_PATH=/sys
ENV FRONTEND_DIR=/frontend

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
