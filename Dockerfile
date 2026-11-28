FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY store.py tools_server.py agent.py server.py worksite.py maintainx.py receipts.py ./
COPY scripts/backup.py ./
COPY static/ static/
COPY docs/brand/ docs/brand/
RUN install -d -m 0755 -o 10001 -g 10001 /data && install -d -m 0700 -o 10001 -g 10001 /receipt-key
USER 10001:10001
