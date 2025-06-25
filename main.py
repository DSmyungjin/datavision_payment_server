import json
import os
import uuid
from dataclasses import dataclass
from typing import Annotated, Optional, Dict, Any
from functools import wraps
from datetime import datetime, timedelta, timezone
from calendar import monthrange

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import dotenv 
import jwt 

# 데이터베이스 모듈 import
import database as db

dotenv.load_dotenv()
# 설정값 상수
SUBSCRIPTION_CURRENCY = "KRW"
DEFAULT_PAYMENT_HOUR = 10  # 정기 결제 시간 (오전 10시)
@dataclass
class Item:
  id: str
  name: str
  price: int
  currency: portone.common.Currency

@dataclass
class Payment:
  status: str

@dataclass
class BillingKeyPaymentRequest:
    billing_key: str

app = FastAPI()

# CORS 설정 추가
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3001"],  # Next.js 개발 서버
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

portone_client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

# ==================== 공통 유틸리티 함수들 ====================

def format_payment_datetime(days_offset: int, hour: int = DEFAULT_PAYMENT_HOUR) -> str:
    """결제 날짜/시간 포맷팅 공통 함수"""
    target_date = datetime.now() + timedelta(days=days_offset)
    formatted_date = target_date.replace(
        hour=hour, 
        minute=0, 
        second=0, 
        microsecond=0
    )
    return formatted_date.isoformat() + "Z"

def generate_payment_id(prefix: str) -> str:
    """결제 ID 생성 공통 함수"""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"

