FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
<<<<<<< HEAD
# curl — healthcheck в docker-compose; DejaVu — кириллица и узбекская латиница в PDF-табличках
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl fonts-dejavu-core \
=======
# curl — для healthcheck в docker-compose
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt

FROM base AS dev
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
COPY . .
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

FROM base AS prod
COPY . .
RUN useradd --create-home --uid 10001 app
USER app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-graceful-shutdown", "20"]
