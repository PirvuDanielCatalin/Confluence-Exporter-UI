FROM python:3.14-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ENABLE_CORS=false \
    STREAMLIT_SERVER_ENABLE_XSRF=false \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && apt-get upgrade -y \
    && apt-get remove -y --purge python3-setuptools python3-pkg-resources || true \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/lib/python3/dist-packages/setuptools* \
    && rm -rf /usr/lib/python3/dist-packages/pkg_resources*

COPY requirements.txt .

RUN pip install --no-cache-dir --upgrade pip wheel \
    && pip uninstall -y setuptools || true \
    && pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --force-reinstall --no-deps setuptools==84.2.1

COPY archive_viewer.py confluence_html.py exporter_client.py healthcheck.py VERSION ./

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=15s --start-period=60s --retries=3 \
    CMD ["python", "healthcheck.py"]

CMD ["streamlit", "run", "archive_viewer.py"]
