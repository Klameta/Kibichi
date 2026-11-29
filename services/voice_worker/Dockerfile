FROM python:3.12-slim
WORKDIR /app
COPY config ./config
COPY packages/observability-py ./packages/observability-py
COPY services/voice_worker/pyproject.toml ./
COPY services/voice_worker/src ./src
RUN pip install --no-cache-dir \
        --index-url https://download.pytorch.org/whl/cpu \
        --extra-index-url https://pypi.org/simple \
        torch torchaudio \
    && pip install --no-cache-dir ./packages/observability-py .
CMD ["python", "-m", "voice_worker"]
