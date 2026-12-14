# Smart CT Flow API (FastAPI + OR-Tools). Single worker: the live simulation engine holds a DB lease.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-dev.txt requirements-ml.txt ./
RUN pip install -r requirements-dev.txt
# Optional LightGBM/CatBoost training backends: docker compose build --build-arg ML_EXTRAS=true (or SMARTCT_ML_EXTRAS=true)
ARG ML_EXTRAS=false
RUN if [ "$ML_EXTRAS" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/* && \
      pip install -r requirements-ml.txt; \
    fi
COPY . .
RUN useradd --create-home --uid 10001 smartct && mkdir -p /srv/ml_models /srv/data /srv/state && chown -R smartct /srv
USER smartct
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 CMD curl -fsS http://localhost:8000/health || exit 1
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
