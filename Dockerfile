FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY store.py tools_server.py agent.py server.py worksite.py maintainx.py ./
COPY scripts/backup.py ./
COPY static/ static/
COPY docs/brand/ docs/brand/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
