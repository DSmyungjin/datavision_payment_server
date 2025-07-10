import json
import logging
import os
import uuid
from dataclasses import dataclass
from typing import Annotated, Optional, Dict, Any, List
from functools import wraps
from datetime import datetime, timedelta, timezone, date
from calendar import monthrange

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import dotenv
import jwt
import requests

# 데이터베이스 모듈 import
import database as db

# ==================== 환경 변수 및 로깅 설정 ====================

# 서울 시간(KST, UTC+9) 정의
KST = timezone(timedelta(hours=9))

# APP_ENV에 따라 다른 .env 파일 로드
app_env = os.getenv("APP_ENV", "development")
dotenv_path = ".env.production" if app_env == "production" else ".env"
dotenv.load_dotenv(dotenv_path=dotenv_path)

# 로깅 설정
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


# 설정값 상수
SUBSCRIPTION_CURRENCY = "KRW"
DEFAULT_PAYMENT_HOUR = 10  # 정기 결제 시간 (오전 10시)
CORS_ALLOWED_ORIGINS = os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3001").split(',')
PORTONE_IS_FOR_TEST = os.getenv("PORTONE_IS_FOR_TEST", "True").lower() == 'true'
JWT_VERIFY_AUDIENCE = os.getenv("JWT_VERIFY_AUDIENCE", "False").lower() == 'true'


@dataclass
class Item:
    id: str
    name: str
    price: int
    currency: portone.common.Currency


@dataclass
class BillingKeyPaymentRequest:
    billing_key: str

# ==================== Pydantic Models for API Docs ====================

class PlanModel(BaseModel):
    id: int
    name: str
    price: int
    billing_cycle: str = Field(..., description="결제 주기 (e.g., 'MONTHLY')")
    trial_period_days: int = Field(..., description="요금제가 제공하는 무료 체험 기간(일)")

class SubscriptionStatusModel(BaseModel):
    status: Optional[str] = Field(None, description="현재 구독 상태. 'active': 활성, 'canceled': 취소(만료일까지 사용 가능), 'past_due': 연체")
    plan_name: Optional[str] = Field(None, description="현재 구독중인 요금제 이름")
    price: Optional[int] = Field(None, description="요금제 가격")
    billing_cycle: Optional[str] = Field(None, description="결제 주기")
    started_at: Optional[datetime] = Field(None, description="구독 시작일")
    next_billing_date: Optional[date] = Field(None, description="다음 결제 예정일. 'canceled' 상태에서는 서비스 만료일을 의미합니다.")
    canceled_at: Optional[datetime] = Field(None, description="구독 취소일")
    has_billing_key: bool = Field(..., description="현재 구독에 연결된 유효한 결제수단(빌링키) 존재 여부")
    billing_key_id: Optional[str] = Field(None, description="데이터베이스에 저장된 빌링키의 고유 ID")

class GeneralSuccessResponse(BaseModel):
    success: bool = True
    message: str

class ResumeSuccessResponse(GeneralSuccessResponse):
    next_billing_date: date

class DeleteBillingKeyResponse(GeneralSuccessResponse):
    billing_key_id: str
    deleted_at: Optional[datetime]

class BillingsRequestModel(BaseModel):
    billingKey: str
    planId: int


app = FastAPI(
    title="DataVision 구독 결제 API",
    description="PortOne을 이용한 구독 결제 시스템의 API 명세서입니다.",
    version="1.0.0",
)

# CORS 설정 추가 (환경 변수 사용)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

portone_client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

# ==================== 공통 유틸리티 함수들 ====================

def format_payment_datetime(days_offset: int, hour: int = DEFAULT_PAYMENT_HOUR) -> str:
    """결제 날짜/시간 포맷팅 공통 함수"""
    target_date = datetime.now(KST) + timedelta(days=days_offset)
    formatted_date = target_date.replace(
        hour=hour, 
        minute=0, 
        second=0, 
        microsecond=0
    )
    # PortOne API는 UTC 시간을 요구하므로 UTC로 변환 후 Z 포맷으로 변경
    return formatted_date.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

def generate_payment_id(prefix: str) -> str:
    """결제 ID 생성 공통 함수"""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"

def get_payment_info_safely(payment_id: str) -> Optional[Dict[str, Any]]:
    """안전한 결제 정보 조회 공통 함수. Portone API 조회를 우선으로 합니다."""
    try:
        # 1. Portone API를 통해 최신 결제 정보 조회
        payment_info = portone_client.get_payment(payment_id=payment_id)
        
        # 2. Portone 응답에서 필수 정보 추출
        user_id = getattr(getattr(payment_info, 'customer', None), 'id', None)
        billing_key = getattr(payment_info, 'billing_key', None)
        amount_from_portone = getattr(getattr(payment_info, 'amount', None), 'total', None)
        
        # 3. DB에서 보조 정보 조회 (금액이 없는 경우 등)
        db_payment_info = db.get_payment_by_id(payment_id)
        amount_from_db = db_payment_info.get('amount') if db_payment_info else None
        
        # 4. 금액 결정 (Portone 응답을 우선)
        final_amount = amount_from_portone if amount_from_portone is not None else amount_from_db

        return {
            'payment_info': payment_info,
            'user_id': user_id,
            'billing_key': billing_key,
            'amount': final_amount
        }
    except Exception as e:
        logger.error(f"결제 정보 조회 중 오류 (ID: {payment_id}): {str(e)}")
        return None

