"""비동기 FastAPI 애플리케이션 - 클린 아키텍처 적용"""
import logging
from typing import Annotated, Optional, List

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
import jwt

# 설정 import
from config import (
    CORS_ALLOWED_ORIGINS, 
    PORTONE_V2_API_KEY_SECRET,
    PORTONE_WEBHOOK_SECRET,
    SUPABASE_JWT_SECRET,
    JWT_VERIFY_AUDIENCE
)

# 비동기 서비스 import
from services.subscription_service_async import AsyncSubscriptionService
from services.payment_service_async import AsyncPaymentService
from services.billing_key_service_async import AsyncBillingKeyService
from services.webhook_service_async import AsyncWebhookService

# 비동기 데이터베이스 import
import database_async as db

# 비동기 PortOne 클라이언트 import
from portone_async import AsyncPortOneClient, cleanup_portone_executor

# ==================== 로깅 설정 ====================
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ==================== Pydantic Models ====================
class PlanModel(BaseModel):
    id: int
    name: str
    price: int
    billing_cycle: str = Field(..., description="결제 주기 (e.g., 'MONTHLY')")
    trial_period_days: int = Field(..., description="요금제가 제공하는 무료 체험 기간(일)")

class SubscriptionStatusModel(BaseModel):
    status: Optional[str] = Field(None, description="현재 구독 상태")
    plan_name: Optional[str] = Field(None, description="현재 구독중인 요금제 이름")
    price: Optional[int] = Field(None, description="요금제 가격")
    billing_cycle: Optional[str] = Field(None, description="결제 주기")
    started_at: Optional[str] = Field(None, description="구독 시작일")
    next_billing_date: Optional[str] = Field(None, description="다음 결제 예정일")
    canceled_at: Optional[str] = Field(None, description="구독 취소일")
    has_billing_key: bool = Field(..., description="현재 구독에 연결된 유효한 결제수단 존재 여부")
    billing_key_id: Optional[str] = Field(None, description="데이터베이스에 저장된 빌링키의 고유 ID")

class BillingsRequestModel(BaseModel):
    billingKey: str = Field(..., description="결제수단의 빌링키")
    planId: int = Field(..., description="구독할 요금제 ID")

class CancelSubscriptionModel(BaseModel):
    confirm: bool = Field(..., description="구독 취소 확인")

class ResumeSubscriptionModel(BaseModel):
    confirm: bool = Field(..., description="구독 재개 확인")

class UserInfo(BaseModel):
    id: str
    email: str
    full_name: Optional[str] = None

# ==================== FastAPI 앱 ====================
app = FastAPI(
    title="Payment Server API (Async)",
    description="Async version of the payment and subscription API using PortOne V2",
    version="2.0.0"
)

# CORS 설정
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== 전역 클라이언트 및 서비스 ====================
# 동기 PortOne 클라이언트 (비동기 래퍼를 위해 필요)
sync_portone_client = portone.PaymentClient(secret=PORTONE_V2_API_KEY_SECRET)

# 비동기 PortOne 클라이언트
portone_client = AsyncPortOneClient(sync_portone_client)

# 비동기 서비스 인스턴스
payment_service = AsyncPaymentService(portone_client)
billing_key_service = AsyncBillingKeyService(portone_client)
subscription_service = AsyncSubscriptionService(payment_service, billing_key_service)
webhook_service = AsyncWebhookService(portone_client, payment_service)

# ==================== Startup/Shutdown Events ====================
@app.on_event("startup")
async def startup_event():
    """애플리케이션 시작 시 비동기 클라이언트 초기화"""
    await db.init_async_clients()
    logger.info("비동기 데이터베이스 클라이언트 초기화 완료")

@app.on_event("shutdown")
async def shutdown_event():
    """애플리케이션 종료 시 리소스 정리"""
    await cleanup_portone_executor()
    logger.info("PortOne executor 정리 완료")

# ==================== 의존성 ====================
security = HTTPBearer()

