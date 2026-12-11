# LibreOffice без графики (Word/ODT/RTF → PDF) + клиент CUPS (печать на принтер сервера).
# Шрифты: Liberation = замена Times/Arial/Courier по размерам, Carlito/Caladea = Calibri/Cambria.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CUPS_SERVER=/run/cups/cups.sock
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui cups-client \
      fonts-dejavu-core fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY server.py .
USER nobody
CMD ["python", "server.py"]
