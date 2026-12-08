FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GIROWATCH_HOST=0.0.0.0 \
    GIROWATCH_DATA_DIR=/data \
    GIROWATCH_WEBMONITOR=/mnt/girosol/ERRORLOG/WEBMONITOR

WORKDIR /app

# Standard library only: no packages to install.
# .dockerignore keeps accounts, profiles and logs out of the image.
COPY . .

RUN useradd --uid 1000 --no-create-home girowatch \
    && mkdir -p /data /mnt/girosol \
    && chown girowatch /data
USER girowatch

EXPOSE 8765

# SIGINT reaches the app's Ctrl+C path, so monitors stop cleanly.
STOPSIGNAL SIGINT

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/account', timeout=5)"

CMD ["python", "web_app.py"]