async def get_user_from_jwt(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)]
) -> UserInfo:
    """JWT 토큰에서 사용자 정보 추출 (비동기)"""
    token = credentials.credentials
    
    try:
        payload = jwt.decode(
            token,
            SUPABASE_JWT_SECRET,
            algorithms=["HS256"],
            audience=JWT_VERIFY_AUDIENCE,
            options={"verify_aud": JWT_VERIFY_AUDIENCE is not None}
        )
        
        return UserInfo(
            id=payload.get("sub"),
            email=payload.get("email"),
            full_name=payload.get("user_metadata", {}).get("full_name")
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {str(e)}")

# ==================== API 엔드포인트 ====================

@app.get("/")
async def read_root():
    """헬스 체크 엔드포인트"""
    return {"status": "ok", "service": "payment-server-async"}

@app.get("/health")
async def health_check():
    """헬스 체크 엔드포인트 (AWS Lightsail용)"""
    return {"status": "healthy", "service": "payment-server-async"}

@app.get("/api/plans", response_model=List[PlanModel])
async def list_available_plans():
    """사용 가능한 요금제 목록 조회 (비동기)"""
    plans = await db.get_active_plans()
    
    return [
        PlanModel(
            id=plan['id'],
            name=plan['name'],
            price=plan['price'],
            billing_cycle=plan.get('billing_cycle', 'MONTHLY'),
            trial_period_days=plan.get('trial_period_days', 0)
        )
        for plan in plans
    ] if plans else []

@app.get("/api/subscriptions", response_model=Optional[SubscriptionStatusModel])
async def get_user_subscription(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
) -> Optional[SubscriptionStatusModel]:
    """사용자의 구독 상태 조회 (비동기)"""
    subscription_data = await subscription_service.get_subscription_status(user.id)
    
    if not subscription_data:
        return None
    
    return SubscriptionStatusModel(**subscription_data)

@app.post("/api/billings")
async def process_billing_key_payment(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: BillingsRequestModel,
):
    """빌링키로 구독 시작 또는 재개 (비동기)"""
    try:
        result = await subscription_service.process_billing_key_payment(
            user_id=user.id,
            billing_key=request_data.billingKey,
            plan_id=request_data.planId,
            user_info={"email": user.email, "full_name": user.full_name}
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"빌링키 결제 처리 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}")

@app.post("/api/cancel-subscription")
async def cancel_subscription(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: CancelSubscriptionModel = Body(...),
):
    """구독 취소 (비동기)"""
    if not request_data.confirm:
        raise HTTPException(status_code=400, detail="구독 취소를 확인해주세요.")
    
    try:
        result = await subscription_service.cancel_subscription(user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 취소 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 취소 중 오류가 발생했습니다.")

@app.post("/api/resume-subscription")
async def resume_subscription(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: ResumeSubscriptionModel = Body(...),
):
    """취소된 구독 재개 (비동기)"""
    if not request_data.confirm:
        raise HTTPException(status_code=400, detail="구독 재개를 확인해주세요.")
    
    try:
        result = await subscription_service.resume_subscription(user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 재개 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 재개 중 오류가 발생했습니다.")

@app.delete("/api/billing-keys/{billing_key_id}")
async def delete_billing_key(
    billing_key_id: str,
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
):
    """빌링키 삭제 (비동기)"""
    try:
        result = await billing_key_service.delete_billing_key(billing_key_id, user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"빌링키 삭제 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="빌링키 삭제 중 오류가 발생했습니다.")

@app.post("/api/payment/webhook")
async def receive_webhook(request: Request):
    """PortOne 웹훅 수신 (비동기)"""
    try:
        body = await request.body()
        headers = dict(request.headers)
        
        result = await webhook_service.process_payment_webhook(
            body, headers, PORTONE_WEBHOOK_SECRET
        )
        return result
    except ValueError as e:
        logger.error(f"웹훅 검증 실패: {str(e)}")
        return {"error": "Webhook verification failed"}, 401
    except Exception as e:
        logger.error(f"웹훅 처리 중 오류: {str(e)}")
        return {"error": "Webhook processing error"}, 500

# ==================== 개발/테스트용 엔드포인트 ====================
@app.delete("/api/test/cleanup-user/{user_id}")
async def cleanup_test_user(
    user_id: str,
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    confirm: bool = False,
):
    """테스트 사용자 데이터 정리 (비동기)"""
    # 권한 확인 (예: 관리자만 가능하도록)
    if user.email != "admin@example.com":
        raise HTTPException(status_code=403, detail="권한이 없습니다.")
    
    result = await db.cleanup_test_user_data(user_id, confirm_deletion=confirm)
    return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)