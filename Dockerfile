FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock && python -m playwright install --with-deps chromium
COPY pyproject.toml README.md LICENSE .env.example ./
COPY digest ./digest
COPY connector ./connector
RUN pip install --no-cache-dir --no-deps . && mkdir -p /data
COPY tests ./tests
COPY examples ./examples
COPY scripts ./scripts
EXPOSE 9104
CMD ["digest-server"]
