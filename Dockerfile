FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY regedit ./regedit
COPY run.py .

ENV REGEDIT_DB=/data/regedit.db
VOLUME /data
EXPOSE 8000

CMD ["gunicorn", "-b", "0.0.0.0:8000", "regedit.web:create_app()"]
