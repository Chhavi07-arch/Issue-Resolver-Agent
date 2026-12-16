FROM python:3.11-slim
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY issueops ./issueops
COPY scripts/smoke.py ./scripts/smoke.py
RUN useradd --create-home issueops && mkdir -p /data && chown issueops:issueops /data
USER issueops
ENV ISSUEOPS_ENV_FILE=/dev/null DATABASE_PATH=/data/issueops.sqlite3 LIVE_WRITES_ENABLED=false
EXPOSE 8000
CMD ["uvicorn", "issueops.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
