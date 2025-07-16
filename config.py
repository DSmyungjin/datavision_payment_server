"""설정 및 환경 변수 관리"""
import os
from datetime import timezone, timedelta
import dotenv

# 서울 시간(KST, UTC+9) 정의
KST = timezone(timedelta(hours=9))

# APP_ENV에 따라 다른 .env 파일 로드
app_env = os.getenv("APP_ENV", "development")
if app_env == "production":
    dotenv_path = ".env.production"
elif app_env == "development":
    dotenv_path = ".env.development"
else:
    dotenv_path = ".env"
dotenv.load_dotenv(dotenv_path=dotenv_path)

# 설정값 상수
SUBSCRIPTION_CURRENCY = "KRW"
DEFAULT_PAYMENT_HOUR = 10  # 정기 결제 시간 (오전 10시)
CORS_ALLOWED_ORIGINS = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3001").split(',')
PORTONE_IS_FOR_TEST = os.getenv("PORTONE_IS_FOR_TEST", "True").lower() == 'true'
JWT_VERIFY_AUDIENCE = os.getenv("JWT_VERIFY_AUDIENCE", "False").lower() == 'true'

# API Keys
PORTONE_V2_API_KEY_SECRET = os.environ["PORTONE_V2_API_KEY_SECRET"]
PORTONE_WEBHOOK_SECRET = os.environ.get("PORTONE_WEBHOOK_SECRET")
SUPABASE_JWT_SECRET = os.environ.get("SUPABASE_JWT_SECRET", "your-secret-key")