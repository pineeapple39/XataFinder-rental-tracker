# 1. Slim Python base — we install Chrome ourselves instead of relying on a
#    third-party prebuilt image (seleniumbase/vaadin-chromedriver stopped
#    resolving on Docker Hub as of July 2026).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND=noninteractive

# 2. OS-level dependencies Chrome needs to actually run headless, plus xvfb
#    for the virtual display SeleniumBase's xvfb=True expects.
RUN apt-get update && apt-get install -y --no-install-recommends \
        wget \
        curl \
        unzip \
        xvfb \
        libnss3 \
        libatk-bridge2.0-0 \
        libcups2 \
        libxcomposite1 \
        libxrandr2 \
        libgbm1 \
        libpango-1.0-0 \
        libasound2 \
        fonts-liberation \
    && wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y ./google-chrome-stable_current_amd64.deb \
    && rm google-chrome-stable_current_amd64.deb \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# 3. Working directory inside the container
WORKDIR /app

# 4. Install Python deps first (better layer caching — this layer only
#    rebuilds when requirements.txt changes, not on every code edit)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 5. Pull down a chromedriver build matching the Chrome version just installed
RUN seleniumbase get chromedriver

# 6. Copy the rest of the project in
COPY . /app

# 7. Leave this blank — docker-compose (for the bot) and cron (for the
#    scrapers) decide what command actually runs.
