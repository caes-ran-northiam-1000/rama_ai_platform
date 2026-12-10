# syntax=docker/dockerfile:1.7
# ---- 1. build the React PWA ---------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- 2. python runtime --------------------------------------------------------
FROM python:3.14-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    RAMA_PROJECT_ROOT=/srv/rama RAMA_FRONTEND_DIST=/opt/rama/frontend/dist \
    RAMA_HOST=0.0.0.0 RAMA_PORT=8767
RUN useradd --system --create-home --home-dir /srv/rama --uid 10001 rama
WORKDIR /opt/rama
COPY pyproject.toml ./
COPY backend/ backend/
RUN pip install ".[epub,xlsx]"
COPY --from=web /web/dist /opt/rama/frontend/dist
USER rama
WORKDIR /srv/rama
VOLUME ["/srv/rama"]
EXPOSE 8767
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8767/api/health',timeout=4).status==200 else 1)"
CMD ["rama-server", "serve"]
