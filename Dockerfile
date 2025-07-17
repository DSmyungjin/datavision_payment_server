FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Expose port
EXPOSE 8000

# Default to sync version, but allow override with APP_MODE env var
ENV APP_MODE=sync

# Run the application based on APP_MODE
CMD if [ "$APP_MODE" = "async" ]; then \
        uvicorn main_async:app --host 0.0.0.0 --port 8000; \
    else \
        uvicorn main:app --host 0.0.0.0 --port 8000; \
    fi