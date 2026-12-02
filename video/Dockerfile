# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-trixie AS python-deps
WORKDIR /build
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.13.10
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python3

FROM python:3.13-slim-trixie
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 videoapp \
    && useradd --system --uid 10001 --gid videoapp --home-dir /data --no-create-home videoapp \
    && install -d -o videoapp -g videoapp /config /data /media
WORKDIR /app
ENV HOME=/data PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=python-deps /opt/venv /opt/venv
COPY --from=frontend /build/dist ./frontend/dist
COPY main.py ./
COPY videolib/ ./videolib/
COPY --chown=10001:10001 config.docker.yaml /config/config.yaml
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["/opt/venv/bin/python", "/app/main.py"]
CMD ["--config", "/config/config.yaml"]
