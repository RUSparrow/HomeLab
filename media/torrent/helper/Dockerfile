FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY helper.py prefs.json /app/
CMD ["python", "-u", "/app/helper.py"]
