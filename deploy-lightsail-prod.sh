#!/bin/bash
set -e

# Configuration
SERVICE_NAME="datavision-payment-prod"
REGION="ap-northeast-2"  # Seoul

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Starting AWS Lightsail Container PRODUCTION deployment...${NC}"

# Check for async mode flag
APP_MODE="sync"
if [[ "$1" == "--async" ]]; then
    APP_MODE="async"
    echo -e "${YELLOW}Deploying in ASYNC mode${NC}"
fi

echo -e "${RED}WARNING: This will deploy to PRODUCTION environment (mode: $APP_MODE)!${NC}"
read -p "Are you sure you want to continue? (y/N) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo -e "${YELLOW}Deployment cancelled.${NC}"
    exit 1
fi

# Load production environment variables
if [ -f .env.production ]; then
    echo -e "${GREEN}Loading variables from .env.production${NC}"
    source .env.production
else
    echo -e "${RED}No .env.production file found!${NC}"
    exit 1
fi

# Check if service exists
SERVICE_EXISTS=$(aws lightsail get-container-services --region $REGION --query "containerServices[?containerServiceName=='$SERVICE_NAME'].containerServiceName" --output text 2>/dev/null || echo "")

if [ -z "$SERVICE_EXISTS" ]; then
    echo -e "${GREEN}Creating new Lightsail container service for PRODUCTION...${NC}"
    
    # Create container service with higher specs for production
    aws lightsail create-container-service \
        --service-name $SERVICE_NAME \
        --power micro \
        --scale 2 \
        --region $REGION
    
    echo -e "${YELLOW}Waiting for container service to be ready...${NC}"
    
    # Wait for service to be ready
    while true; do
        STATE=$(aws lightsail get-container-services --region $REGION --query "containerServices[?containerServiceName=='$SERVICE_NAME'].state" --output text)
        if [ "$STATE" = "READY" ]; then
            echo -e "${GREEN}Container service is ready!${NC}"
            break
        elif [ "$STATE" = "DISABLED" ] || [ "$STATE" = "DELETING" ]; then
            echo -e "${RED}Container service creation failed!${NC}"
            exit 1
        else
            echo "Current state: $STATE"
            sleep 10
        fi
    done
fi

# Get container service details
CONTAINER_URL=$(aws lightsail get-container-services --region $REGION --query "containerServices[?containerServiceName=='$SERVICE_NAME'].url" --output text)

# Build and push Docker image
echo -e "${GREEN}Building Docker image for PRODUCTION...${NC}"
docker build --platform linux/amd64 -t payment-server-prod .

# Create deployment configuration
cat > lightsail-deploy.json << EOF
{
    "containers": {
        "payment-server": {
            "image": "payment-server-prod",
            "environment": {
                "APP_ENV": "production",
                "APP_MODE": "${APP_MODE}",
                "PORTONE_IS_FOR_TEST": "${PORTONE_IS_FOR_TEST:-false}",
                "JWT_VERIFY_AUDIENCE": "${JWT_VERIFY_AUDIENCE:-true}",
                "SUPABASE_URL": "${SUPABASE_URL}",
                "SUPABASE_SERVICE_ROLE_KEY": "${SUPABASE_SERVICE_ROLE_KEY}",
                "SUPABASE_ANON_KEY": "${SUPABASE_ANON_KEY}",
                "SUPABASE_JWT_SECRET": "${SUPABASE_JWT_SECRET}",
                "PORTONE_V2_API_KEY_SECRET": "${PORTONE_V2_API_KEY_SECRET}",
                "PORTONE_WEBHOOK_SECRET": "${PORTONE_WEBHOOK_SECRET}",
                "CORS_ALLOWED_ORIGINS": "${CORS_ALLOWED_ORIGINS}",
                "APP_LOG_LEVEL": "${APP_LOG_LEVEL:-INFO}"
            },
            "ports": {
                "8000": "HTTP"
            }
        }
    },
    "publicEndpoint": {
        "containerName": "payment-server",
        "containerPort": 8000,
        "healthCheck": {
            "healthyThreshold": 2,
            "unhealthyThreshold": 2,
            "timeoutSeconds": 2,
            "intervalSeconds": 5,
            "path": "/"
        }
    }
}
EOF

# Push image to Lightsail
echo -e "${GREEN}Pushing image to Lightsail...${NC}"
aws lightsail push-container-image \
    --service-name $SERVICE_NAME \
    --label payment-server-prod \
    --image payment-server-prod \
    --region $REGION

# Get the pushed image name
IMAGE_NAME=$(aws lightsail get-container-images --service-name $SERVICE_NAME --region $REGION --query "containerImages[0].image" --output text)

# Update deployment config with actual image name
sed -i.bak "s|\"image\": \"payment-server-prod\"|\"image\": \"$IMAGE_NAME\"|g" lightsail-deploy.json

# Deploy the container
echo -e "${GREEN}Deploying container to PRODUCTION...${NC}"
aws lightsail create-container-service-deployment \
    --service-name $SERVICE_NAME \
    --cli-input-json file://lightsail-deploy.json \
    --region $REGION

# Clean up
rm lightsail-deploy.json lightsail-deploy.json.bak

echo -e "${GREEN}PRODUCTION deployment started!${NC}"
echo -e "${YELLOW}Container URL: $CONTAINER_URL${NC}"
echo -e "${YELLOW}Deployment mode: $APP_MODE${NC}"
echo -e "${YELLOW}Note: It may take several minutes for the deployment to complete.${NC}"
echo -e "${YELLOW}Check status with: aws lightsail get-container-services --region $REGION${NC}"