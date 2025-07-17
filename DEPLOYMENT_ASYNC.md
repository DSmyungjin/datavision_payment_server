# Async Deployment Guide

## Overview

The deployment scripts now support deploying both sync and async versions of the payment server.

## Deployment Options

### Deploy Sync Version (Default)

```bash
# Development
./deploy-lightsail-dev.sh

# Production
./deploy-lightsail-prod.sh
```

### Deploy Async Version

```bash
# Development
./deploy-lightsail-dev.sh --async

# Production
./deploy-lightsail-prod.sh --async
```

## How It Works

1. **Dockerfile Updates**: The Dockerfile now accepts an `APP_MODE` environment variable that determines which version to run:
   - `APP_MODE=sync` (default): Runs `main.py`
   - `APP_MODE=async`: Runs `main_async.py`

2. **Deployment Scripts**: Both deployment scripts now:
   - Accept an optional `--async` flag
   - Pass the `APP_MODE` environment variable to the container
   - Display the deployment mode in the output

## Benefits

- **Gradual Migration**: You can test the async version in development before deploying to production
- **Easy Rollback**: Simply redeploy without the `--async` flag to switch back to sync
- **Same Infrastructure**: Both versions use the same container service and configuration

## Monitoring

After deployment, monitor:
- Response times
- Concurrent request handling
- Error rates
- Resource usage

The async version should show improved performance for concurrent requests.

## Examples

```bash
# Deploy async to development
./deploy-lightsail-dev.sh --async

# Deploy sync to production (default)
./deploy-lightsail-prod.sh

# Deploy async to production
./deploy-lightsail-prod.sh --async
```