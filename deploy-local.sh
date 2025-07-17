#!/bin/bash
set -e

# Configuration
CONTAINER_NAME="payment-server-local"
PORT=8000

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Starting LOCAL Docker deployment...${NC}"

# Check for async mode flag
APP_MODE="async"

# Load environment variables
if [ -f .env.development ]; then
    echo -e "${GREEN}Loading variables from .env.development${NC}"
else
    echo -e "${RED}No .env.development file found!${NC}"
    exit 1
fi

# Stop and remove existing container if running
echo -e "${YELLOW}Stopping existing container if running...${NC}"
docker stop $CONTAINER_NAME 2>/dev/null || true
docker rm $CONTAINER_NAME 2>/dev/null || true

# Build Docker image
echo -e "${GREEN}Building Docker image...${NC}"
docker build --platform linux/amd64 -t payment-server-local .

# Run container with async or sync mode
echo -e "${GREEN}Running container in $APP_MODE mode...${NC}"

if [ "$APP_MODE" = "async" ]; then
    # Run with async mode
    docker run -d \
        --name $CONTAINER_NAME \
        -p $PORT:8000 \
        --env-file .env.development \
        -e APP_MODE=async \
        -e APP_ENV=development \
        payment-server-local \
        python main_async.py
else
    # Run with sync mode (default)
    docker run -d \
        --name $CONTAINER_NAME \
        -p $PORT:8000 \
        --env-file .env.development \
        -e APP_MODE=sync \
        -e APP_ENV=development \
        payment-server-local \
        python main.py
fi

# Wait for container to be ready
echo -e "${YELLOW}Waiting for server to be ready...${NC}"
sleep 3

# Check if container is running
if docker ps | grep -q $CONTAINER_NAME; then
    echo -e "${GREEN}✓ Server is running!${NC}"
    echo -e "${GREEN}Container: $CONTAINER_NAME${NC}"
    echo -e "${GREEN}URL: http://localhost:$PORT${NC}"
    echo -e "${GREEN}Mode: $APP_MODE${NC}"
    echo ""
    echo -e "${YELLOW}Useful commands:${NC}"
    echo "  View logs:    docker logs -f $CONTAINER_NAME"
    echo "  Stop server:  docker stop $CONTAINER_NAME"
    echo "  Remove:       docker rm $CONTAINER_NAME"
    echo ""
    
    # Show initial logs
    echo -e "${YELLOW}Initial logs:${NC}"
    docker logs $CONTAINER_NAME 2>&1 | head -20
else
    echo -e "${RED}✗ Failed to start server!${NC}"
    echo -e "${RED}Check logs with: docker logs $CONTAINER_NAME${NC}"
    exit 1
fi