def get_payment_info_safely(payment_id: str) -> Optional[Dict[str, Any]]:
    """안전한 결제 정보 조회 공통 함수"""
    try:
        payment_info = portone_client.get_payment(payment_id=payment_id)
        # DB에서 결제 정보를 조회하여 금액을 보완할 수 있습니다.
        db_payment_info = db.get_payment_by_id(payment_id)
        amount = payment_info.amount.total if hasattr(payment_info, 'amount') and payment_info.amount else (db_payment_info.get('amount') if db_payment_info else None)

        return {
            'payment_info': payment_info,
            'user_id': payment_info.customer.id if hasattr(payment_info, 'customer') and payment_info.customer else None,
            'billing_key': payment_info.billing_key if hasattr(payment_info, 'billing_key') else None,
            'amount': amount
        }
    except Exception as e:
        print(f"결제 정보 조회 중 오류: {str(e)}")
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
    
    print(f"{payment_type} 결제 예약 - User ID: {user_id}, 예약 시간: {payment_time}, Plan: {plan['name']}")
    
    result = create_payment_schedule(billing_key, payment_id, payment_time, plan)
    
    if result["success"]:
        # DB 저장 로직
        if payment_type == "trial_first":
            next_billing_date = (datetime.now() + timedelta(days=days_offset)).date().isoformat()
            trial_subscription = db.start_trial(
                user_id,
                next_billing_date,
                payment_id,
                billing_key_id,
                plan['id'],
            )
            
            return {
                "success": True,
                "schedule_id": payment_id,
                "schedule_time": payment_time,
                "subscription_id": trial_subscription['id'] if trial_subscription else None,
                "message": f"{days_offset}일 무료 체험 후 자동 결제가 시작됩니다."
            }
        else:  # recurring
            subscription = db.get_user_subscription(user_id)
            if not subscription:
                return {"success": False, "message": "정기결제를 예약할 활성 구독을 찾을 수 없습니다."}
            db.save_payment_schedule(subscription['id'], payment_id, payment_time)
            
            return {
                "success": True,
                "schedule_id": payment_id,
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
    now = datetime.now(timezone.utc)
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
        tzinfo=timezone.utc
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

def get_user_from_jwt(authorization: str = Header(None)):
    """JWT 토큰에서 사용자 정보 추출"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="JWT 토큰이 필요합니다")
    
    token = authorization.split(" ")[1]
    try:
        # Supabase JWT 검증 (일단 간단한 버전)
        payload = jwt.decode(
            token, 
            os.environ.get("SUPABASE_JWT_SECRET", "your-secret-key"), 
            algorithms=["HS256"],
            audience="authenticated",
            options={"verify_aud": False}  # 개발용으로 일단 비활성화
        )
        return payload.get("sub")  # user_id 반환
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="토큰이 만료되었습니다")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"유효하지 않은 토큰입니다: {str(e)}")

# JWT 테스트용 엔드포인트
@app.get("/api/auth/me")
def get_current_user(user_id: str = Depends(get_user_from_jwt)):
    """현재 로그인한 사용자 정보 (테스트용)"""
    return {"user_id": user_id, "message": "JWT 토큰 검증 성공"}

@app.get("/api/plans")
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

# 결제 완료 처리용 엔드포인트
@app.post("/api/payment/complete")  # 경로 변경
def complete_payment(
    payment_id: Annotated[str, Body(embed=True, alias="paymentId")],
    order_name: Annotated[str, Body(embed=True, alias="orderName")],
    total_amount: Annotated[int, Body(embed=True, alias="totalAmount")],
    user_id: Annotated[str, Depends(get_user_from_jwt)]
):
    print(f"결제 요청 - User ID: {user_id}, Payment ID: {payment_id}")  # 디버깅용
    
    payment = sync_payment(payment_id, order_name, total_amount)
    if payment is None:
        return {"error": "결제 동기화에 실패했습니다."}, 400
    return {"success": True, "payment": payment}

payment_store = {}

def sync_payment(payment_id, expected_order_name=None, expected_amount=None):
    if payment_id not in payment_store:
        payment_store[payment_id] = Payment("PENDING")
    payment = payment_store[payment_id]
    try:
        actual_payment = portone_client.get_payment(payment_id=payment_id)
    except portone.payment.GetPaymentError:
        return None
    if isinstance(actual_payment, portone.payment.PaidPayment):
        # 프론트엔드에서 받은 데이터로 검증
        if expected_order_name and expected_amount:
            if (actual_payment.order_name != expected_order_name or 
                actual_payment.amount.total != expected_amount):
                print(f"결제 검증 실패: 주문명={actual_payment.order_name}, 금액={actual_payment.amount.total}")
                return None
        
        if payment.status == "PAID":
            return payment
        payment.status = "PAID"
        print("결제 성공", actual_payment)
    else:
        return None
    return payment

async def get_raw_body(request: Request):
    return await request.body()


# 빌링키 결제 처리 엔드포인트 (자동 정책 적용)
@app.post("/api/billings")
def process_billing_key_payment(
    user_id: Annotated[str, Depends(get_user_from_jwt)],
    billing_key: Annotated[str, Body(embed=True, alias="billingKey")],
    plan_id: Annotated[int, Body(embed=True, alias="planId")],
):
    """빌링키를 이용한 자동 결제 API - 새로운 Entitlement 기반 로직"""
    
    print(f"빌링키 결제 요청 - User ID: {user_id}, Plan ID: {plan_id}")
    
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
            return handle_existing_user_payment(user_id, billing_key, payment_id, plan)
            
    except Exception as e:
        print(f"빌링키 결제 처리 중 예상치 못한 오류: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}"
        )

def resume_subscription_with_new_key(user_id: str, billing_key: str, plan: dict, entitlement: dict):
    """(NEW) 권한은 남았지만 구독이 취소된 사용자가 새 빌링키로 재개하는 경우"""
    print(f"구독 재개 처리 (새 빌링키) - User ID: {user_id}")
    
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
    expires_at = datetime.fromisoformat(entitlement['expires_at'].replace('Z', '+00:00'))
    time_to_pay = expires_at.isoformat()
    payment_id = generate_payment_id("recurring")
    
    schedule_result = create_payment_schedule(billing_key, payment_id, time_to_pay, plan)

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
    print(f"신규 사용자 트라이얼 처리 - User ID: {user_id}")
    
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

def handle_existing_user_payment(user_id: str, billing_key: str, payment_id: str, plan: dict):
    """기존 사용자 처리: 즉시 결제 + 1개월 후 정기결제"""
    print(f"기존 사용자 즉시 결제 처리 - User ID: {user_id}")
    
    try:
        # 1. 즉시 결제 실행
        payment_response = portone_client.pay_with_billing_key(
            payment_id=payment_id,
            billing_key=billing_key,
            order_name=plan['name'],
            customer=portone.common.CustomerInput(
                id=user_id,
                name=portone.common.CustomerNameInput(
                    full="고객명"
                ),
                email="customer@example.com"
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
        
        payment_store[payment_id] = Payment("PAID")
        print(f"기존 사용자 즉시 결제 성공: {payment_response}")
        
        # 1.1. 결제 기록 DB에 저장 - 공통 함수 사용
        save_payment_record_with_status(payment_id, user_id, plan['price'], "PAID")
        
        # 1.2. 구독 생성 (빌링키 정보 포함) - next_billing_date 계산해서 전달
        next_billing_date = (datetime.now() + timedelta(days=30)).date().isoformat()
        subscription_info = db.create_full_subscription(user_id, billing_key, next_billing_date, plan['id'])
        
        # 2. 1개월 후 정기 결제 예약 - 공통 함수 사용
        next_payment_schedule = create_scheduled_payment(billing_key, user_id, 30, "recurring", plan)
        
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
        print(f"즉시 결제 실패 - 잘못된 요청: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=400, detail=f"잘못된 결제 요청입니다: {str(e)}")
    except portone.errors.UnauthorizedError as e:
        print(f"즉시 결제 실패 - 인증 오류: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=401, detail="결제 인증에 실패했습니다.")
    except portone.errors.BillingKeyNotFoundError as e:
        print(f"즉시 결제 실패 - 빌링키 없음: {str(e)}")
        save_payment_record_with_status(payment_id, user_id, plan['price'], "FAILED")
        raise HTTPException(status_code=404, detail="빌링키를 찾을 수 없습니다.")
    except portone.errors.BillingKeyAlreadyDeletedError as e:
        print(f"즉시 결제 실패 - 빌링키 삭제됨: {str(e)}")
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
        print(f"활성 구독 빌링키 업데이트 실패: {str(e)}")
        raise HTTPException(status_code=500, detail="빌링키 변경 중 오류가 발생했습니다.")

# ==================== 웹훅 관련 함수들 ====================

class WebhookHandler:
    """웹훅 처리 공통 클래스"""
    
    @staticmethod
    def update_payment_store(payment_id: str, status: str):
        """결제 저장소 상태 업데이트 공통 함수"""
        if payment_id in payment_store:
            payment_store[payment_id].status = status
        else:
            payment_store[payment_id] = Payment(status)
    
    @staticmethod
    def process_payment_webhook(payment_id: str, status: str, failure_reason: str = None):
        """결제 웹훅 처리 공통 함수"""
        WebhookHandler.update_payment_store(payment_id, status)
        db.update_payment_status(payment_id, status, failure_reason)
        
        # 결제 정보 조회 및 사용자별 처리
        payment_data = get_payment_info_safely(payment_id)
        if payment_data and payment_data['user_id']:
            user_id = payment_data['user_id']
            amount = payment_data['amount']
            
            if status == "PAID":
                db.handle_successful_payment_webhook(payment_id, user_id, amount)
            elif status == "FAILED":
                db.handle_failed_payment_webhook(payment_id, user_id, failure_reason)

# 웹훅용 엔드포인트 (고도화된 버전)
@app.post("/api/payment/webhook")
def receive_webhook(request: Request, body=Depends(get_raw_body)):
    try:
        webhook = portone.webhook.verify(
            os.environ["PORTONE_V2_API_KEY_SECRET"],
            body.decode("utf-8"),
            request.headers,
        )
        
        # 웹훅 데이터 파싱
        webhook_data = json.loads(body.decode("utf-8"))
        event_type = webhook_data.get("type")
        timestamp = webhook_data.get("timestamp")
        data = webhook_data.get("data", {})
        
        print(f"웹훅 수신 - Type: {event_type}, Timestamp: {timestamp}")
        
        # 이벤트 타입별 처리
        if event_type == "Transaction.Paid":
            handle_transaction_paid(data)
        elif event_type == "Transaction.Failed":
            handle_transaction_failed(data)
        elif event_type == "Transaction.Cancelled":
            handle_transaction_cancelled(data)
        elif event_type == "Transaction.PartialCancelled":
            handle_transaction_partial_cancelled(data)
        elif event_type == "Transaction.Ready":
            handle_transaction_ready(data)
        elif event_type == "Transaction.VirtualAccountIssued":
            handle_virtual_account_issued(data)
        elif event_type == "Transaction.PayPending":
            handle_pay_pending(data)
        elif event_type == "Transaction.CancelPending":
            handle_cancel_pending(data)
        elif event_type == "Transaction.DisputeCreated":
            handle_dispute_created(data)
        elif event_type == "Transaction.DisputeResolved":
            handle_dispute_resolved(data)
        elif event_type == "BillingKey.Issued":
            handle_billing_key_issued(data)
        elif event_type == "BillingKey.Failed":
            handle_billing_key_failed(data)
        elif event_type == "BillingKey.Deleted":
            handle_billing_key_deleted(data)
        elif event_type == "BillingKey.Updated":
            handle_billing_key_updated(data)
        elif event_type == "BillingKey.Ready":
            handle_billing_key_ready(data)
        else:
            # 알지 못하는 타입은 무시 (포트원 가이드라인에 따라)
            print(f"알 수 없는 웹훅 타입 무시: {event_type}")
        
        return "OK", 200
        
    except portone.webhook.WebhookVerificationError:
        print("웹훅 검증 실패")
        return "Bad Request", 400
    except Exception as e:
        print(f"웹훅 처리 중 오류: {str(e)}")
        return "Internal Server Error", 500

# 각 이벤트 타입별 핸들러 함수들 (간소화됨)
def handle_transaction_paid(data):
    """결제 승인 처리 (예약 결제 성공 시 다음 예약 자동 설정 포함)"""
    payment_id = data.get("paymentId")
    transaction_id = data.get("transactionId")
    
    print(f"결제 승인 - Payment ID: {payment_id}, Transaction ID: {transaction_id}")
    
    # 공통 웹훅 처리 함수 사용
    WebhookHandler.process_payment_webhook(payment_id, "PAID")
    
    # 예약 결제인 경우 다음 결제 자동 예약
    if payment_id.startswith("trial_first_") or payment_id.startswith("recurring_"):
        setup_recurring_payment(payment_id, data)

def setup_recurring_payment(payment_id: str, webhook_data: dict):
    """정기 결제 다음 회차 자동 예약"""
    try:
        payment_data = get_payment_info_safely(payment_id)
        
        if payment_data and payment_data['billing_key'] and payment_data['user_id']:
            billing_key = payment_data['billing_key']
            customer_id = payment_data['user_id']
            
            # 중요: 다음 결제를 예약하기 전, 사용자가 그 사이에 구독을 취소하지 않았는지 확인합니다.
            subscription = db.get_user_subscription(customer_id, include_details=True)
            if not subscription or subscription.get("status") != "active":
                print(f"정기 결제 자동 예약 건너뜀: 사용자(ID: {customer_id})의 구독이 활성 상태가 아님 (상태: {subscription.get('status') if subscription else '없음'}).")
                return

            plan = subscription.get('plans')
            if not plan:
                print(f"정기 결제 자동 예약 실패: 구독에 연결된 요금제 정보를 찾을 수 없습니다. Subscription ID: {subscription['id']}")
                return

            # 다음 정기 결제 주기 결정 (베스트 프랙티스: 일정한 주기 유지)
            next_payment_date = calculate_next_monthly_payment_date()
            days_until_next = (next_payment_date - datetime.now()).days
            
            # 공통 함수 사용하여 다음 정기 결제 예약
            result = create_scheduled_payment(billing_key, customer_id, days_until_next, "recurring", plan)
            
            if result["success"]:
                print(f"정기 결제 다음 회차 예약 완료 - Schedule ID: {result['schedule_id']}")
            else:
                print(f"정기 결제 다음 회차 예약 실패: {result['message']}")
        else:
            print(f"정기 결제 자동 예약 실패 - 필요한 정보 누락")
    
    except Exception as e:
        print(f"정기 결제 자동 예약 중 오류: {str(e)}")

def handle_transaction_failed(data):
    """결제 실패 처리"""
    payment_id = data.get("paymentId")
    transaction_id = data.get("transactionId")
    failure_reason = data.get("failureReason", "Unknown failure")
    
    print(f"결제 실패 - Payment ID: {payment_id}, Transaction ID: {transaction_id}")
    
    # 공통 웹훅 처리 함수 사용
    WebhookHandler.process_payment_webhook(payment_id, "FAILED", failure_reason)

def handle_transaction_cancelled(data):
    """결제 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    print(f"결제 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")
    
    WebhookHandler.update_payment_store(payment_id, "CANCELLED")

def handle_transaction_partial_cancelled(data):
    """부분 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    print(f"부분 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")

def handle_transaction_ready(data):
    """결제창 열림 처리"""
    payment_id = data.get("paymentId")
    print(f"결제창 열림 - Payment ID: {payment_id}")

def handle_virtual_account_issued(data):
    """가상계좌 발급 처리"""
    payment_id = data.get("paymentId")
    print(f"가상계좌 발급 - Payment ID: {payment_id}")

def handle_pay_pending(data):
    """결제 승인 대기 처리"""
    payment_id = data.get("paymentId")
    print(f"결제 승인 대기 - Payment ID: {payment_id}")
    
    WebhookHandler.update_payment_store(payment_id, "PENDING")

def handle_cancel_pending(data):
    """취소 대기 처리"""
    payment_id = data.get("paymentId")
    print(f"취소 대기 - Payment ID: {payment_id}")

def handle_dispute_created(data):
    """분쟁 발생 처리"""
    payment_id = data.get("paymentId")
    print(f"분쟁 발생 - Payment ID: {payment_id}")

def handle_dispute_resolved(data):
    """분쟁 해소 처리"""
    payment_id = data.get("paymentId")
    print(f"분쟁 해소 - Payment ID: {payment_id}")

def handle_billing_key_issued(data):
    """빌링키 발급 처리"""
    billing_key = data.get("billingKey")
    store_id = data.get("storeId")
    
    print(f"빌링키 발급 완료 - Billing Key: {billing_key}")

def handle_billing_key_failed(data):
    """빌링키 발급 실패 처리"""
    store_id = data.get("storeId")
    print(f"빌링키 발급 실패 - Store ID: {store_id}")

def handle_billing_key_deleted(data):
    """빌링키 삭제 처리"""
    billing_key = data.get("billingKey")
    print(f"빌링키 삭제 - Billing Key: {billing_key}")

def handle_billing_key_updated(data):
    """빌링키 업데이트 처리"""
    billing_key = data.get("billingKey")
    print(f"빌링키 업데이트 - Billing Key: {billing_key}")

def handle_billing_key_ready(data):
    """빌링키 발급창 열림 처리"""
    store_id = data.get("storeId")
    print(f"빌링키 발급창 열림 - Store ID: {store_id}")

# 결제 예약 취소 엔드포인트
@app.post("/api/payment-schedule/cancel")
def cancel_payment_schedule_endpoint(
    schedule_id: Annotated[str, Body(embed=True, alias="scheduleId")],
    user_id: Annotated[str, Depends(get_user_from_jwt)]
):
    """결제 예약 취소 API"""
    print(f"결제 예약 취소 요청 - User ID: {user_id}, Schedule ID: {schedule_id}")
    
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

# TODO: 알림 관련 헬퍼 함수들 (구현 필요)
def send_next_payment_notification(user_id: str, next_payment_time: str):
    """다음 결제 예약 알림 발송"""
    pass

def notify_admin_recurring_payment_failure(user_id: str, payment_id: str, error_message: str):
    """정기 결제 실패 시 관리자 알림"""
    pass

def send_payment_failure_notification(user_id: str, payment_id: str, error_message: str):
    """결제 실패 알림 발송"""
    pass

# TODO: 결제 재시도 로직 (베스트 프랙티스)
def setup_payment_retry(billing_key: str, user_id: str, failed_payment_id: str, retry_count: int = 0):
    """결제 실패 시 재시도 설정"""
    # 베스트 프랙티스: 지수 백오프로 재시도 간격 증가
    retry_intervals = [1, 3, 7]  # 1일, 3일, 7일 후 재시도
    
    if retry_count < len(retry_intervals):
        days_offset = retry_intervals[retry_count]
        result = create_scheduled_payment(billing_key, user_id, days_offset, f"retry_{retry_count + 1}")
        
        if result["success"]:
            print(f"결제 재시도 예약 완료 - Schedule ID: {result['schedule_id']}, 재시도 횟수: {retry_count + 1}")
        else:
            print(f"결제 재시도 예약 실패: {result['message']}")
    else:
        print(f"최대 재시도 횟수 초과 - User ID: {user_id}, Payment ID: {failed_payment_id}")

async def get_billing_key_with_payment_id_async(payment_id):
    # 페이먼트 아이디로 빌링키 조회 (subscription 테이블에서 조회)
    pass

# 예약하기
@handle_portone_errors
def create_payment_schedule(billing_key, payment_id, time_to_pay, plan: dict):
    """결제 예약 생성 함수 (데코레이터로 예외 처리 통합)"""
    response = portone_client.payment_schedule.create_payment_schedule(
        payment_id=payment_id,
        payment=portone.common.BillingKeyPaymentInput(
            billing_key=billing_key,
            order_name=plan['name'],
            amount=portone.common.PaymentAmountInput(
                total=plan['price']
            ),
            currency=SUBSCRIPTION_CURRENCY,
        ),
        time_to_pay=time_to_pay
    )
    
    # 성공 케이스 (200 OK)
    return {
        "success": True,
        "message": "결제 예약이 성공적으로 생성되었습니다.",
        "schedule": response.schedule,
        "payment_id": payment_id
    }

@handle_portone_errors
def cancel_payment_schedule(payment_id):
    """결제 예약 취소 함수 (데코레이터로 예외 처리 통합)"""
    portone_client.payment_schedule.revoke_payment_schedules(schedule_ids=[payment_id])
    
    # API 호출이 예외를 발생시키지 않으면 성공으로 간주
    return {
        "success": True,
        "message": "결제 예약 취소 요청이 성공적으로 처리되었습니다.",
        "revoked_schedule_id": payment_id
    }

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

@app.get("/api/subscription/status")
def get_subscription_status(user_id: Annotated[str, Depends(get_user_from_jwt)]):
    """
    현재 사용자의 구독 상태를 조회합니다.
    가장 최근의 구독 정보를 반환하며, 구독이 없는 경우 404 에러를 반환합니다.
    """
    subscription = db.get_user_subscription_status(user_id)
    if not subscription:
        raise HTTPException(status_code=404, detail="구독 정보를 찾을 수 없습니다.")
    
    # 필요한 정보만 선별하여 반환 (민감 정보 제외)
    return {
        "status": subscription.get("status"),
        "plan_name": subscription.get("plans", {}).get("name") if subscription.get("plans") else None,
        "price": subscription.get("plans", {}).get("price") if subscription.get("plans") else None,
        "billing_cycle": subscription.get("plans", {}).get("billing_cycle") if subscription.get("plans") else None,
        "started_at": subscription.get("started_at"),
        "next_billing_date": subscription.get("next_billing_date"),
        "canceled_at": subscription.get("canceled_at"),
        "has_billing_key": bool(subscription.get("billing_key_id") and not subscription.get("billing_keys", {}).get("deleted_at")),
        "billing_key_id": subscription.get("billing_key_id"),
    }

@app.post("/api/subscription/cancel")
def cancel_subscription(user_id: Annotated[str, Depends(get_user_from_jwt)]):
    """구독 취소 API (정책: 만료일까지 사용 가능)

    사용자의 활성 구독에 대해 다음 정기 결제 예약을 취소합니다.
    구독 상태는 'canceled'로 변경되지만, 서비스는 기존 `next_billing_date`까지
    유지됩니다. 빌링키는 사용자가 재개를 원할 경우를 대비해 삭제하지 않습니다.

    Raises:
        HTTPException(400): 활성 구독이 없는 경우.
        HTTPException(500): PortOne에서 결제 예약 취소에 실패한 경우.
    """
    # 1. 사용자의 활성 구독 정보 조회
    subscription = db.get_user_subscription(user_id)
    if not subscription:
        raise HTTPException(status_code=400, detail="취소할 활성 구독이 없습니다.")

    schedule_id_to_cancel = subscription.get("pg_schedule_id")

    # 2. 데이터베이스의 구독 상태를 먼저 업데이트 (Source of Truth)
    #    - status: 'canceled', pg_schedule_id: NULL로 설정하여 즉시 비활성화
    db.update_subscription(
        subscription_id=subscription["id"],
        status="canceled",
        canceled_at=datetime.now(timezone.utc).isoformat(),
        pg_schedule_id=None,
    )

    # 3. PortOne에 예약된 다음 결제(스케줄)가 있으면 취소 시도 (Side Effect)
    if schedule_id_to_cancel:
        result = cancel_payment_schedule(schedule_id_to_cancel)
        if not result["success"]:
            # PortOne 취소가 실패하더라도 DB는 이미 업데이트되었으므로,
            # 전체를 실패시키지 않고 경고만 로깅한다.
            print(f"경고: DB 구독 취소는 성공했으나, PortOne 스케줄(ID: {schedule_id_to_cancel}) 취소에 실패했습니다. "
                  f"오류: {result.get('message')}. (수동 확인 필요)")
    
    return {
        "success": True,
        "message": "구독이 성공적으로 취소되었습니다."
    }


@app.post("/api/subscription/resume")
def resume_subscription(user_id: Annotated[str, Depends(get_user_from_jwt)]):
    """취소된 구독 재개 API

    'canceled' 상태의 구독을 다시 'active'로 변경하고, 다음 결제일에 맞춰
    새로운 결제 예약을 생성합니다.

    Raises:
        HTTPException(400): 재개할 구독이 없거나, 구독에 연결된 빌링키가 없는 경우.
        HTTPException(500): 다음 결제일 정보가 없거나, PortOne 예약 생성에 실패한 경우.
    """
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
        trial_ends_at_dt = datetime.fromisoformat(trial_ends_at_str)
        # UTC 시간과 비교하기 위해 현재 시간도 UTC로 통일
        if trial_ends_at_dt > datetime.now(timezone.utc):
            # 트라이얼 기간 내에 재개하는 경우, 다음 결제일은 트라이얼 종료일
            next_billing_date = trial_ends_at_dt

    # 트라이얼 재개가 아니거나 트라이얼이 만료된 경우, 다음 달로 결제일 설정
    if next_billing_date is None:
        next_billing_date = calculate_next_monthly_payment_date()


    # 3. PortOne 결제 예약 (저수준 API 직접 호출)
    payment_id = generate_payment_id("recurring")
    # Portone API는 'Z'로 끝나는 UTC 시간을 요구
    time_to_pay = next_billing_date.isoformat().replace('+00:00', 'Z')
    
    schedule_result = create_payment_schedule(
        billing_key=billing_key_info["billing_key"],
        payment_id=payment_id,
        time_to_pay=time_to_pay,
        plan=plan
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

    return {"success": True, "message": "구독이 성공적으로 재개되었습니다.", "next_billing_date": next_billing_date.date().isoformat()}

@app.delete("/api/billing-keys/{billing_key_id}")
def delete_billing_key_endpoint(
    billing_key_id: str,
    user_id: Annotated[str, Depends(get_user_from_jwt)],
):
    """빌링키 삭제 API

    사용자의 결제 수단(빌링키)을 PortOne과 데이터베이스에서 모두 삭제합니다.
    안전성을 위해, 활성 구독이 없는 경우에만 삭제가 가능합니다.

    Args:
        billing_key_id (str): 삭제할 빌링키의 데이터베이스 ID.
        user_id (Annotated[str, Depends(get_user_from_jwt)]): JWT 토큰에서 추출된 사용자 ID.

    Raises:
        HTTPException(400): 활성 구독이 존재하는 경우.
        HTTPException(404): 빌링키 ID가 존재하지 않거나, 현재 사용자의 소유가 아닌 경우.
        HTTPException(500): PortOne API 호출에 실패한 경우.
    """
    # 1. 사용자의 최신 구독 상태 확인
    subscription_info = db.get_user_subscription_status(user_id)

    # 1a. 활성 구독이 있다면 빌링키 삭제를 막음.
    if subscription_info and subscription_info.get("status") == "active":
        raise HTTPException(
            status_code=400, 
            detail="구독이 활성 상태인 경우 빌링키를 삭제할 수 없습니다. 먼저 구독을 취소하세요."
        )

    # 1b. 구독 상태와 무관하게, 남아있는 결제 예약이 있다면 먼저 취소.
    schedule_id_to_cancel = subscription_info.get("pg_schedule_id") if subscription_info else None
    if schedule_id_to_cancel:
        print(f"빌링키 삭제 전, 연결된 결제 예약(ID: {schedule_id_to_cancel})을 먼저 취소합니다.")
        cancel_result = cancel_payment_schedule(schedule_id_to_cancel)
        
        if not cancel_result["success"]:
            # 이미 취소되었거나, 찾을 수 없는 등의 '안전한' 오류는 무시하고 진행
            acceptable_errors = [
                "PAYMENT_SCHEDULE_NOT_FOUND",
                "PAYMENT_SCHEDULE_ALREADY_PROCESSED",
                "PAYMENT_SCHEDULE_ALREADY_REVOKED",
                "PARTIAL_SUCCESS"
            ]
            if cancel_result.get("error_type") not in acceptable_errors:
                 # 그 외 실제 오류는 실패 처리
                 raise HTTPException(status_code=500, detail=f"연결된 결제 스케줄 취소 실패: {cancel_result['message']}")
            else:
                 print(f"결제 스케줄은 이미 비활성 상태({cancel_result.get('error_type')})이므로, 빌링키 삭제를 계속합니다.")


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
            print(f"PortOne 빌링키는 이미 존재하지 않음 (오류: {result.get('error_type')}). DB 상태를 동기화합니다.")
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