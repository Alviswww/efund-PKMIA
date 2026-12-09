FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv
WORKDIR /app/services/backend
COPY services/backend/pyproject.toml services/backend/uv.lock ./
RUN uv sync --frozen --no-dev
COPY services/backend/pkmia ./pkmia
COPY services/backend/migrations ./migrations
ENV PATH="/app/services/backend/.venv/bin:$PATH" PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "pkmia.container_entrypoint"]
CMD ["api"]
