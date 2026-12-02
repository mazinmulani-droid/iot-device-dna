# IoT Device DNA - single container: MQTT broker, device simulator, collector, scorer, API + dashboard.
# The database is external (DATABASE_URL, e.g. Supabase Postgres). Render sets $PORT.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 \
    DNA_DATA_HOME=/tmp/iot-dna \
    DNA_IN_PROCESS=1 \
    MPLCONFIGDIR=/tmp/mpl \
    API_HOST=0.0.0.0 \
    PORT=10000

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request,os; p=os.getenv('API_PORT') or os.getenv('PORT') or '10000'; urllib.request.urlopen(f'http://127.0.0.1:{p}/health', timeout=4)"
CMD ["sh", "-c", "export PORT=\"${PORT:-10000}\"; export API_PORT=\"${API_PORT:-$PORT}\"; exec python -m scripts.run_all --no-browser"]
