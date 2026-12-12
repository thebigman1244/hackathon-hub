FROM node:24-bookworm-slim AS dashboard
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    HACKATHON_HOST=0.0.0.0 \
    HACKATHON_DB=/data/hub.sqlite3 \
    HACKATHON_FRONTEND=/app/frontend/dist
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY hub/ hub/
COPY guidance/ guidance/
COPY scripts/recovery.py /app/scripts/recovery.py
RUN uv sync --locked --no-dev --no-editable \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin hub \
    && mkdir /data \
    && chown hub /data
COPY --from=dashboard /build/dist /app/frontend/dist
USER hub
EXPOSE 8000
CMD ["hub", "serve"]
