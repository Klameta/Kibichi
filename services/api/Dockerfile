FROM python:3.12-slim
WORKDIR /app
COPY config ./config
COPY packages/crypto-py ./packages/crypto-py
COPY packages/observability-py ./packages/observability-py
COPY tools/redteam ./tools/redteam
COPY services/api/pyproject.toml ./
COPY services/api/src ./src
COPY services/api/alembic.ini ./
COPY services/api/migrations ./migrations
RUN pip install --no-cache-dir ./packages/crypto-py ./packages/observability-py . \
    && pip install --no-cache-dir ./tools/redteam
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "kibichi_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
