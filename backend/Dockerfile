# Build context: repository root (see docker-compose.yml).

# --- 1) PWA ---------------------------------------------------------------
FROM node:22-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ ./
RUN npm run build

# --- 2) API + static files -------------------------------------------------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ffmpeg: compact (Opus) copies for offline albums on the phone
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# dependencies first: a change in the code does not install them again. The app itself runs from ./app.
COPY backend/pyproject.toml ./
RUN mkdir app && touch app/__init__.py && pip install . && pip uninstall -y linernotes-backend && rm -rf app build *.egg-info
COPY backend/app ./app
COPY --from=frontend /src/dist ./static
ENV PYTHONPATH=/app

# any uid works (compose sets PUID:PGID); only /data must be writable for it
RUN mkdir -p /data && chown 1000:1000 /data
USER 1000:1000

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
