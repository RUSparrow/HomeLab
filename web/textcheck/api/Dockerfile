# Эстонская орфография: из estnltk нужен только Vabamorf (движок + словарь, ~30 МБ),
# остальной пакет с зависимостями весит сотни МБ — берём одну папку.
FROM python:3.12-slim AS et
RUN pip install --no-cache-dir --no-deps --target /et estnltk==1.7.5 \
    && rm -rf /et/estnltk/vabamorf/tests

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN pip install --no-cache-dir pymorphy3==2.0.2 pymorphy3-dicts-ru
COPY --from=et /et/estnltk/vabamorf ./vabamorf
COPY server.py .
USER nobody
CMD ["python", "server.py"]
