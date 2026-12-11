FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ffmpeg i965-va-driver && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pyftpdlib==2.2.0
WORKDIR /app
COPY server.py ops.py ftp.py media.py ./
COPY static ./static
# Тот же uid, что у владельца репозитория: git не ругается на «чужую» папку
USER 1000:1000
CMD ["python", "-u", "server.py"]
