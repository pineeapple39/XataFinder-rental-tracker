# 1. Start with a pre-built image that has Python, Chrome, and Chromium drivers ready
FROM seleniumbase/vaadin-chromedriver:latest

# 2. Set the working directory inside the container
WORKDIR /app

# 3. Copy all your project files from your server into the container
COPY . /app

# 4. Install your specific Python packages
RUN pip install --no-cache-dir pyTelegramBotAPI curl-cffi

# 5. Leave this blank for now; Docker Compose will decide who runs what!
