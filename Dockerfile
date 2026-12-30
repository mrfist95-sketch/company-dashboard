FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Novosibirsk \
    DASHBOARD_PORT=8090

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py sections.py storage.py auth.py onec.py onsale.py mnf_raw_cost.py opt_tco.py ./
COPY static ./static

RUN mkdir -p /app/data

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=10s --start-period=25s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/health', timeout=5).read()" || exit 1

CMD ["gunicorn", "-w", "1", "--threads", "8", "-b", "0.0.0.0:8090", "--timeout", "300", "app:app"]