def handle_portone_errors(func):
    """PortOne 예외 처리 데코레이터"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except portone.errors.InvalidRequestError as e:
            return {
                "success": False,
                "message": "잘못된 요청입니다. 요청 형식이나 값을 확인해주세요.",
                "error_type": "INVALID_REQUEST",
                "details": str(e)
            }
        except portone.errors.UnauthorizedError as e:
            return {
                "success": False,
                "message": "인증 정보가 올바르지 않습니다.",
                "error_type": "UNAUTHORIZED",
                "details": str(e)
            }
        except portone.errors.ForbiddenError as e:
            return {
                "success": False,
                "message": "요청이 거절되었습니다. 권한을 확인해주세요.",
                "error_type": "FORBIDDEN",
                "details": str(e)
            }
        except portone.errors.BillingKeyNotFoundError as e:
            return {
                "success": False,
                "message": "빌링키를 찾을 수 없습니다.",
                "error_type": "BILLING_KEY_NOT_FOUND",
                "details": str(e)
            }
        except portone.errors.BillingKeyAlreadyDeletedError as e:
            return {
                "success": False,
                "message": "빌링키가 이미 삭제되었습니다.",
                "error_type": "BILLING_KEY_ALREADY_DELETED",
                "details": str(e)
            }
        except portone.errors.PaymentScheduleNotFoundError as e:
            return {
                "success": False,
                "message": "결제 예약건을 찾을 수 없습니다.",
                "error_type": "PAYMENT_SCHEDULE_NOT_FOUND",
                "details": str(e)
            }
        except portone.errors.PaymentScheduleAlreadyExistsError as e:
            return {
                "success": False,
                "message": "결제 예약건이 이미 존재합니다.",
                "error_type": "PAYMENT_SCHEDULE_ALREADY_EXISTS",
                "details": str(e)
            }
        except portone.errors.PaymentScheduleAlreadyProcessedError as e:
            return {
                "success": False,
                "message": "결제 예약건이 이미 처리되었습니다.",
                "error_type": "PAYMENT_SCHEDULE_ALREADY_PROCESSED",
                "details": str(e)
            }
        except portone.errors.PaymentScheduleAlreadyRevokedError as e:
            return {
                "success": False,
                "message": "결제 예약건이 이미 취소되었습니다.",
                "error_type": "PAYMENT_SCHEDULE_ALREADY_REVOKED",
                "details": str(e)
            }
        except portone.errors.AlreadyPaidOrWaitingError as e:
            return {
                "success": False,
                "message": "결제가 이미 완료되었거나 대기중입니다.",
                "error_type": "ALREADY_PAID_OR_WAITING",
                "details": str(e)
            }
        except portone.errors.SumOfPartsExceedsTotalAmountError as e:
            return {
                "success": False,
                "message": "면세 금액 등 하위 항목들의 합이 전체 결제 금액을 초과했습니다.",
                "error_type": "SUM_OF_PARTS_EXCEEDS_TOTAL_AMOUNT",
                "details": str(e)
            }
        except Exception as e:
            return {
                "success": False,
                "message": "예상치 못한 오류가 발생했습니다.",
                "error_type": "UNKNOWN_ERROR",
                "details": str(e)
            }
    return wrapper

def create_scheduled_payment(
    billing_key: str,
    user_id: str,
    days_offset: int,
    payment_type: str,
    plan: dict,
    *,
    billing_key_id: str | None = None,
) -> Dict[str, Any]:
    """결제 예약 생성 공통 함수"""
    payment_time = format_payment_datetime(days_offset)
    payment_id = generate_payment_id(payment_type)
    
    logger.info(f"{payment_type} 결제 예약 - User ID: {user_id}, 예약 시간: {payment_time}, Plan: {plan['name']}")
    
    result = create_payment_schedule(billing_key, payment_id, payment_time, plan, user_id)
    
    if result["success"]:
        # 스케줄 시간을 datetime 객체로 변환
        scheduled_datetime = datetime.fromisoformat(payment_time.replace('Z', '+00:00'))
        
        # PortOne이 반환한 실제 schedule_id 추출
        actual_schedule_id = result.get("actual_schedule_id")
        
        # DB 저장 로직
        if payment_type == "trial_first":
            # 트라이얼 기간 계산 시 다음날 자정까지 포함하도록 +1일 추가
            next_billing_date = (datetime.now(KST) + timedelta(days=days_offset + 1)).date().isoformat()
            trial_subscription = db.start_trial(
                user_id,
                next_billing_date,
                payment_id,
                billing_key_id,
                plan['id'],
            )
            
            # 스케줄 히스토리에 기록 - payment_id와 actual_schedule_id 모두 저장
            if trial_subscription:
                db.create_payment_schedule_record(
                    subscription_id=trial_subscription['id'],
                    user_id=user_id,
                    pg_schedule_id=payment_id,  # 우리가 지정한 payment_id
                    actual_schedule_id=actual_schedule_id,  # PortOne이 부여한 실제 schedule_id
                    scheduled_time=scheduled_datetime,
                    plan_id=plan['id'],
                    reason="TRIAL_FIRST_PAYMENT"
                )
            
            return {
                "success": True,
                "schedule_id": payment_id,
                "actual_schedule_id": actual_schedule_id,
                "schedule_time": payment_time,
                "subscription_id": trial_subscription['id'] if trial_subscription else None,
                "message": f"{days_offset}일 무료 체험 후 자동 결제가 시작됩니다."
            }
        else:  # recurring
            subscription = db.get_user_subscription(user_id)
            if not subscription:
                return {"success": False, "message": "정기결제를 예약할 활성 구독을 찾을 수 없습니다."}
            db.save_payment_schedule(subscription['id'], payment_id, payment_time)
            
            # 스케줄 히스토리에 기록 - payment_id와 actual_schedule_id 모두 저장
            db.create_payment_schedule_record(
                subscription_id=subscription['id'],
                user_id=user_id,
                pg_schedule_id=payment_id,  # 우리가 지정한 payment_id
                actual_schedule_id=actual_schedule_id,  # PortOne이 부여한 실제 schedule_id
                scheduled_time=scheduled_datetime,
                plan_id=plan['id'],
                reason="RECURRING_PAYMENT"
            )
            
            return {
                "success": True,
                "schedule_id": payment_id,
                "actual_schedule_id": actual_schedule_id,
                "schedule_time": payment_time,
                "message": f"{days_offset}일 후 정기 결제가 예약되었습니다."
            }
    else:
        return {
            "success": False,
            "message": f"결제 예약에 실패했습니다: {result['message']}"
        }

def calculate_next_monthly_payment_date() -> datetime:
    """다음 월 정기 결제 날짜 계산 (베스트 프랙티스)"""
    now = datetime.now(KST) # 서울 시간 기준으로 계산
    current_day = now.day
    
    # 다음 달 같은 날짜로 설정
    if now.month == 12:
        next_year = now.year + 1
        next_month = 1
    else:
        next_year = now.year
        next_month = now.month + 1
    
    # 다음 달의 마지막 날 확인
    _, last_day_of_next_month = monthrange(next_year, next_month)
    
    # 현재 날짜가 다음 달에 존재하지 않는 경우 (예: 1/31 -> 2/28)
    if current_day > last_day_of_next_month:
        next_payment_day = last_day_of_next_month
    else:
        next_payment_day = current_day
    
    # 같은 시간으로 설정하되, 더 안전한 시간으로 조정 (예: 오전 10시)
    next_payment_date = datetime(
        year=next_year,
        month=next_month,
        day=next_payment_day,
        hour=DEFAULT_PAYMENT_HOUR,  # 설정된 시간으로 고정 (베스트 프랙티스)
        minute=0,
        second=0,
        microsecond=0,
        tzinfo=KST # 서울 시간대로 설정
    )
    
    return next_payment_date

def save_payment_record_with_status(
    payment_id: str,
    user_id: str,
    amount: int,
    status: str,
    context: str = "manual"
):
    """결제 기록 저장 공통 함수 (database.py의 멱등·안전 래퍼 사용)"""

    # database.py의 save_payment_record_safely는 중복 처리 방지 및 상세 결과 반환을 지원한다.
    db.save_payment_record_safely(
        payment_id=payment_id,
        user_id=user_id,
        amount=amount,
        status=status,
        operation_context=context,
    )

# ==================== 기존 함수들 ====================

class UserInfo(BaseModel):
    id: str
    email: Optional[str] = None
    full_name: Optional[str] = None

def get_user_from_jwt(authorization: str = Header(None)) -> UserInfo:
    """JWT 토큰에서 사용자 정보 추출 (객체로 반환)"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="JWT 토큰이 필요합니다")
    
    token = authorization.split(" ")[1]
    try:
        # Supabase JWT 검증
        payload = jwt.decode(
            token, 
            os.environ.get("SUPABASE_JWT_SECRET", "your-secret-key"), 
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


@app.get("/api/plans",
         response_model=List[PlanModel],
         summary="사용 가능한 요금제 목록 조회",
         description="고객에게 제공되는 모든 활성 요금제 목록을 반환합니다. 이 정보를 사용하여 사용자에게 요금제 선택 화면을 보여줄 수 있습니다.")
def list_available_plans():
    """
    고객에게 제공되는 활성 요금제 목록을 반환합니다.
    """
    plans = db.get_active_plans()
    if not plans:
        # NOTE: 일반적으로 요금제가 없는 경우는 서비스 설정 오류에 가깝지만,
        # 클라이언트가 빈 목록을 정상적으로 처리할 수 있도록 200 OK와 빈 리스트를 반환합니다.
        return []
    return plans


async def get_raw_body(request: Request):
    return await request.body()


# 빌링키 결제 처리 엔드포인트 (자동 정책 적용)
@app.post("/api/billings",
          summary="빌링키로 구독 시작 또는 재개",
          description="""새로운 빌링키(결제수단)를 등록하고 구독을 시작/재개합니다.
          
                      서버는 사용자의 상태를 자동으로 파악하여 다음 중 하나의 시나리오를 실행합니다.

                      - **A) 신규 사용자**: 플랜에 명시된 트라이얼 기간을 시작하고, 기간 만료 후 자동 결제를 예약합니다.
                      - **B) 구독 만료/없는 사용자**: 즉시 1회 결제를 실행하고, 다음 달부터 정기결제를 예약합니다.
                      - **C) 구독을 취소했지만 혜택 기간이 남은 사용자**: 즉시 결제 없이, 남은 혜택 기간 만료일에 맞춰 새 결제수단으로 자동 결제를 예약하며 구독을 재개합니다.
                      - **D) 이미 활성 구독 사용중**: 빌링키만 교체합니다.
                      """,
          responses={
              200: {"description": "요청이 성공적으로 처리됨. 응답 `body`의 `type` 필드를 확인하여 결과를 처리하세요. (e.g., 'trial', 'immediate_with_recurring', 'resumed_with_new_key')"},
              404: {"description": "요청한 `planId`가 존재하지 않음"},
              500: {"description": "PortOne API 오류 또는 서버 내부 오류"}
          })
def process_billing_key_payment(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: BillingsRequestModel,
):
    """빌링키를 이용한 자동 결제 API - 새로운 Entitlement 기반 로직"""
    
    user_id = user.id
    billing_key = request_data.billingKey
    plan_id = request_data.planId

    logger.info(f"빌링키 결제 요청 - User ID: {user_id}, Plan ID: {plan_id}")
    
    try:
        # 1. 요금제 정보 조회 및 검증
        plan = db.get_plan_by_id(plan_id)
        if not plan or not plan.get('is_active'):
            raise HTTPException(status_code=404, detail="요금제를 찾을 수 없거나 활성화되지 않았습니다.")

        # 2. 사용자의 현재 '활성' 권한 확인
        active_entitlement = db.get_user_active_entitlement(user_id, plan_id)

        # 3. 시나리오 분기
        # 시나리오 A: 유효한 권한이 이미 존재함 (업그레이드/변경 등은 별도 API에서 처리)
        if active_entitlement:
            subscription = db.get_user_subscription(user_id) # status: active 인 구독
            if subscription:
                # 빌링키만 교체하는 경우
                return handle_active_user_update_billing_key(user_id, billing_key, plan['id'])
            else: # 구독은 취소(canceled)했지만 권한은 남은 경우 -> 재개
                return resume_subscription_with_new_key(user_id, billing_key, plan, active_entitlement)

        # 시나리오 B: 유효한 권한이 없음 -> 신규 구독 또는 만료 후 재구독
        # B-1. 이전에 트라이얼을 한 번이라도 사용했는지 확인 (구독 기록 전체 조회)
        subscription_history = db.get_user_subscription_status(user_id) # 가장 최신 구독 기록
        has_used_trial = bool(subscription_history)

        if not has_used_trial and plan.get('trial_period_days', 0) > 0:
            # 트라이얼 사용한 적 없고, 플랜이 트라이얼을 제공 -> 신규 트라이얼
            return handle_trial_user_payment(user_id, billing_key, plan)
        else:
            # 트라이얼 사용했거나, 플랜이 트라이얼 미제공 -> 즉시 결제
            payment_id = generate_payment_id("payment")
            return handle_existing_user_payment(user, billing_key, payment_id, plan)
            
    except Exception as e:
        logger.error(f"빌링키 결제 처리 중 예상치 못한 오류: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}"
        )

def resume_subscription_with_new_key(user_id: str, billing_key: str, plan: dict, entitlement: dict):
    """(NEW) 권한은 남았지만 구독이 취소된 사용자가 새 빌링키로 재개하는 경우"""
    logger.info(f"구독 재개 처리 (새 빌링키) - User ID: {user_id}")
    
    # 1. 새 빌링키 저장
    billing_key_id = db.save_billing_key(user_id, billing_key)
    if not billing_key_id:
        raise HTTPException(status_code=500, detail="새로운 결제 수단 저장에 실패했습니다.")

    # 2. 기존 구독(canceled)을 찾아 상태를 active로 변경, 빌링키 ID 업데이트
    subscription_id = entitlement.get('subscription_id')
    db.update_subscription(
        subscription_id=subscription_id,
        status='active',
        billing_key_id=billing_key_id,
        plan_id=plan['id'] # 요금제 변경도 지원
    )

    # 3. 남은 권한 만료일에 맞춰 PortOne 결제 새로 예약
    expires_at = datetime.fromisoformat(entitlement['expires_at'].replace('Z', '+00:00')).astimezone(KST)
    time_to_pay = expires_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    payment_id = generate_payment_id("recurring")
    
    schedule_result = create_payment_schedule(billing_key, payment_id, time_to_pay, plan, user_id)

    if not schedule_result.get("success"):
        # 여기서 실패하면 롤백을 고려해야 하지만, 일단 에러를 발생시켜 문제를 알림
        raise HTTPException(status_code=500, detail=f"결제 예약에 실패했습니다: {schedule_result.get('message')}")

    # 4. 구독 정보의 pg_schedule_id 업데이트
    db.update_subscription(subscription_id=subscription_id, pg_schedule_id=payment_id)

    return {
        "success": True,
        "type": "resumed_with_new_key",
        "message": "구독이 성공적으로 재개되었습니다. 남은 기간 만료 후 새 결제 수단으로 자동 결제됩니다.",
        "next_payment_date": expires_at.date().isoformat()
    }

def handle_trial_user_payment(user_id: str, billing_key: str, plan: dict):
    """신규 사용자 트라이얼 처리: DB에서 트라이얼 기간 조회"""
    logger.info(f"신규 사용자 트라이얼 처리 - User ID: {user_id}")
    
    trial_days = plan.get('trial_period_days', 0)
    if not (trial_days > 0 and plan.get('is_trial_allowed', True)):
        raise HTTPException(status_code=400, detail="이 플랜은 무료 체험을 제공하지 않습니다.")
        
    # 빌링키를 먼저 저장해 ID 확보
    billing_key_id = db.save_billing_key(user_id, billing_key)

    # N일 후 첫 결제 예약 - 공통 함수 사용 (billing_key_id 포함)
    result = create_scheduled_payment(
        billing_key,
        user_id,
        trial_days,
        "trial_first",
        plan,
        billing_key_id=billing_key_id,
    )

    if result["success"]:
        return {
            "success": True,
            "type": "trial",
            "trial_days": trial_days,
            "schedule_id": result["schedule_id"],
            "schedule_time": result["schedule_time"],
            "subscription_id": result.get("subscription_id"),
            "message": f"{trial_days}일 무료 체험 후 자동 결제가 시작됩니다."
        }
    else:
        raise HTTPException(
            status_code=500,
            detail=f"트라이얼 결제 예약에 실패했습니다: {result['message']}"
        )
    
def handle_existing_user_payment(user: UserInfo, billing_key: str, payment_id: str, plan: dict):
    """기존 사용자 처리: 즉시 결제 + 1개월 후 정기결제"""
    user_id = user.id
    logger.info(f"기존 사용자 즉시 결제 처리 - User ID: {user_id}")
    
    try:
        # 1. 즉시 결제 실행
        payment_response = portone_client.pay_with_billing_key(
            payment_id=payment_id,
            billing_key=billing_key,
            order_name=plan['name'],
            customer=portone.common.CustomerInput(
                id=user_id,
                name=portone.common.CustomerNameInput(
                    full=user.full_name or "고객명" # JWT에서 이름 사용, 없으면 기본값
                ),
                email=user.email or "customer@example.com" # JWT에서 이메일 사용
            ),
            amount=portone.common.PaymentAmountInput(
                total=plan['price']
            ),
            currency=SUBSCRIPTION_CURRENCY,
            products=[
                portone.common.PaymentProduct(
                    id=f"plan_{plan['id']}",
                    name=plan['name'],
                    amount=plan['price'],
                    quantity=1
                )
            ]
        )
        
        logger.info(f"기존 사용자 즉시 결제 성공: {payment_response}")
        
        # 1.1. 결제 기록 DB에 저장 - 공통 함수 사용
        save_payment_record_with_status(payment_id, user_id, plan['price'], "PAID")
        
        # 1.2. 구독 생성 또는 재활성화 (빌링키 정보 포함) - next_billing_date 계산해서 전달
        next_billing_date = (datetime.now(KST) + timedelta(days=30)).date().isoformat()

        # 기존에 구독 기록이 있는지 확인하고, 있으면 업데이트, 없으면 생성
        subscription = db.get_user_subscription_status(user_id)
        if subscription:
            # 기존 구독이 있다면 재활성화 (상태, 빌링키, 다음 결제일 등 업데이트)
            # 이 함수는 내부적으로 새 빌링키를 저장하고, 기존 구독을 업데이트해야 합니다.
            subscription_info = db.reactivate_subscription(
                user_id=user_id,
                billing_key=billing_key,
                next_billing_date=next_billing_date,
                plan_id=plan['id']
            )
        else:
            # 구독 기록이 전혀 없다면 새로 생성
            subscription_info = db.create_full_subscription(
                user_id=user_id,
                billing_key=billing_key,
                next_billing_date=next_billing_date,
                plan_id=plan['id']
            )
        
        # 2. 1개월 후 정기 결제 예약 - 공통 함수 사용
        next_payment_schedule = create_scheduled_payment(billing_key, user_id, 30, "recurring", plan)
        
        # 추가된 로직: 생성된 스케줄 ID를 DB에 저장하여 추적 가능하도록 함
        if next_payment_schedule and next_payment_schedule.get("success"):
            schedule_id = next_payment_schedule.get("schedule_id")
            sub_id = subscription_info.get("subscription_id") if subscription_info else None
            
            if schedule_id and sub_id:
                db.update_subscription(
                    subscription_id=sub_id,
                    pg_schedule_id=schedule_id
                )
                logger.info(f"구독 정보에 다음 결제 스케줄(ID: {schedule_id})을 업데이트했습니다.")
        
        response_data = {
            "success": True,
            "type": "immediate_with_recurring",
            "payment_id": payment_id,
            "subscription_id": subscription_info.get("subscription_id") if subscription_info else None,
            "message": "결제가 완료되었고, 다음 달부터 정기결제가 시작됩니다."
        }
        
        # 정기 결제 예약 결과 포함
        if next_payment_schedule:
            if next_payment_schedule["success"]:
                response_data["next_payment"] = {
                    "scheduled": True,
                    "schedule_id": next_payment_schedule.get("schedule_id"),
                    "schedule_time": next_payment_schedule.get("schedule_time"),
                    "message": next_payment_schedule.get("message")
                }
            else:
                response_data["next_payment"] = {
                    "scheduled": False,
                    "error": next_payment_schedule.get("message"),
                    "warning": "즉시 결제는 성공했지만 정기결제 예약에 실패했습니다."
                }
        
        return response_data
        
    except portone.errors.InvalidRequestError as e:
        logger.error(f"즉시 결제 실패 - 잘못된 요청: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=400, detail=f"잘못된 결제 요청입니다: {str(e)}")
    except portone.errors.UnauthorizedError as e:
        logger.error(f"즉시 결제 실패 - 인증 오류: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=401, detail="결제 인증에 실패했습니다.")
    except portone.errors.BillingKeyNotFoundError as e:
        logger.error(f"즉시 결제 실패 - 빌링키 없음: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=404, detail="빌링키를 찾을 수 없습니다.")
    except portone.errors.BillingKeyAlreadyDeletedError as e:
        logger.error(f"즉시 결제 실패 - 빌링키 삭제됨: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=410, detail="빌링키가 삭제되어 결제할 수 없습니다.")

def handle_active_user_update_billing_key(user_id: str, billing_key: str, plan_id: int):
    """남은 이용 기간이 충분한 활성 구독자가 빌링키만 변경하고자 할 때"""

    try:
        billing_key_id = db.save_billing_key(user_id, billing_key)
        update_success = db.update_subscription(user_id=user_id, billing_key_id=billing_key_id, plan_id=plan_id)

        if update_success:
            return {
                "success": True,
                "type": "update_billing_key_only",
                "message": "빌링키가 업데이트되었습니다. 남은 이용 기간 후 자동 결제가 진행됩니다.",
            }
        else:
            raise Exception("구독 업데이트 실패")

    except Exception as e:
        logger.error(f"활성 구독 빌링키 업데이트 실패: {str(e)}")
        raise HTTPException(status_code=500, detail="빌링키 변경 중 오류가 발생했습니다.")

# ==================== 웹훅 관련 함수들 ====================

class WebhookHandler:
    """웹훅 처리 공통 클래스"""
    
    @staticmethod
    def process_payment_webhook(payment_id: str, status: str, failure_reason: str = None):
        """결제 웹훅 처리 공통 함수"""
        
        # 1. 결제 정보 조회
        payment_data = get_payment_info_safely(payment_id)
        if not payment_data:
            logger.error(f"웹훅 처리 실패: 결제 정보(ID: {payment_id})를 찾을 수 없습니다.")
            return

        user_id = payment_data.get('user_id')
        amount = payment_data.get('amount')

        if not user_id or amount is None:
            logger.error(f"웹훅 처리 실패: 결제 정보에 user_id 또는 amount가 없습니다. (ID: {payment_id})")
            return
            
        # 2. 결제 기록 저장/업데이트 (과거 update_payment_status 대체)
        # save_payment_record_safely가 멱등성을 보장하여 중복 처리를 방지함
        db.save_payment_record_safely(
            payment_id=payment_id,
            user_id=user_id,
            amount=amount,
            status=status.lower(),  # DB는 소문자 status를 사용할 수 있으므로 소문자로 통일
            operation_context="webhook"
        )
        
        # 3. 상태에 따른 후속 처리
        if status == "Paid":
            db.handle_successful_payment_webhook(payment_id, user_id, amount)
        elif status == "Failed":
            db.handle_failed_payment_webhook(payment_id, user_id, failure_reason)

# 웹훅용 엔드포인트 (고도화된 버전)
@app.post("/api/payment/webhook")
async def receive_webhook(request: Request, body=Depends(get_raw_body)):
    try:
        webhook_secret = os.environ.get("PORTONE_WEBHOOK_SECRET")
        if not webhook_secret:
            logger.error("웹훅 시크릿 키가 설정되지 않았습니다.")
            return {"error": "Internal Server Error"}, 500

        # 1. 웹훅 메시지 검증
        try:
            webhook = portone.webhook.verify(
                webhook_secret,
                body.decode("utf-8"),
                request.headers,
            )
        
        except portone.webhook.WebhookVerificationError:
            logger.error("웹훅 검증 실패")
            return {"error": "Webhook verification failed"}, 400
        print(f"webhook{webhook}")
        # webhook이 dict인지 객체인지 확인
        logger.info(f"웹훅 검증 성공 - Type: {type(webhook)}, Content: {webhook}")
        
        # 2. webhook이 dict인 경우와 객체인 경우를 모두 처리
        webhook_data = webhook if isinstance(webhook, dict) else getattr(webhook, 'data', {})
        
        # 3. 결제 관련 정보일 경우만 처리 (payment_id 또는 paymentId 모두 지원)
        if "payment_id" in webhook_data:
            payment_id = webhook_data["payment_id"]
        elif "paymentId" in webhook_data:
            payment_id = webhook_data["paymentId"]
        else:
            logger.info("결제 관련이 아닌 웹훅 이벤트 수신")
            return {"status": "ok"}, 200
        
        logger.info(f"웹훅 수신 - Payment ID: {payment_id}")
        
        # 4. PortOne 결제내역 단건조회 API 호출
        try:
            payment_response = portone_client.get_payment(payment_id=payment_id)
            print(f"payment_response{payment_response}")
            if payment_response is None:
                logger.warning(f"웹훅 정보와 일치하는 결제건이 실제로는 존재하지 않음: {payment_id}")
                return {"status": "ok"}, 200
            
            # 5. 결제 정보에서 필요한 데이터 추출
            # payment_response의 타입 이름에서 상태를 추출 (예: PaidPayment -> PAID)
            response_type = type(payment_response).__name__
            if response_type.endswith('Payment'):
                status = response_type.replace('Payment', '').upper()
            else:
                status = getattr(payment_response, 'status', 'UNKNOWN')
            
            amount = getattr(getattr(payment_response, 'amount', None), 'total', None)
            customer = getattr(payment_response, 'customer', None)
            portone_customer_id = getattr(customer, 'id', None) if customer else None
            billing_key = getattr(payment_response, 'billing_key', None)
            
            # billing_key로 실제 user_id 찾기
            user_id = None
            if billing_key:
                billing_key_info = db.get_billing_key_by_key(billing_key)
                if billing_key_info:
                    user_id = billing_key_info.get('user_id')
                else:
                    logger.warning(f"빌링키 {billing_key}에 해당하는 사용자를 찾을 수 없습니다.")
            
            # payment_id가 우리가 생성한 것인 경우 (trial_first_, recurring_ 등) pg_schedule_id로 user_id 찾기
            if not user_id and (payment_id.startswith("trial_first_") or payment_id.startswith("recurring_")):
                schedule_info = db.get_payment_schedule_by_id(payment_id)
                if schedule_info:
                    user_id = schedule_info.get('user_id')
            
            logger.info(f"결제 정보 조회 성공 - Payment ID: {payment_id}, Status: {status}, User ID: {user_id}")
            
            # 6. 상태에 따른 처리
            if status == "PAID" or response_type == "PaidPayment":
                # 결제 성공 처리
                if user_id and amount is not None:
                    # DB에 결제 기록 저장
                    db.save_payment_record_safely(
                        payment_id=payment_id,
                        user_id=user_id,
                        amount=amount,
                        status="paid",
                        operation_context="webhook"
                    )
                    
                    # 구독 관련 후속 처리
                    db.handle_successful_payment_webhook(payment_id, user_id, amount)
                    
                    # 스케줄 히스토리 업데이트
                    if payment_id.startswith("trial_first_") or payment_id.startswith("recurring_"):
                        db.update_payment_schedule_status(
                            payment_id,
                            "completed",
                            "PAYMENT_COMPLETED"
                        )
                        
                        # 다음 정기 결제 예약
                        if billing_key:
                            setup_next_recurring_payment(payment_id, user_id, billing_key)
                else:
                    logger.error(f"결제 성공했지만 필수 정보 누락 - Payment ID: {payment_id}, User ID: {user_id}, Amount: {amount}")
            
            elif status == "FAILED":
                # 결제 실패 처리
                if user_id:
                    failure_reason = getattr(payment_response, 'failureReason', 'Unknown')
                    db.save_payment_record_safely(
                        payment_id=payment_id,
                        user_id=user_id,
                        amount=amount or 0,
                        status="failed",
                        operation_context="webhook"
                    )
                    db.handle_failed_payment_webhook(payment_id, user_id, failure_reason)
            
            elif status in ["VIRTUAL_ACCOUNT_ISSUED", "READY", "PAY_PENDING"]:
                # 대기 상태 처리
                logger.info(f"결제 대기 상태 - Payment ID: {payment_id}, Status: {status}")
            
            else:
                logger.warning(f"처리되지 않은 결제 상태 - Payment ID: {payment_id}, Status: {status}")
                
        except Exception as e:
            logger.error(f"결제 정보 조회 중 오류 - Payment ID: {payment_id}, Error: {str(e)}")
            # 에러가 발생해도 웹훅은 성공으로 처리 (재시도 방지)
            return {"status": "ok"}, 200
        
        return {"status": "ok"}, 200
        
    except Exception as e:
        logger.error(f"웹훅 처리 중 예상치 못한 오류: {str(e)}")
        return {"error": "Internal Server Error"}, 500

# 기존 핸들러 함수들은 새로운 웹훅 처리 방식으로 대체됨
# 아래 함수들은 하위 호환성을 위해 남겨둠 (추후 제거 예정)

def setup_next_recurring_payment(payment_id: str, user_id: str, billing_key: str):
    """정기 결제 다음 회차 자동 예약"""
    try:
        # 중요: 다음 결제를 예약하기 전, 사용자가 그 사이에 구독을 취소하지 않았는지 확인합니다.
        subscription = db.get_user_subscription(user_id, include_details=True)
        if not subscription or subscription.get("status") != "active":
            logger.warning(f"정기 결제 자동 예약 건너뜀: 사용자(ID: {user_id})의 구독이 활성 상태가 아님 (상태: {subscription.get('status') if subscription else '없음'}).")
            return

        plan = subscription.get('plans')
        if not plan:
            logger.error(f"정기 결제 자동 예약 실패: 구독에 연결된 요금제 정보를 찾을 수 없습니다. Subscription ID: {subscription['id']}")
            return

        # 다음 정기 결제 주기 결정 (베스트 프랙티스: 일정한 주기 유지)
        next_payment_date = calculate_next_monthly_payment_date()
        days_until_next = (next_payment_date - datetime.now(KST)).days
        
        # 공통 함수 사용하여 다음 정기 결제 예약
        result = create_scheduled_payment(billing_key, user_id, days_until_next, "recurring", plan)
        
        if result["success"]:
            logger.info(f"정기 결제 다음 회차 예약 완료 - Schedule ID: {result['schedule_id']}")
        else:
            logger.error(f"정기 결제 다음 회차 예약 실패: {result['message']}")
    
    except Exception as e:
        logger.error(f"정기 결제 자동 예약 중 오류: {str(e)}")

def handle_transaction_failed(data):
    """결제 실패 처리"""
    payment_id = data.get("paymentId")
    transaction_id = data.get("transactionId")
    failure_reason = data.get("failureReason", "Unknown failure")
    
    logger.info(f"결제 실패 - Payment ID: {payment_id}, Transaction ID: {transaction_id}")
    
    # 공통 웹훅 처리 함수 사용
    WebhookHandler.process_payment_webhook(payment_id, "FAILED", failure_reason)

def handle_transaction_cancelled(data):
    """결제 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    logger.info(f"결제 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")
    WebhookHandler.process_payment_webhook(payment_id, "CANCELLED")

def handle_transaction_partial_cancelled(data):
    """부분 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    logger.info(f"부분 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")

def handle_transaction_ready(data):
    """결제창 열림 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"결제창 열림 - Payment ID: {payment_id}")

def handle_virtual_account_issued(data):
    """가상계좌 발급 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"가상계좌 발급 - Payment ID: {payment_id}")

def handle_pay_pending(data):
    """결제 승인 대기 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"결제 승인 대기 - Payment ID: {payment_id}")
    WebhookHandler.process_payment_webhook(payment_id, "PENDING")

def handle_cancel_pending(data):
    """취소 대기 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"취소 대기 - Payment ID: {payment_id}")

def handle_dispute_created(data):
    """분쟁 발생 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"분쟁 발생 - Payment ID: {payment_id}")

def handle_dispute_resolved(data):
    """분쟁 해소 처리"""
    payment_id = data.get("paymentId")
    logger.info(f"분쟁 해소 - Payment ID: {payment_id}")

def handle_billing_key_issued(data):
    """빌링키 발급 처리"""
    billing_key = data.get("billingKey")
    store_id = data.get("storeId")
    
    logger.info(f"빌링키 발급 완료 - Billing Key: {billing_key}")

def handle_billing_key_failed(data):
    """빌링키 발급 실패 처리"""
    store_id = data.get("storeId")
    logger.info(f"빌링키 발급 실패 - Store ID: {store_id}")

def handle_billing_key_deleted(data):
    """빌링키 삭제 처리"""
    billing_key = data.get("billingKey")
    logger.info(f"빌링키 삭제 - Billing Key: {billing_key}")

def handle_billing_key_updated(data):
    """빌링키 업데이트 처리"""
    billing_key = data.get("billingKey")
    logger.info(f"빌링키 업데이트 - Billing Key: {billing_key}")

def handle_billing_key_ready(data):
    """빌링키 발급창 열림 처리"""
    store_id = data.get("storeId")
    logger.info(f"빌링키 발급창 열림 - Store ID: {store_id}")

# 결제 예약 취소 엔드포인트
@app.post("/api/payment-schedule/cancel")
def cancel_payment_schedule_endpoint(
    schedule_id: Annotated[str, Body(embed=True, alias="scheduleId")],
    user: Annotated[UserInfo, Depends(get_user_from_jwt)]
):
    """결제 예약 취소 API"""
    logger.info(f"결제 예약 취소 요청 - User ID: {user.id}, Schedule ID: {schedule_id}")
    
    result = cancel_payment_schedule(schedule_id)
    
    if result["success"]:
        return result
    else:
        # 에러 타입에 따라 적절한 HTTP 상태 코드 반환
        error_type = result["error_type"]
        
        if error_type == "INVALID_REQUEST":
            raise HTTPException(status_code=400, detail=result["message"])
        elif error_type == "UNAUTHORIZED":
            raise HTTPException(status_code=401, detail=result["message"])
        elif error_type == "FORBIDDEN":
            raise HTTPException(status_code=403, detail=result["message"])
        elif error_type in ["BILLING_KEY_NOT_FOUND", "PAYMENT_SCHEDULE_NOT_FOUND"]:
            raise HTTPException(status_code=404, detail=result["message"])
        elif error_type in ["BILLING_KEY_ALREADY_DELETED", "PAYMENT_SCHEDULE_ALREADY_PROCESSED", "PAYMENT_SCHEDULE_ALREADY_REVOKED"]:
            raise HTTPException(status_code=409, detail=result["message"])
        else:
            raise HTTPException(status_code=500, detail=result["message"])


# 결제 재시도 로직 (베스트 프랙티스)
def setup_payment_retry(billing_key: str, user_id: str, failed_payment_id: str, retry_count: int = 0):
    """결제 실패 시 재시도 설정"""
    # 베스트 프랙티스: 지수 백오프로 재시도 간격 증가
    retry_intervals = [1, 3, 7]  # 1일, 3일, 7일 후 재시도
    
    if retry_count < len(retry_intervals):
        days_offset = retry_intervals[retry_count]
        result = create_scheduled_payment(billing_key, user_id, days_offset, f"retry_{retry_count + 1}")
        
        if result["success"]:
            logger.info(f"결제 재시도 예약 완료 - Schedule ID: {result['schedule_id']}, 재시도 횟수: {retry_count + 1}")
        else:
            logger.error(f"결제 재시도 예약 실패: {result['message']}")
    else:
        logger.warning(f"최대 재시도 횟수 초과 - User ID: {user_id}, Payment ID: {failed_payment_id}")

async def get_billing_key_with_payment_id_async(payment_id):
    # 페이먼트 아이디로 빌링키 조회 (subscription 테이블에서 조회)
    pass

# 예약하기
@handle_portone_errors
def create_payment_schedule(billing_key, payment_id, time_to_pay, plan: dict, user_id: str = None):
    """결제 예약 생성 함수 (데코레이터로 예외 처리 통합)"""
    payment_input = portone.common.BillingKeyPaymentInput(
        billing_key=billing_key,
        order_name=plan['name'],
        amount=portone.common.PaymentAmountInput(
            total=plan['price']
        ),
        currency=SUBSCRIPTION_CURRENCY,
    )
    
    # customer 정보 추가 (중요!)
    if user_id:
        payment_input.customer = portone.common.CustomerInput(
            id=user_id
        )
    
    response = portone_client.payment_schedule.create_payment_schedule(
        payment_id=payment_id,
        payment=payment_input,
        time_to_pay=time_to_pay
    )
    
    # PortOne이 반환한 실제 schedule_id 추출 (안전하게)
    actual_schedule_id = None
    try:
        if hasattr(response, 'schedule') and response.schedule:
            # response.schedule이 객체인 경우
            if hasattr(response.schedule, 'id'):
                actual_schedule_id = response.schedule.id
            # response.schedule이 딕셔너리인 경우
            elif isinstance(response.schedule, dict):
                actual_schedule_id = response.schedule.get('id')
    except Exception as e:
        logger.warning(f"actual_schedule_id 추출 중 오류 (무시됨): {e}")
    
    # 성공 케이스 (200 OK)
    return {
        "success": True,
        "message": "결제 예약이 성공적으로 생성되었습니다.",
        "schedule": response.schedule,
        "payment_id": payment_id,
        "actual_schedule_id": actual_schedule_id  # 실제 PortOne schedule ID 추가
    }

@handle_portone_errors
def cancel_payment_schedule_by_id(schedule_id):
    """결제 예약 취소 함수 - 실제 schedule_id 사용 (데코레이터로 예외 처리 통합)"""
    portone_client.payment_schedule.revoke_payment_schedules(schedule_ids=[schedule_id])
    
    # API 호출이 예외를 발생시키지 않으면 성공으로 간주
    return {
        "success": True,
        "message": "결제 예약 취소 요청이 성공적으로 처리되었습니다.",
        "revoked_schedule_id": schedule_id
    }

# 기존 함수명 유지 (하위 호환성)
def cancel_payment_schedule(payment_id):
    """legacy: payment_id로 취소 시도 (실제로는 schedule_id여야 함)"""
    return cancel_payment_schedule_by_id(payment_id)

# ==================== NEW: 구독 취소/재개 & 빌링키 삭제 관련 공통 헬퍼 ====================

@handle_portone_errors
def delete_billing_key_pg(billing_key: str):
    """PortOne 빌링키 삭제 API를 호출하는 래퍼 함수.

    handle_portone_errors 데코레이터를 통해 PortOne SDK에서 발생할 수 있는
    모든 예외를 일관된 형식의 HTTP 응답으로 변환합니다.

    Args:
        billing_key (str): 삭제할 PortOne 빌링키.

    Returns:
        Dict: 성공 시, 삭제 관련 정보가 포함된 딕셔너리.
              실패 시, 데코레이터가 에러 응답을 반환.
    """
    response = portone_client.billing_key.delete_billing_key(billing_key=billing_key)
    return {
        "success": True,
        "deleted_at": getattr(response, "deleted_at", None)
    }

# ==================== NEW: 구독 취소 / 재개 / 빌링키 삭제 엔드포인트 ====================

@app.get("/api/subscription/status",
         response_model=SubscriptionStatusModel,
         summary="현재 구독 상태 조회",
         description="""현재 로그인한 사용자의 가장 최신 구독 정보를 조회합니다.
         
'canceled' 상태는 사용자가 구독을 취소했지만, `next_billing_date` (만료일)까지는 서비스를 계속 이용할 수 있음을 의미합니다.
프론트엔드에서는 이 정보를 바탕으로 "구독 관리", "구독 재개", "새 구독 시작" 등의 버튼을 적절히 노출해야 합니다.
         """,
         responses={
            404: {"description": "사용자의 구독 정보를 찾을 수 없음. (한 번도 구독한 적 없는 사용자)"}
         })
def get_subscription_status(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """
    현재 사용자의 구독 상태를 조회합니다.
    가장 최근의 구독 정보를 반환하며, 구독이 없는 경우 404 에러를 반환합니다.
    """
    subscription = db.get_user_subscription_status(user.id)
    if not subscription:
        raise HTTPException(status_code=404, detail="구독 정보를 찾을 수 없습니다.")
    
    # 필요한 정보만 선별하여 반환 (민감 정보 제외)
    
    # has_billing_key 로직 개선: 더 안전하고 명확한 처리
    billing_key_id = subscription.get("billing_key_id")
    billing_keys_info = subscription.get("billing_keys")
    
    # billing_key_id가 있고, 해당 빌링키가 삭제되지 않았으면 True
    has_billing_key = False
    if billing_key_id:
        if billing_keys_info is None:
            # LEFT JOIN 결과가 None인 경우 - 실제 DB에서 빌링키 상태 확인
            billing_key_record = db.get_billing_key_for_user(billing_key_id, user.id)
            has_billing_key = bool(billing_key_record and not billing_key_record.get("deleted_at"))
        elif isinstance(billing_keys_info, dict):
            # 빌링키 정보가 딕셔너리로 존재하는 경우
            has_billing_key = not billing_keys_info.get("deleted_at")
        else:
            # 예상치 못한 데이터 타입인 경우 안전하게 False
            has_billing_key = False
    
    return {
        "status": subscription.get("status"),
        "plan_name": subscription.get("plans", {}).get("name") if subscription.get("plans") else None,
        "price": subscription.get("plans", {}).get("price") if subscription.get("plans") else None,
        "billing_cycle": subscription.get("plans", {}).get("billing_cycle") if subscription.get("plans") else None,
        "started_at": subscription.get("started_at"),
        "next_billing_date": subscription.get("next_billing_date"),
        "canceled_at": subscription.get("canceled_at"),
        "has_billing_key": has_billing_key,
        "billing_key_id": subscription.get("billing_key_id"),
    }

@app.post("/api/subscription/cancel",
          response_model=GeneralSuccessResponse,
          summary="구독 취소 (다음 결제 중단)",
          description="""활성 상태인 구독의 다음 결제를 중단하고, 구독을 'canceled' 상태로 변경합니다.
          
정책에 따라, 사용자는 이미 결제한 기간의 만료일(`next_billing_date`)까지 서비스를 계속 이용할 수 있습니다.
이 API는 결제 수단(빌링키)을 삭제하지 않습니다.
          """,
          responses={
              400: {"description": "취소할 활성 구독이 없음"}
          })
def cancel_subscription(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """구독 취소 API (정책: 만료일까지 사용 가능)

    사용자의 활성 구독에 대해 다음 정기 결제 예약을 취소합니다.
    구독 상태는 'canceled'로 변경되지만, 서비스는 기존 `next_billing_date`까지
    유지됩니다. 빌링키는 사용자가 재개를 원할 경우를 대비해 삭제하지 않습니다.

    Raises:
        HTTPException(400): 활성 구독이 없는 경우.
        HTTPException(500): PortOne에서 결제 예약 취소에 실패한 경우.
    """
    user_id = user.id
    # 1. 사용자의 활성 구독 정보 조회
    subscription = db.get_user_subscription(user_id)
    if not subscription:
        raise HTTPException(status_code=400, detail="취소할 활성 구독이 없습니다.")

    # --- 히스토리 기록 추가 ---
    db.log_subscription_history(
        subscription_id=subscription["id"],
        user_id=user_id,
        plan_id=subscription.get("plan_id"),
        previous_status=subscription.get("status"),
        new_status="canceled",
        reason="USER_CANCELLED"
    )
    # --- 히스토리 기록 끝 ---

    schedule_id_to_cancel = subscription.get("pg_schedule_id")

    # 2. 데이터베이스의 구독 상태를 먼저 업데이트 (Source of Truth)
    #    - status: 'canceled', canceled_at 설정 (pg_schedule_id는 유지)
    db.update_subscription(
        subscription_id=subscription["id"],
        status="canceled",
        canceled_at=datetime.now(KST).isoformat(),
        # pg_schedule_id는 NULL로 설정하지 않음 - 히스토리 추적을 위해 유지
    )

    # 3. 스케줄 히스토리에 취소 상태 기록
    if schedule_id_to_cancel:
        # 구독에 연결된 모든 활성 스케줄을 취소 상태로 업데이트
        canceled_count = db.cancel_all_active_schedules_for_subscription(
            subscription["id"], 
            "USER_CANCELLED"
        )
        logger.info(f"구독 취소로 인해 {canceled_count}개의 스케줄이 취소되었습니다.")

    # 3.5. DB에서 해당 구독의 실제 스케줄 ID들도 조회하여 취소
    db_schedule_ids = db.get_active_schedule_ids_for_subscription(subscription["id"])
    if db_schedule_ids:
        logger.info(f"DB에서 조회한 {len(db_schedule_ids)}개의 스케줄도 취소합니다: {db_schedule_ids}")
        for schedule_id in db_schedule_ids:
            cancel_result = cancel_payment_schedule_by_id(schedule_id)
            if cancel_result["success"]:
                logger.info(f"DB 조회 스케줄 {schedule_id} 취소 성공")
            else:
                logger.warning(f"DB 조회 스케줄 {schedule_id} 취소 실패: {cancel_result.get('message')}")

    # 4. PortOne에서 해당 빌링키의 모든 미래 스케줄 조회 및 취소 (portone_util.py 로직 적용)
    if subscription.get("billing_key_id"):
        billing_key_info = db.get_billing_key_for_user(subscription["billing_key_id"], user_id)
        if billing_key_info and billing_key_info.get("billing_key"):
            billing_key = billing_key_info["billing_key"]
            
            # 오늘부터 한 달 후까지의 미래 스케줄 조회 (portone_util.py와 동일한 로직)
            today = datetime.now(KST)
            one_month_later = today + timedelta(days=40)
            
            try:
                # PortOne API로 빌링키의 미래 스케줄 조회
                url = "https://api.portone.io/payment-schedules"
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"PortOne {os.environ['PORTONE_V2_API_KEY_SECRET']}"
                }
                payload = {
                    "page": {"size": 100},
                    "filter": {
                        "billingKey": billing_key,
                        "isForTest": PORTONE_IS_FOR_TEST,
                        "from": today.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "until": one_month_later.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    }
                }
                
                response = requests.get(url, headers=headers, json=payload)
                response.raise_for_status()
                schedule_data = response.json()
                
                # 찾은 모든 스케줄 취소
                if schedule_data.get('items'):
                    schedule_ids = [schedule['id'] for schedule in schedule_data['items']]
                    logger.info(f"PortOne에서 {len(schedule_ids)}개의 미래 스케줄을 찾아 취소합니다: {schedule_ids}")
                    
                    for schedule_id in schedule_ids:
                        cancel_result = cancel_payment_schedule_by_id(schedule_id)  # 실제 schedule_id 사용
                        if cancel_result["success"]:
                            logger.info(f"스케줄 {schedule_id} 취소 성공")
                        else:
                            logger.warning(f"스케줄 {schedule_id} 취소 실패: {cancel_result.get('message')}")
                else:
                    logger.info("PortOne에서 취소할 미래 스케줄을 찾지 못했습니다.")
                    
            except Exception as e:
                logger.error(f"PortOne 스케줄 조회/취소 중 오류: {str(e)}")

    # 5. 기존 로직도 유지 (혹시 DB에만 저장된 스케줄이 있을 경우)
    if schedule_id_to_cancel:
        # 주의: 이것은 실제로는 payment_id일 가능성이 높음
        logger.info(f"DB에 저장된 ID로 취소 시도: {schedule_id_to_cancel} (payment_id일 수 있음)")
        result = cancel_payment_schedule(schedule_id_to_cancel)
        if not result["success"]:
            # PortOne 취소가 실패하더라도 DB는 이미 업데이트되었으므로,
            # 전체를 실패시키지 않고 경고만 로깅한다.
            logger.warning(f"경고: DB 구독 취소는 성공했으나, PortOne 스케줄(ID: {schedule_id_to_cancel}) 취소에 실패했습니다. "
                  f"오류: {result.get('message')}. (수동 확인 필요)")
        else:
            logger.info(f"DB 저장 ID로 스케줄 취소 성공: {schedule_id_to_cancel}")
    
    return {
        "success": True,
        "message": "구독이 성공적으로 취소되었습니다."
    }


@app.post("/api/subscription/resume",
          response_model=ResumeSuccessResponse,
          summary="취소한 구독 재개",
          description="""'canceled' 상태의 구독을 다시 'active'로 변경하고, 다음 결제일에 맞춰 새로운 결제 예약을 생성합니다.
          
이 API는 사용자가 이전에 등록했던 결제 수단을 그대로 사용하여 구독을 재개할 때 사용합니다.
만약 다른 카드로 구독을 재개하려면 이 API 대신 `/api/billings`를 호출해야 합니다.
          """,
          responses={
              400: {"description": "재개할 수 있는 'canceled' 상태의 구독이 없거나, 연결된 결제수단이 없는 경우"},
              500: {"description": "PortOne 결제 예약 실패 등 서버 내부 오류"}
          })
def resume_subscription(user: Annotated[UserInfo, Depends(get_user_from_jwt)]):
    """취소된 구독 재개 API

    'canceled' 상태의 구독을 다시 'active'로 변경하고, 다음 결제일에 맞춰
    새로운 결제 예약을 생성합니다.

    Raises:
        HTTPException(400): 재개할 수 있는 'canceled' 상태의 구독이 없거나, 연결된 결제수단이 없는 경우.
        HTTPException(500): 다음 결제일 정보가 없거나, PortOne 예약 생성에 실패한 경우.
    """
    user_id = user.id
    # 1. 취소된 구독 정보 확인 (가장 최신 기록 사용)
    subscription = db.get_user_subscription_status(user_id)
    if not subscription or subscription['status'] != 'canceled':
        raise HTTPException(status_code=400, detail="재개할 수 있는 취소된 구독이 없습니다.")

    billing_key_id = subscription.get("billing_key_id")
    billing_key_info = db.get_billing_key_for_user(billing_key_id, user_id) if billing_key_id else None

    if not billing_key_info or not billing_key_info.get("billing_key"):
        raise HTTPException(status_code=400, detail="구독을 재개하려면 유효한 결제 수단이 필요합니다.")

    # 2. 다음 결제일 및 요금제 정보 확인
    plan = subscription.get("plans")
    if not plan:
        raise HTTPException(status_code=500, detail="구독에 연결된 요금제 정보를 찾을 수 없습니다.")

    trial_ends_at_str = subscription.get("trial_ends_at")
    next_billing_date = None

    if trial_ends_at_str:
        trial_ends_at_dt = datetime.fromisoformat(trial_ends_at_str).astimezone(KST)
        # UTC 시간과 비교하기 위해 현재 시간도 UTC로 통일
        if trial_ends_at_dt > datetime.now(KST):
            # 트라이얼 기간 내에 재개하는 경우, 다음 결제일은 트라이얼 종료일
            next_billing_date = trial_ends_at_dt

    # 트라이얼 재개가 아니거나 트라이얼이 만료된 경우, 다음 달로 결제일 설정
    if next_billing_date is None:
        next_billing_date = calculate_next_monthly_payment_date()


    # 3. PortOne 결제 예약 (저수준 API 직접 호출)
    payment_id = generate_payment_id("recurring")
    # Portone API는 'Z'로 끝나는 UTC 시간을 요구
    time_to_pay = next_billing_date.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    
    schedule_result = create_payment_schedule(
        billing_key=billing_key_info["billing_key"],
        payment_id=payment_id,
        time_to_pay=time_to_pay,
        plan=plan,
        user_id=user_id
    )

    if not schedule_result.get("success"):
        raise HTTPException(status_code=500, detail=f"결제 예약에 실패했습니다: {schedule_result.get('message')}")

    # 4. DB 구독 상태 업데이트
    db_update_success = db.update_subscription(
        subscription_id=subscription['id'],
        status='active',
        canceled_at=None,
        next_billing_date=next_billing_date.date().isoformat(),
        pg_schedule_id=payment_id
    )

    if not db_update_success:
        # DB 업데이트 실패 시 생성했던 PortOne 예약을 롤백
        if payment_id:
            cancel_payment_schedule(payment_id)
        raise HTTPException(status_code=500, detail="구독 재개 중 데이터베이스 오류가 발생했습니다.")

    # 스케줄 히스토리에 기록
    db.create_payment_schedule_record(
        subscription_id=subscription['id'],
        user_id=user_id,
        pg_schedule_id=payment_id,
        scheduled_time=next_billing_date,
        plan_id=plan.get("id"),
        reason="SUBSCRIPTION_RESUMED",
        actual_schedule_id=schedule_result.get("actual_schedule_id")  # PortOne이 반환한 실제 schedule_id 추가
    )

    # --- 히스토리 기록 추가 ---
    db.log_subscription_history(
        subscription_id=subscription['id'],
        user_id=user_id,
        plan_id=plan.get("id"),
        previous_status=subscription.get("status"), # 'canceled'
        new_status="active",
        reason="USER_RESUMED"
    )
    # --- 히스토리 기록 끝 ---

    return {"success": True, "message": "구독이 성공적으로 재개되었습니다.", "next_billing_date": next_billing_date.date().isoformat()}

@app.delete("/api/billing-keys/{billing_key_id}",
            response_model=DeleteBillingKeyResponse,
            summary="결제 수단(빌링키) 삭제",
            description="""사용자의 결제 수단을 PortOne과 데이터베이스에서 모두 삭제합니다.
안전성을 위해, 'active' 상태의 구독이 없을 때만 삭제가 가능합니다. 
만약 활성 구독이 있다면, 먼저 `/api/subscription/cancel`을 호출하여 구독을 취소해야 합니다.
            """,
            responses={
                400: {"description": "구독이 활성 상태일 때 삭제를 시도한 경우"},
                404: {"description": "해당 `billing_key_id`를 찾을 수 없거나, 현재 사용자의 소유가 아닌 경우"},
                500: {"description": "PortOne API 호출 실패 등 서버 내부 오류"}
            })
def delete_billing_key_endpoint(
    billing_key_id: str,
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
):
    """빌링키 삭제 API

    사용자의 결제 수단(빌링키)을 PortOne과 데이터베이스에서 모두 삭제합니다.
    안전성을 위해, 'active' 상태의 구독이 없을 때만 삭제가 가능합니다.

    Args:
        billing_key_id (str): 삭제할 빌링키의 데이터베이스 ID.
        user (Annotated[UserInfo, Depends(get_user_from_jwt)]): JWT 토큰에서 추출된 사용자 정보.

    Raises:
        HTTPException(400): 활성 구독이 존재하는 경우.
        HTTPException(404): 빌링키 ID가 존재하지 않거나, 현재 사용자의 소유가 아닌 경우.
        HTTPException(500): PortOne API 호출에 실패한 경우.
    """
    user_id = user.id
    # 1. 사용자의 최신 구독 상태 확인
    subscription_info = db.get_user_subscription_status(user_id)

    # 1a. 활성 구독이 있다면 빌링키 삭제를 막음.
    if subscription_info and subscription_info.get("status") == "active":
        raise HTTPException(
            status_code=400, 
            detail="구독이 활성 상태인 경우 빌링키를 삭제할 수 없습니다. 먼저 구독을 취소하세요."
        )

    # 1b. 스케줄 히스토리에서 활성 스케줄들을 조회해서 정리
    active_schedule_ids = db.get_schedule_ids_for_cleanup(user_id)
    
    # 활성 스케줄들을 먼저 히스토리에서 취소 상태로 업데이트
    if active_schedule_ids:
        logger.info(f"빌링키 삭제 전, {len(active_schedule_ids)}개 활성 스케줄을 정리합니다.")
        for schedule_id in active_schedule_ids:
            # 히스토리에서 취소 상태로 업데이트
            db.update_payment_schedule_status(
                schedule_id, 
                "canceled", 
                "BILLING_KEY_DELETED"
            )
            
            # PortOne에서도 취소 시도
            cancel_result = cancel_payment_schedule(schedule_id)
            if not cancel_result["success"]:
                # 이미 취소되었거나, 찾을 수 없는 등의 '안전한' 오류는 무시하고 진행
                acceptable_errors = [
                    "PAYMENT_SCHEDULE_NOT_FOUND",
                    "PAYMENT_SCHEDULE_ALREADY_PROCESSED",
                    "PAYMENT_SCHEDULE_ALREADY_REVOKED"
                ]
                if cancel_result.get("error_type") not in acceptable_errors:
                    # 그 외 실제 오류는 실패 처리
                    raise HTTPException(
                        status_code=500, 
                        detail=f"스케줄(ID: {schedule_id}) 취소 실패: {cancel_result['message']}"
                    )
                else:
                    logger.info(f"스케줄 {schedule_id}은 이미 비활성 상태({cancel_result.get('error_type')})입니다.")

    # 2. (보안) 삭제하려는 빌링키가 현재 토큰의 사용자 소유인지 확인
    billing_key_record = db.get_billing_key_for_user(billing_key_id, user_id)
    if not billing_key_record:
        raise HTTPException(status_code=404, detail="빌링키를 찾을 수 없거나 사용자의 빌링키가 아닙니다.")
    
    billing_key_value = billing_key_record.get("billing_key")

    # 3. PortOne에서 빌링키 삭제 API 호출
    result = delete_billing_key_pg(billing_key_value)
    if not result["success"]:
        # PortOne에서 이미 삭제되었거나 찾을 수 없는 경우는 '성공'으로 간주하고 DB 동기화 진행
        acceptable_errors = ["BILLING_KEY_NOT_FOUND", "BILLING_KEY_ALREADY_DELETED"]
        if result.get("error_type") in acceptable_errors:
            logger.warning(f"PortOne 빌링키는 이미 존재하지 않음 (오류: {result.get('error_type')}). DB 상태를 동기화합니다.")
        else:
            # 그 외의 실제 오류는 실패로 처리
            raise HTTPException(status_code=500, detail=f"PortOne 빌링키 삭제 실패: {result.get('message', '알 수 없는 오류')}")

    # 4. 데이터베이스에서 빌링키를 논리적으로 삭제 (deleted_at 플래그 설정)
    db.mark_billing_key_deleted(billing_key_id)

    return {
        "success": True,
        "billing_key_id": billing_key_id,
        "deleted_at": result.get("deleted_at"),
        "message": "빌링키가 성공적으로 삭제되었습니다.",
    }