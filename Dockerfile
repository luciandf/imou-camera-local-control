FROM python:3.12-alpine
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY controller.py ./
RUN addgroup -S spotlight && adduser -S -G spotlight -u 10001 spotlight
USER spotlight
ENV PYTHONUNBUFFERED=1 CONFIG_PATH=/app/config.json
CMD ["python", "-u", "/app/controller.py"]
