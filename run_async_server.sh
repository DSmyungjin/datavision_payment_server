#!/bin/bash

# Async server startup script

echo "🚀 Starting async payment server..."
echo "📍 Server will run on http://localhost:8001"
echo ""

# Run the async server with uvicorn
python -m uvicorn main_async:app --port 8001 --reload --log-level info