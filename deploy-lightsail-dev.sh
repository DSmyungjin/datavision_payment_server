#!/bin/bash
set -e

# Configuration
SERVICE_NAME="datavision-payment-dev"
REGION="ap-northeast-2"  # Seoul

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Starting AWS Lightsail Container deployment...${NC}"

# Check for async mode flag
APP_MODE="sync"
if [[ "$1" == "--async" ]]; then
    APP_MODE="async"
    echo -e "${YELLOW}Deploying in ASYNC mode${NC}"
fi

# Load development environment variables
if [ -f .env.development ]; then
    echo -e "${GREEN}Loading variables from .env.development${NC}"
    source .env.development
else
    echo -e "${RED}No .env.development file found!${NC}"
    exit 1
fi

# Check if service exists
SERVICE_EXISTS=$(aws lightsail get-container-services --region $REGION --query "containerServices[?containerServiceName=='$SERVICE_NAME'].containerServiceName" --output text 2>/dev/null || echo "")

if [ -z "$SERVICE_EXISTS" ]; then
    echo -e "${GREEN}Creating new Lightsail container service...${NC}"
    
    # Create container service
    aws lightsail create-container-service \
        --service-name $SERVICE_NAME \
        --power nano \
        --scale 1 \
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
echo -e "${GREEN}Building Docker image...${NC}"
docker build --platform linux/amd64 -t payment-server-dev .

# Create deployment configuration
cat > lightsail-deploy.json << EOF
{
    "containers": {
        "payment-server": {
            "image": "payment-server-dev",
            "environment": {
                "APP_ENV": "development",
                "APP_MODE": "${APP_MODE}",
                "PORTONE_IS_FOR_TEST": "${PORTONE_IS_FOR_TEST}",
                "JWT_VERIFY_AUDIENCE": "${JWT_VERIFY_AUDIENCE}",
                "SUPABASE_URL": "${SUPABASE_URL}",
                "SUPABASE_SERVICE_ROLE_KEY": "${SUPABASE_SERVICE_ROLE_KEY}",
                "SUPABASE_ANON_KEY": "${SUPABASE_ANON_KEY}",
                "SUPABASE_JWT_SECRET": "${SUPABASE_JWT_SECRET}",
                "PORTONE_V2_API_KEY_SECRET": "${PORTONE_V2_API_KEY_SECRET}",
                "PORTONE_WEBHOOK_SECRET": "${PORTONE_WEBHOOK_SECRET}",
                "CORS_ALLOWED_ORIGINS": "${CORS_ALLOWED_ORIGINS}",
                "APP_LOG_LEVEL": "${APP_LOG_LEVEL:-DEBUG}"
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
    --label payment-server-dev \
    --image payment-server-dev \
    --region $REGION

# Get the pushed image name
IMAGE_NAME=$(aws lightsail get-container-images --service-name $SERVICE_NAME --region $REGION --query "containerImages[0].image" --output text)

# Update deployment config with actual image name
sed -i.bak "s|\"image\": \"payment-server-dev\"|\"image\": \"$IMAGE_NAME\"|g" lightsail-deploy.json

# Deploy the container
echo -e "${GREEN}Deploying container...${NC}"
aws lightsail create-container-service-deployment \
    --service-name $SERVICE_NAME \
    --cli-input-json file://lightsail-deploy.json \
    --region $REGION

# Clean up
rm lightsail-deploy.json lightsail-deploy.json.bak

echo -e "${GREEN}Deployment started!${NC}"
echo -e "${YELLOW}Container URL: $CONTAINER_URL${NC}"
echo -e "${YELLOW}Deployment mode: $APP_MODE${NC}"
echo -e "${YELLOW}Note: It may take a few minutes for the deployment to complete.${NC}"
echo -e "${YELLOW}Check status with: aws lightsail get-container-services --region $REGION${NC}"