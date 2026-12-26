FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY templates ./templates
COPY static ./static
COPY data ./data
COPY alembic.ini ./alembic.ini

RUN useradd --create-home --uid 10001 twiggy && chown -R twiggy:twiggy /app
USER twiggy

EXPOSE 8000
CMD ["sh", "-c", "python -m alembic upgrade head && python scripts/seed.py && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
