"""비동기 FastAPI 애플리케이션 - 클린 아키텍처 적용"""
import logging
from typing import Annotated, Optional, List

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
# HTTPBearer removed for compatibility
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
    expires_at: Optional[str] = Field(None, description="권한 만료일 (entitlement 기반)")
    is_trial: Optional[bool] = Field(None, description="무료 체험 또는 무료 플랜 여부")

class GeneralSuccessResponse(BaseModel):
    success: bool = True
    message: str

class ResumeSuccessResponse(GeneralSuccessResponse):
    next_billing_date: str

class DeleteBillingKeyResponse(GeneralSuccessResponse):
    billing_key_id: str
    deleted_at: Optional[str]

class BillingsRequestModel(BaseModel):
    billingKey: str
    planId: int

class UserInfo(BaseModel):
    id: str
    email: Optional[str] = None
    full_name: Optional[str] = None

# ==================== FastAPI 앱 ====================
app = FastAPI(
    title="DataVision 구독 결제 API",
    description="PortOne을 이용한 구독 결제 시스템의 API 명세서입니다.",
    version="1.0.0"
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
def get_user_from_jwt(authorization: str = Header(None)) -> UserInfo:
    """JWT 토큰에서 사용자 정보 추출"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="JWT 토큰이 필요합니다")
    
    token = authorization.split(" ")[1]
    try:
        payload = jwt.decode(
            token, 
            SUPABASE_JWT_SECRET, 
            algorithms=["HS256"],
            audience="authenticated",
            options={"verify_aud": JWT_VERIFY_AUDIENCE}
        )
        
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="유효하지 않은 토큰입니다: sub 클레임이 없습니다.")
            
        user_metadata = payload.get("user_metadata", {})
        
        return UserInfo(
            id=user_id,
            email=payload.get("email"),
            full_name=user_metadata.get("full_name")
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="토큰이 만료되었습니다")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"유효하지 않은 토큰입니다: {str(e)}")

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
async def list_available_plans(is_test: bool = False):
    """사용 가능한 요금제 목록 조회 (비동기)"""
    plans = await db.get_active_plans(is_test)
    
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

@app.get("/api/subscription/status", response_model=Optional[SubscriptionStatusModel])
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

@app.post("/api/subscription/cancel", response_model=GeneralSuccessResponse)
async def cancel_subscription(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
):
    """구독 취소 (비동기)"""
    try:
        result = await subscription_service.cancel_subscription(user.id)
        return GeneralSuccessResponse(
            success=True,
            message=result.get("message", "구독이 취소되었습니다.")
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 취소 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 취소 중 오류가 발생했습니다.")

@app.post("/api/subscription/resume", response_model=ResumeSuccessResponse)
async def resume_subscription(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
):
    """취소된 구독 재개 (비동기)"""
    try:
        result = await subscription_service.resume_subscription(user.id)
        return ResumeSuccessResponse(
            success=True,
            message=result.get("message", "구독이 재개되었습니다."),
            next_billing_date=result.get("next_billing_date", "")
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 재개 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 재개 중 오류가 발생했습니다.")

@app.delete("/api/billing-keys/{billing_key_id}", response_model=DeleteBillingKeyResponse)
async def delete_billing_key(
    billing_key_id: str,
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
):
    """빌링키 삭제 (비동기)"""
    try:
        result = await billing_key_service.delete_billing_key(billing_key_id, user.id)
        return DeleteBillingKeyResponse(
            success=True,
            message=result.get("message", "빌링키가 삭제되었습니다."),
            billing_key_id=billing_key_id,
            deleted_at=result.get("deleted_at")
        )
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

@app.post("/api/payment-schedule/cancel")
async def cancel_payment_schedule_endpoint(
    schedule_id: Annotated[str, Body(embed=True, alias="scheduleId")],
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
):
    """결제 예약 취소 (비동기)"""
    logger.info(f"결제 예약 취소 요청 - User ID: {user.id}, Schedule ID: {schedule_id}")
    
    result = await payment_service.cancel_payment_schedule(schedule_id)
    
    if result["success"]:
        return result
    else:
        error_type = result.get("error_type", "UNKNOWN_ERROR")
        message = result.get("message", "결제 예약 취소에 실패했습니다.")
        
        # 에러 타입에 따른 적절한 HTTP 상태 코드 반환
        status_code_map = {
            "INVALID_REQUEST": 400,
            "UNAUTHORIZED": 401,
            "FORBIDDEN": 403,
            "BILLING_KEY_NOT_FOUND": 404,
            "PAYMENT_SCHEDULE_NOT_FOUND": 404,
            "BILLING_KEY_ALREADY_DELETED": 409,
            "PAYMENT_SCHEDULE_ALREADY_PROCESSED": 409,
            "PAYMENT_SCHEDULE_ALREADY_REVOKED": 409,
        }
        
        status_code = status_code_map.get(error_type, 500)
        raise HTTPException(status_code=status_code, detail=message)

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