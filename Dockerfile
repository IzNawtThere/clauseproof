FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY clauseproof ./clauseproof

RUN pip install --no-cache-dir .

ENV CLAUSEPROOF_DB=/data/clauseproof.sqlite3
ENV CLAUSEPROOF_HOST=0.0.0.0
ENV CLAUSEPROOF_PORT=8080

RUN mkdir -p /data
EXPOSE 8080

CMD ["python3", "-m", "clauseproof", "serve", "--host", "0.0.0.0", "--port", "8080"]
