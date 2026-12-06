# Default context: this directory (services/api).
# From repo root you can also:
#   docker build -f services/api/Dockerfile services/api
# Admin UI is optional in the image (mount /apps/admin if you add a second stage copy).
FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app
COPY scripts /app/scripts
COPY static /app/static

ENV PYTHONUNBUFFERED=1
ENV DATABASE_URL=sqlite:////data/survivor.db

RUN mkdir -p /data

EXPOSE 8001

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
