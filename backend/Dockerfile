# Build context: repository root (see docker-compose.yml).

# --- 1) PWA ---------------------------------------------------------------
# Runs on the building machine's own architecture: the result is the same for every target.
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ ./
RUN npm run build
# licences of what ends up in the built files
RUN for p in react react-dom scheduler @fontsource-variable/inter; do \
        printf '===== %s =====\n\n' "$p" && cat "node_modules/$p/LICENSE" && printf '\n\n' || exit 1; \
    done > dist/lizenzen.txt

# --- 2) API + static files -------------------------------------------------
FROM python:3.12-slim

LABEL org.opencontainers.image.title="audiobank" \
      org.opencontainers.image.source="https://github.com/subcompression/audiobank-server" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"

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

# What passing on the image requires: licence texts, and which version of every package is inside and where its source is.
# The licences themselves: /usr/share/doc/*/copyright (Debian), *.dist-info (Python), /app/static/lizenzen.txt (PWA)
COPY LICENSE docs/DRITTE.md /usr/share/doc/audiobank/
RUN dpkg-query -W -f '${source:Package} ${source:Version}\n' | sort -u \
        | awk '{print $1, $2, "https://snapshot.debian.org/package/" $1 "/" $2 "/"}' > /usr/share/doc/audiobank/debian-pakete.txt \
    && pip list --format=freeze | awk -F== '{print $1, $2, "https://pypi.org/project/" $1 "/" $2 "/#files"}' \
        > /usr/share/doc/audiobank/python-pakete.txt

# any uid works (compose sets PUID:PGID); only /data must be writable for it
RUN mkdir -p /data && chown 1000:1000 /data
USER 1000:1000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/live', timeout=3)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
