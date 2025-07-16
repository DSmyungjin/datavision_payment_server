"""리팩토링된 FastAPI 애플리케이션 - 클린 아키텍처 적용"""
import logging
from typing import Annotated, Optional, List

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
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

# 서비스 import
from services.subscription_service import SubscriptionService
from services.payment_service import PaymentService
from services.billing_key_service import BillingKeyService
from services.webhook_service import WebhookService

# 데이터베이스 import
import database as db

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

# ==================== FastAPI App 초기화 ====================
app = FastAPI(
    title="DataVision 구독 결제 API",
    description="PortOne을 이용한 구독 결제 시스템의 API 명세서입니다.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==================== 의존성 주입 설정 ====================
# PortOne 클라이언트
portone_client = portone.PaymentClient(secret=PORTONE_V2_API_KEY_SECRET)

# 서비스 인스턴스 생성
payment_service = PaymentService(portone_client)
billing_key_service = BillingKeyService(portone_client)
subscription_service = SubscriptionService(payment_service, billing_key_service)
webhook_service = WebhookService(portone_client, payment_service)

# ==================== Health Check ====================
@app.get("/health")
async def health_check():
    """Health check endpoint for App Runner"""
    try:
        # Check database connection
        plans = db.get_active_plans()
        db_status = "healthy" if plans is not None else "unhealthy"
    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        db_status = "unhealthy"
    
    return {
        "status": "healthy",
        "database": db_status,
        "service": "payment-server",
        "version": "1.0.0"
    }

# ==================== 인증 관련 ====================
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
@app.get("/api/plans", response_model=List[PlanModel])
def list_available_plans():
    """사용 가능한 요금제 목록 조회"""
    plans = db.get_active_plans()
    return plans if plans else []

@app.post("/api/billings")
def process_billing_key_payment(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: BillingsRequestModel,
):
    """빌링키로 구독 시작 또는 재개"""
    try:
        result = subscription_service.process_billing_key_payment(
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

@app.get("/api/subscription/status", response_model=SubscriptionStatusModel)
def get_subscription_status(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """현재 구독 상태 조회"""
    status = subscription_service.get_subscription_status(user.id)
    if not status:
        raise HTTPException(status_code=404, detail="구독 정보를 찾을 수 없습니다.")
    return status

@app.post("/api/subscription/cancel", response_model=GeneralSuccessResponse)
def cancel_subscription(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """구독 취소"""
    try:
        result = subscription_service.cancel_subscription(user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 취소 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 취소 중 오류가 발생했습니다.")

@app.post("/api/subscription/resume", response_model=ResumeSuccessResponse)
def resume_subscription(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """취소한 구독 재개"""
    try:
        result = subscription_service.resume_subscription(user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"구독 재개 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="구독 재개 중 오류가 발생했습니다.")

@app.delete("/api/billing-keys/{billing_key_id}", response_model=DeleteBillingKeyResponse)
def delete_billing_key_endpoint(
    billing_key_id: str,
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
):
    """빌링키 삭제"""
    try:
        result = billing_key_service.delete_billing_key(billing_key_id, user.id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"빌링키 삭제 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail="빌링키 삭제 중 오류가 발생했습니다.")

@app.post("/api/payment/webhook")
async def receive_webhook(request: Request):
    """PortOne 웹훅 수신"""
    try:
        body = await request.body()
        
        if not PORTONE_WEBHOOK_SECRET:
            logger.error("웹훅 시크릿 키가 설정되지 않았습니다.")
            return {"error": "Internal Server Error"}, 500
        
        result = webhook_service.process_payment_webhook(body, dict(request.headers), PORTONE_WEBHOOK_SECRET)
        return result
        
    except ValueError as e:
        return {"error": str(e)}, 400
    except Exception as e:
        logger.error(f"웹훅 처리 중 예상치 못한 오류: {str(e)}")
        return {"error": "Internal Server Error"}, 500

@app.post("/api/payment-schedule/cancel")
def cancel_payment_schedule_endpoint(
    schedule_id: Annotated[str, Body(embed=True, alias="scheduleId")],
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
):
    """결제 예약 취소"""
    logger.info(f"결제 예약 취소 요청 - User ID: {user.id}, Schedule ID: {schedule_id}")
    
    result = payment_service.cancel_payment_schedule(schedule_id)
    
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