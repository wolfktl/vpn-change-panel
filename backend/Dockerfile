FROM python:3.12-slim

# curl нужен, т.к. backend выполняет ровно `curl ifconfig.me` и `curl 2ip.io`
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY VERSION .
COPY mikrotik.py .
COPY app.py .

# слушаем на ${PORT} (host network), по умолчанию 8080
ENV PORT=8080
EXPOSE 8080
CMD ["sh", "-c", "exec gunicorn -b 0.0.0.0:${PORT:-8080} -w 2 --threads 4 -t 30 app:app"]
