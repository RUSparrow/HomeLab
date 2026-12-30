# FileCheck: один образ на API и воркер (разные команды в docker-compose.yml).
# Инструменты анализа: ClamAV (clamd), YARA, capa, Detect It Easy, 7-Zip, innoextract, binary-refinery (Inno Setup), msitools, ssdeep.
FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG SEVENZIP=26.06
ARG CAPA=v10.0.0
ARG DIE=4.0.0

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl unzip osslsigncode xz-utils file ssdeep innoextract msitools \
      clamav-daemon clamdscan python3 python3-venv \
    && curl -fsSL -o /tmp/die.deb https://github.com/horsicq/DIE-engine/releases/download/${DIE}/die_${DIE}_noble_amd64.deb \
    && apt-get install -y --no-install-recommends /tmp/die.deb \
    && v=$(echo $SEVENZIP | tr -d .) \
    && curl -fsSL https://github.com/ip7z/7zip/releases/download/${SEVENZIP}/7z${v}-linux-x64.tar.xz | tar -xJ -C /usr/local/bin 7zz \
    && curl -fsSL -o /tmp/capa.zip https://github.com/mandiant/capa/releases/download/${CAPA}/capa-${CAPA}-linux.zip \
    && unzip -q /tmp/capa.zip -d /usr/local/bin && chmod +x /usr/local/bin/capa \
    && rm -rf /tmp/*.deb /tmp/*.zip /var/lib/apt/lists/* /var/lib/clamav/*

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt
# Распаковщик Inno Setup (app/inno_unpack.py) — отдельно, чтобы его зависимости не спорили с основными
RUN python3 -m venv /opt/inno && /opt/inno/bin/pip install --no-cache-dir binary-refinery==0.11.4
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY app/ /app/
COPY web/ /web/
USER 1000:1000
