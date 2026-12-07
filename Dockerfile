FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LITELLM_TELEMETRY=False \
    LITELLM_LOG=ERROR

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /data

ENV DATABASE_URL=sqlite:////data/kete.db \
    KETE_DATA_DIR=/data \
    SMTP_HOST=mailpit \
    SMTP_PORT=1025

EXPOSE 4317

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "4317"]
