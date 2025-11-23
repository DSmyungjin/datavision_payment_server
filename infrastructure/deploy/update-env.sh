#!/bin/bash
set -e

# Configuration
REGION="ap-northeast-2"
SERVICE_NAME="datavision-payment-server"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Updating App Runner environment variables...${NC}"

# Get service ARN
SERVICE_ARN=$(aws apprunner list-services --region $REGION --query "ServiceSummaryList[?ServiceName=='$SERVICE_NAME'].ServiceArn" --output text)

if [ -z "$SERVICE_ARN" ]; then
    echo -e "${RED}Service not found. Please deploy first using ./deploy-apprunner.sh${NC}"
    exit 1
fi

# Check if .env file exists
if [ -f .env.production ]; then
    echo -e "${GREEN}Loading variables from .env.production${NC}"
    source .env.production
elif [ -f .env ]; then
    echo -e "${YELLOW}Loading variables from .env (consider using .env.production)${NC}"
    source .env
else
    echo -e "${RED}No .env file found. Please create .env or .env.production${NC}"
    exit 1
fi

# Create update configuration
cat > update-config.json << EOF
{
    "SourceConfiguration": {
        "ImageRepository": {
            "ImageConfiguration": {
                "RuntimeEnvironmentVariables": {
                    "APP_ENV": "production",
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
                }
            }
        }
    }
}
EOF

echo -e "${GREEN}Updating service configuration...${NC}"
aws apprunner update-service \
    --service-arn $SERVICE_ARN \
    --cli-input-json file://update-config.json \
    --region $REGION

rm update-config.json

echo -e "${GREEN}Environment variables updated!${NC}"
echo -e "${YELLOW}The service will redeploy automatically with new variables.${NC}"