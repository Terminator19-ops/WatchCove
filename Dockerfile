FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY migrations ./migrations
COPY alembic.ini ./
RUN test -f backend/playback.py && test -f migrations/versions/0006_viewing_window_index.py && grep -q 'app.include_router(playback_router)' backend/main.py
COPY docker/start.sh /start.sh
RUN chmod +x /start.sh
CMD ["/start.sh"]
