FROM python:3.10-slim

# Install system deps
RUN apt-get update && apt-get install -y \
    curl \
    wget \
    xvfb \
    libnss3 \
    libxss1 \
    libasound2 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdbus-1-3 \
    libxcomposite1 \
    libxrandr2 \
    libgbm1 \
    libpango-1.0-0 \
    libxshmfence1 \
    libxdamage1 \
    libxfixes3 \
    libxkbcommon0 \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*


# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Playwright browsers
RUN playwright install chromium

# Copy project
COPY . /app
WORKDIR /app

# Expose port
EXPOSE 7860

# Run Flask
ENV FLASK_APP=app.py
CMD ["flask", "run", "--host=0.0.0.0", "--port=7860"]
