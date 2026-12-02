# IoT Device DNA - single container: MQTT broker, device simulator, collector, scorer, API + dashboard.
# The database is external (DATABASE_URL, e.g. Supabase Postgres). Render sets $PORT.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DNA_DATA_HOME=/tmp/iot-dna \
    MPLCONFIGDIR=/tmp/mpl \
    API_HOST=0.0.0.0

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8000\")}/health', timeout=4)"
CMD ["sh", "-c", "API_PORT=${PORT:-8000} exec python -m scripts.run_all --no-browser"]
