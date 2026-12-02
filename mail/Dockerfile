FROM node:22-bookworm-slim AS frontend
WORKDIR /build/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/index.html ui/vite.config.js ./
COPY ui/src ./src
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.13-slim-trixie AS dependencies
WORKDIR /opt/mailbox
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --locked --no-dev

FROM python:3.13-slim-trixie
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates fonts-dejavu-core \
       poppler-utils poppler-data tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 mailbox \
    && install -d -o mailbox -g mailbox /data
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=dependencies /opt/mailbox/.venv /opt/mailbox/.venv
COPY --from=frontend /build/ui/dist /opt/mailbox/ui/dist
COPY main.py config.example.yaml /opt/mailbox/
COPY mailui /opt/mailbox/mailui
USER mailbox
WORKDIR /data
ENTRYPOINT ["/opt/mailbox/.venv/bin/python", "/opt/mailbox/main.py", "--headless"]
