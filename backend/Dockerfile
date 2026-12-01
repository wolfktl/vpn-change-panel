FROM python:3.12-slim

# curl нужен, т.к. backend выполняет ровно `curl ifconfig.me` и `curl 2ip.io`
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .

EXPOSE 8080
CMD ["gunicorn", "-b", "0.0.0.0:8080", "-w", "2", "--threads", "4", "-t", "30", "app:app"]
