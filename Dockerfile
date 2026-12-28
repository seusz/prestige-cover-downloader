FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    PORT=7788 \
    BIND_HOST=0.0.0.0 \
    DATA_DIR=/data \
    DOWNLOAD_DIR=/downloads

WORKDIR /app
COPY app/ /app/
RUN mkdir -p /data /downloads

EXPOSE 7788
VOLUME ["/data", "/downloads"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:7788/api/status',timeout=3)" || exit 1

CMD ["python", "webui.py"]
