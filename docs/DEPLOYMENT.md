# AWS App Runner Deployment Guide

## Prerequisites

1. AWS CLI installed and configured
2. Docker installed
3. AWS account with appropriate permissions

## Step-by-Step Deployment

### 1. Configure AWS CLI
```bash
aws configure
# Enter your AWS Access Key ID
# Enter your AWS Secret Access Key
# Enter default region: ap-northeast-2
# Enter default output format: json
```

### 2. Test locally with Docker
```bash
# Build and run locally
docker build -t payment-server .
docker run -p 8000:8000 payment-server

# Test health endpoint
curl http://localhost:8000/health
```

### 3. Deploy to App Runner
```bash
# Run the deployment script
./deploy-apprunner.sh
```

### 4. Configure Environment Variables in AWS Console

After deployment, go to AWS App Runner console and add these environment variables:

1. Navigate to: https://console.aws.amazon.com/apprunner/
2. Select your service: `datavision-payment-server`
3. Go to "Configuration" tab
4. Click "Edit" in Environment variables section
5. Add the following variables:

```
SUPABASE_URL=<your-supabase-url>
SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>
SUPABASE_ANON_KEY=<your-anon-key>
SUPABASE_JWT_SECRET=<your-jwt-secret>
PORTONE_V2_API_KEY_SECRET=<your-portone-secret>
PORTONE_WEBHOOK_SECRET=<your-webhook-secret>
CORS_ALLOWED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
```

6. Click "Save and deploy"

### 5. Update Your Frontend

Update your frontend API endpoint to use the App Runner URL:
```javascript
const API_URL = 'https://xxxxx.ap-northeast-2.awsapprunner.com'
```

### 6. Configure PortOne Webhook

1. Go to PortOne dashboard
2. Update webhook URL to: `https://xxxxx.ap-northeast-2.awsapprunner.com/api/payment/webhook`

### 7. (Optional) Configure Custom Domain

1. In App Runner console, go to "Custom domains" tab
2. Click "Add domain"
3. Follow the instructions to verify domain ownership
4. Update DNS records as instructed

## Monitoring

- Check logs in App Runner console under "Logs" tab
- Monitor metrics in "Metrics" tab
- Set up CloudWatch alarms for critical metrics

## Updating the Service

To deploy updates:
```bash
# Make your code changes
# Commit to git
# Run deployment script again
./deploy-apprunner.sh
```

## Cost Optimization

App Runner charges:
- $0.007 per vCPU-hour
- $0.007 per GB-hour
- No charge when service is paused

To minimize costs:
1. Use minimum instance configuration (0.25 vCPU, 0.5 GB)
2. Enable auto-scaling with appropriate thresholds
3. Consider pausing service during development

## Troubleshooting

### Service won't start
- Check logs in App Runner console
- Verify all environment variables are set
- Test Docker image locally

### Database connection fails
- Verify SUPABASE_URL and keys are correct
- Check if Supabase allows connections from AWS IPs

### CORS errors
- Update CORS_ALLOWED_ORIGINS environment variable
- Include all frontend domains (with https://)

### Webhook not working
- Verify PORTONE_WEBHOOK_SECRET is set correctly
- Check App Runner logs for webhook errors
- Test webhook endpoint manually:
  ```bash
  curl -X POST https://your-service.awsapprunner.com/api/payment/webhook
  ```