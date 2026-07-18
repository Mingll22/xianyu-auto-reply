FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && mkdir -p /app/data /app/exports

EXPOSE 18080

CMD ["uvicorn", "inventory_reverse.app:app", "--host", "0.0.0.0", "--port", "18080"]
