#!/bin/bash
set -e

# Configuration
FUNCTION_NAME="datavision-payment-authorizer"
REGION="ap-northeast-2"  # Seoul
RUNTIME="python3.11"
HANDLER="lambda_authorizer.lambda_handler"
ROLE_NAME="datavision-lambda-authorizer-role"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Starting Lambda Authorizer deployment...${NC}"

# Load environment variables
ENV_FILE=".env.development"
if [ "$1" == "prod" ]; then
    ENV_FILE=".env.production"
    echo -e "${RED}Deploying to PRODUCTION!${NC}"
    read -p "Are you sure? (y/N) " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

if [ -f $ENV_FILE ]; then
    echo -e "${GREEN}Loading variables from $ENV_FILE${NC}"
    source $ENV_FILE
else
    echo -e "${RED}No $ENV_FILE file found!${NC}"
    exit 1
fi

# Get AWS account ID
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

# Create deployment package
echo -e "${GREEN}Creating deployment package...${NC}"
rm -rf lambda-package
mkdir -p lambda-package

# Install dependencies
uv pip install -r lambda_requirements.txt --target lambda-package/

# Copy Lambda function
cp lambda_authorizer.py lambda-package/

# Create ZIP file
cd lambda-package
zip -r ../lambda-authorizer.zip .
cd ..

# Clean up package directory
rm -rf lambda-package

# Check if IAM role exists
ROLE_EXISTS=$(aws iam get-role --role-name $ROLE_NAME 2>/dev/null || echo "")

if [ -z "$ROLE_EXISTS" ]; then
    echo -e "${GREEN}Creating IAM role for Lambda...${NC}"
    
    # Create trust policy
    cat > trust-policy.json << EOF
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {
                "Service": "lambda.amazonaws.com"
            },
            "Action": "sts:AssumeRole"
        }
    ]
}
EOF

    # Create role
    aws iam create-role \
        --role-name $ROLE_NAME \
        --assume-role-policy-document file://trust-policy.json \
        --region $REGION

    # Attach basic Lambda execution policy
    aws iam attach-role-policy \
        --role-name $ROLE_NAME \
        --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole \
        --region $REGION

    # Clean up
    rm trust-policy.json

    # Wait for role to be available
    echo -e "${YELLOW}Waiting for IAM role to be available...${NC}"
    sleep 10
fi

# Get role ARN
ROLE_ARN=$(aws iam get-role --role-name $ROLE_NAME --query 'Role.Arn' --output text)

# Check if Lambda function exists
FUNCTION_EXISTS=$(aws lambda get-function --function-name $FUNCTION_NAME --region $REGION 2>/dev/null || echo "")

if [ -z "$FUNCTION_EXISTS" ]; then
    echo -e "${GREEN}Creating Lambda function...${NC}"
    
    aws lambda create-function \
        --function-name $FUNCTION_NAME \
        --runtime $RUNTIME \
        --role $ROLE_ARN \
        --handler $HANDLER \
        --zip-file fileb://lambda-authorizer.zip \
        --timeout 10 \
        --memory-size 128 \
        --environment Variables="{SUPABASE_URL=$SUPABASE_URL,SUPABASE_JWT_SECRET=$SUPABASE_JWT_SECRET,SUPABASE_ANON_KEY=$SUPABASE_ANON_KEY}" \
        --region $REGION
else
    echo -e "${GREEN}Updating Lambda function code...${NC}"
    
    # Update function code
    aws lambda update-function-code \
        --function-name $FUNCTION_NAME \
        --zip-file fileb://lambda-authorizer.zip \
        --region $REGION
    
    # Wait for update to complete
    echo -e "${YELLOW}Waiting for function update...${NC}"
    aws lambda wait function-updated \
        --function-name $FUNCTION_NAME \
        --region $REGION
    
    # Update environment variables
    echo -e "${GREEN}Updating environment variables...${NC}"
    aws lambda update-function-configuration \
        --function-name $FUNCTION_NAME \
        --environment Variables="{SUPABASE_URL=$SUPABASE_URL,SUPABASE_JWT_SECRET=$SUPABASE_JWT_SECRET,SUPABASE_ANON_KEY=$SUPABASE_ANON_KEY}" \
        --region $REGION
fi

# Clean up ZIP file
rm lambda-authorizer.zip

# Get function ARN
FUNCTION_ARN=$(aws lambda get-function --function-name $FUNCTION_NAME --region $REGION --query 'Configuration.FunctionArn' --output text)

echo -e "${GREEN}Lambda Authorizer deployed successfully!${NC}"
echo -e "${YELLOW}Function ARN: $FUNCTION_ARN${NC}"
echo -e "${YELLOW}To use with API Gateway:${NC}"
echo -e "1. In API Gateway, go to Authorizers"
echo -e "2. Create new Lambda Authorizer"
echo -e "3. Use this ARN: $FUNCTION_ARN"
echo -e "4. Set Token Source: Authorization"
echo -e "5. Authorization Caching: DISABLE (or use very short TTL like 30s)"
echo -e "   ${RED}Note: Caching can delay permission updates after subscription changes${NC}"