# GitHub Actions Setup for AWS App Runner Deployment

## Required GitHub Secrets

Add these secrets to your GitHub repository:
1. Go to Settings → Secrets and variables → Actions
2. Click "New repository secret"
3. Add each of the following:

### AWS Credentials
- `AWS_ACCESS_KEY_ID` - Your AWS Access Key ID
- `AWS_SECRET_ACCESS_KEY` - Your AWS Secret Access Key

### Application Secrets
- `SUPABASE_URL` - Your Supabase project URL
- `SUPABASE_SERVICE_ROLE_KEY` - Supabase service role key
- `SUPABASE_ANON_KEY` - Supabase anonymous key
- `SUPABASE_JWT_SECRET` - Supabase JWT secret
- `PORTONE_V2_API_KEY_SECRET` - PortOne API secret
- `PORTONE_WEBHOOK_SECRET` - PortOne webhook secret
- `CORS_ALLOWED_ORIGINS` - Comma-separated list of allowed origins

### Optional Configuration
- `PORTONE_IS_FOR_TEST` - Set to "false" for production (default: "false")
- `JWT_VERIFY_AUDIENCE` - Set to "true" for production (default: "true")

## How It Works

1. **Trigger**: Pushes to `main` branch or manual workflow dispatch
2. **Build**: Creates Docker image and pushes to ECR
3. **Deploy**: Creates or updates App Runner service with latest image
4. **Environment**: Automatically sets all environment variables from secrets
5. **Wait**: Monitors deployment status and shows service URL

## Manual Deployment

You can also trigger deployment manually:
1. Go to Actions tab
2. Select "Deploy to AWS App Runner"
3. Click "Run workflow"
4. Select branch and click "Run workflow"

## First-Time Setup

Before first deployment:

1. Create ECR repository:
```bash
aws ecr create-repository --repository-name datavision-payment-server --region ap-northeast-2
```

2. Create IAM user for GitHub Actions with these policies:
- `AmazonEC2ContainerRegistryFullAccess`
- `AWSAppRunnerFullAccess`

3. Add secrets to GitHub repository

4. Push to main branch to trigger deployment

## Monitoring Deployments

- Check Actions tab for deployment status
- View logs in App Runner console
- Service URL is shown at end of successful deployment