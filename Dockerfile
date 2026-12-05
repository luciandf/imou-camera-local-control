FROM python:3.12-alpine
LABEL org.opencontainers.image.source="https://github.com/luciandf/imou-camera-local-control" \
      org.opencontainers.image.description="Local Imou spotlight controller for Frigate and Home Assistant"
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY controller.py imou_dvrip.py ./
RUN addgroup -S spotlight && adduser -S -G spotlight -u 10001 spotlight
USER spotlight
ENV PYTHONUNBUFFERED=1 CONFIG_PATH=/app/config.json
CMD ["python", "-u", "/app/controller.py"]
