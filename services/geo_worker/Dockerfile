FROM python:3.12-slim
WORKDIR /app
COPY packages/observability-py ./packages/observability-py
COPY services/geo_worker/pyproject.toml ./
COPY services/geo_worker/src ./src
RUN pip install --no-cache-dir ./packages/observability-py .
CMD ["python", "-m", "geo_worker"]
