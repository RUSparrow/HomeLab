FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY server.py ops.py ./
COPY static ./static
# Тот же uid, что у владельца репозитория: git не ругается на «чужую» папку
USER 1000:1000
CMD ["python", "-u", "server.py"]
