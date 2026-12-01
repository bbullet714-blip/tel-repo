FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY telemetry_mcp ./telemetry_mcp
RUN uv sync --frozen --no-dev
ENV MCP_TRANSPORT=http PORT=8000
EXPOSE 8000
USER 1000
CMD ["/app/.venv/bin/telemetry-mcp"]
