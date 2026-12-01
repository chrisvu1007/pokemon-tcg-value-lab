FROM python:3.12.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/tcg
COPY requirements.lock .
RUN python -m pip install --no-cache-dir -r requirements.lock setuptools==84.2.1

COPY pyproject.toml alembic.ini ./
COPY app/ app/
COPY config/ config/
COPY migrations/ migrations/
RUN python -m pip install --no-cache-dir --no-build-isolation --no-deps -e .

USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

