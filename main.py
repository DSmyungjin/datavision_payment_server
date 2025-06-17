import json
import os
import uuid
from dataclasses import dataclass
from typing import Annotated

import portone_server_sdk as portone
from fastapi import Body, Depends, FastAPI, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import dotenv 
import jwt 
dotenv.load_dotenv()

# 설정값 상수
SUBSCRIPTION_AMOUNT = 8900  # 월간 구독료
SUBSCRIPTION_CURRENCY = "KRW"
SUBSCRIPTION_ORDER_NAME = "월간 이용권 정기결제"
DEFAULT_PAYMENT_HOUR = 10  # 정기 결제 시간 (오전 10시)

# 사용자 타입별 트라이얼 기간 정책
TRIAL_PERIOD_POLICY = {
    "trial": 14,        # 신규 트라이얼 사용자: 14일
}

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

items = {item.id: item for item in [Item("shoes", "나이키 와플 트레이너 2 SD", 1000, "KRW")]}
portone_client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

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


@app.get("/api/item")
def get_item():
    return items["shoes"]

# portone_server_sdk.payment.payment_schedule
def create_reservation(user_id, item_id, quantity):
  pass

def cancel_reservation(user_id, reservation_id):
  pass

# 빌링키 결제 처리 엔드포인트 (자동 정책 적용)
@app.post("/api/billings")
def process_billing_key_payment(
    user_id: Annotated[str, Depends(get_user_from_jwt)],  # JWT에서 자동 추출
    billing_key: Annotated[str, Body(embed=True, alias="billingKey")],
):
    """빌링키를 이용한 자동 결제 API - 서버가 사용자 상태에 따라 자동 처리"""
    payment_id = f"payment_{uuid.uuid4().hex[:16]}"
    
    print(f"빌링키 결제 요청 - User ID: {user_id}")
    
    try:
        # 1. 사용자 트라이얼 이력 확인
        has_used_trial = check_user_trial_history(user_id)
        
        if not has_used_trial:
            # 신규 사용자: 트라이얼 적용 (14일 후 첫 결제)
            return handle_trial_user_payment(user_id, billing_key, payment_id)
        else:
            # 기존 사용자: 즉시 결제 + 1개월 후 정기결제
            return handle_existing_user_payment(user_id, billing_key, payment_id)
            
    except Exception as e:
        print(f"빌링키 결제 처리 중 예상치 못한 오류: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}"
        )

def check_user_trial_history(user_id: str) -> bool:
    """사용자가 이전에 트라이얼을 사용한 이력이 있는지 확인"""
    # TODO: 실제 DB 구현 필요
    # user_history = get_user_payment_history(user_id)
    # return user_history.get("has_used_trial", False)
    
    # 일단 임시로 False 반환 (모든 사용자를 신규로 처리)
    return False

def handle_trial_user_payment(user_id: str, billing_key: str, payment_id: str):
    """신규 사용자 트라이얼 처리: 14일 후 첫 결제 예약"""
    print(f"신규 사용자 트라이얼 처리 - User ID: {user_id}")
    
    # 14일 후 첫 결제 예약
    trial_days = TRIAL_PERIOD_POLICY["trial"]
    result = setup_trial_payment_schedule(billing_key, user_id, trial_days)
    
    if result["success"]:
        # TODO: 사용자의 트라이얼 사용 이력을 DB에 기록
        # mark_user_trial_used(user_id, result["schedule_id"])
        
        return {
            "success": True,
            "type": "trial",
            "trial_days": trial_days,
            "schedule_id": result["schedule_id"],
            "schedule_time": result["schedule_time"],
            "message": f"{trial_days}일 무료 체험 후 자동 결제가 시작됩니다."
        }
    else:
        raise HTTPException(
            status_code=500,
            detail=f"트라이얼 결제 예약에 실패했습니다: {result['message']}"
        )

def handle_existing_user_payment(user_id: str, billing_key: str, payment_id: str):
    """기존 사용자 처리: 즉시 결제 + 1개월 후 정기결제"""
    print(f"기존 사용자 즉시 결제 처리 - User ID: {user_id}")
    
    try:
        # 1. 즉시 결제 실행
        payment_response = portone_client.pay_with_billing_key(
            payment_id=payment_id,
            billing_key=billing_key,
            order_name=SUBSCRIPTION_ORDER_NAME,
            customer=portone.common.CustomerInput(
                id=user_id,
                name=portone.common.CustomerNameInput(
                    full="고객명"
                ),
                email="customer@example.com"
            ),
            amount=portone.common.PaymentAmountInput(
                total=SUBSCRIPTION_AMOUNT
            ),
            currency=SUBSCRIPTION_CURRENCY,
            products=[
                portone.common.PaymentProduct(
                    id="monthly_subscription",
                    name="월간 이용권",
                    amount=SUBSCRIPTION_AMOUNT,
                    quantity=1
                )
            ]
        )
        
        payment_store[payment_id] = Payment("PAID")
        print(f"기존 사용자 즉시 결제 성공: {payment_response}")
        
        # 2. 1개월 후 정기 결제 예약
        next_payment_schedule = setup_monthly_recurring_payment(billing_key, user_id)
        
        response_data = {
            "success": True,
            "type": "immediate_with_recurring",
            "payment_id": payment_id,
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
        raise HTTPException(status_code=400, detail=f"잘못된 결제 요청입니다: {str(e)}")
    except portone.errors.UnauthorizedError as e:
        print(f"즉시 결제 실패 - 인증 오류: {str(e)}")
        raise HTTPException(status_code=401, detail="결제 인증에 실패했습니다.")
    except portone.errors.BillingKeyNotFoundError as e:
        print(f"즉시 결제 실패 - 빌링키 없음: {str(e)}")
        raise HTTPException(status_code=404, detail="빌링키를 찾을 수 없습니다.")
    except portone.errors.BillingKeyAlreadyDeletedError as e:
        print(f"즉시 결제 실패 - 빌링키 삭제됨: {str(e)}")
        raise HTTPException(status_code=410, detail="빌링키가 삭제되어 결제할 수 없습니다.")

def setup_trial_payment_schedule(billing_key: str, user_id: str, trial_days: int):
    """트라이얼 기간 후 첫 결제 예약"""
    from datetime import datetime, timedelta
    
    # 트라이얼 기간 후 첫 결제 예약
    first_payment_time = (datetime.now() + timedelta(days=trial_days)).isoformat() + "Z"
    first_payment_id = f"trial_first_{uuid.uuid4().hex[:16]}"
    
    print(f"트라이얼 첫 결제 예약 - User ID: {user_id}, 예약 시간: {first_payment_time}")
    
    try:
        result = create_payment_schedule(billing_key, first_payment_id, first_payment_time)
        
        if result["success"]:
            # TODO: 데이터베이스에 트라이얼 정보 저장
            # save_trial_schedule_to_db(user_id, first_payment_id, first_payment_time, trial_days)
            
            return {
                "success": True,
                "schedule_id": first_payment_id,
                "schedule_time": first_payment_time,
                "message": f"{trial_days}일 후 첫 결제가 예약되었습니다."
            }
        else:
            return {
                "success": False,
                "message": f"트라이얼 결제 예약에 실패했습니다: {result['message']}"
            }
            
    except Exception as e:
        print(f"트라이얼 결제 예약 중 예상치 못한 오류: {str(e)}")
        return {
            "success": False,
            "message": f"결제 예약 중 오류가 발생했습니다: {str(e)}"
        }

def setup_monthly_recurring_payment(billing_key: str, user_id: str):
    """1개월 후 정기 결제 예약"""
    from datetime import datetime, timedelta
    
    # 1개월 후 정기 결제 예약
    next_payment_time = (datetime.now() + timedelta(days=30)).isoformat() + "Z"
    next_payment_id = f"monthly_recurring_{uuid.uuid4().hex[:16]}"
    
    print(f"정기 결제 예약 - User ID: {user_id}, 예약 시간: {next_payment_time}")
    
    try:
        result = create_payment_schedule(billing_key, next_payment_id, next_payment_time)
        
        if result["success"]:
            # TODO: 데이터베이스에 정기 결제 정보 저장
            # save_recurring_schedule_to_db(user_id, next_payment_id, next_payment_time)
            
            return {
                "success": True,
                "schedule_id": next_payment_id,
                "schedule_time": next_payment_time,
                "message": "1개월 후 정기 결제가 예약되었습니다."
            }
        else:
            return {
                "success": False,
                "message": f"정기 결제 예약에 실패했습니다: {result['message']}"
            }
            
    except Exception as e:
        print(f"정기 결제 예약 중 예상치 못한 오류: {str(e)}")
        return {
            "success": False,
            "message": f"결제 예약 중 오류가 발생했습니다: {str(e)}"
        }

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

# 각 이벤트 타입별 핸들러 함수들
def handle_transaction_paid(data):
    """결제 승인 처리 (예약 결제 성공 시 다음 예약 자동 설정 포함)"""
    payment_id = data.get("paymentId")
    transaction_id = data.get("transactionId")
    store_id = data.get("storeId")
    
    print(f"결제 승인 - Payment ID: {payment_id}, Transaction ID: {transaction_id}")
    
    # 결제 상태 업데이트
    if payment_id in payment_store:
        payment_store[payment_id].status = "PAID"
    else:
        payment_store[payment_id] = Payment("PAID")
    
    # 예약 결제인 경우 다음 결제 자동 예약
    if payment_id.startswith("trial_next_") or payment_id.startswith("returning_next_"):
        setup_recurring_payment(payment_id, data)
    
    # TODO: 데이터베이스에 결제 완료 상태 저장
    # TODO: 사용자에게 결제 완료 알림 발송

def setup_recurring_payment(payment_id: str, webhook_data: dict):
    """정기 결제 다음 회차 자동 예약"""
    try:
        # 결제 정보 조회하여 빌링키 및 사용자 정보 획득
        payment_info = portone_client.get_payment(payment_id=payment_id)
        
        if hasattr(payment_info, 'billing_key') and payment_info.billing_key:
            billing_key = payment_info.billing_key
            customer_id = payment_info.customer.id if payment_info.customer else None
            
            if billing_key and customer_id:
                # 다음 정기 결제 주기 결정 (베스트 프랙티스: 일정한 주기 유지)
                from datetime import datetime, timedelta
                
                # 월 단위 정기 결제 (매월 동일한 날짜에 실행)
                next_payment_time = calculate_next_monthly_payment_date().isoformat() + "Z"
                next_payment_id = f"recurring_{uuid.uuid4().hex[:16]}"
                
                result = create_payment_schedule(billing_key, next_payment_id, next_payment_time)
                
                if result["success"]:
                    print(f"정기 결제 다음 회차 예약 완료 - Payment ID: {next_payment_id}, 예약 시간: {next_payment_time}")
                    
                    # TODO: 데이터베이스에 정기 결제 정보 업데이트
                    # update_subscription_schedule(customer_id, next_payment_id, next_payment_time)
                    
                    # TODO: 사용자에게 다음 결제 예약 알림
                    # send_next_payment_notification(customer_id, next_payment_time)
                    
                else:
                    print(f"정기 결제 다음 회차 예약 실패: {result['message']}")
                    
                    # TODO: 관리자에게 실패 알림
                    # notify_admin_recurring_payment_failure(customer_id, payment_id, result['message'])
            else:
                print(f"정기 결제 자동 예약 실패 - 빌링키 또는 고객 ID 누락: billing_key={billing_key}, customer_id={customer_id}")
    
    except portone.errors.PaymentNotFoundError as e:
        print(f"정기 결제 자동 예약 실패 - 결제 정보 없음: {str(e)}")
    except Exception as e:
        print(f"정기 결제 자동 예약 중 오류: {str(e)}")

def calculate_next_monthly_payment_date():
    """다음 월 정기 결제 날짜 계산 (베스트 프랙티스)"""
    from datetime import datetime, timedelta
    from calendar import monthrange
    
    now = datetime.now()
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
        microsecond=0
    )
    
    return next_payment_date

def handle_transaction_failed(data):
    """결제 실패 처리"""
    payment_id = data.get("paymentId")
    transaction_id = data.get("transactionId")
    
    print(f"결제 실패 - Payment ID: {payment_id}, Transaction ID: {transaction_id}")
    
    # 결제 상태 업데이트
    if payment_id in payment_store:
        payment_store[payment_id].status = "FAILED"
    else:
        payment_store[payment_id] = Payment("FAILED")
    
    # TODO: 사용자에게 결제 실패 알림 발송

def handle_transaction_cancelled(data):
    """결제 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    print(f"결제 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")
    
    # 결제 상태 업데이트
    if payment_id in payment_store:
        payment_store[payment_id].status = "CANCELLED"
    
    # TODO: 환불 처리 로직
    # TODO: 사용자에게 취소 완료 알림 발송

def handle_transaction_partial_cancelled(data):
    """부분 취소 처리"""
    payment_id = data.get("paymentId")
    cancellation_id = data.get("cancellationId")
    
    print(f"부분 취소 - Payment ID: {payment_id}, Cancellation ID: {cancellation_id}")
    
    # TODO: 부분 환불 처리 로직

def handle_transaction_ready(data):
    """결제창 열림 처리"""
    payment_id = data.get("paymentId")
    print(f"결제창 열림 - Payment ID: {payment_id}")
    
    # TODO: 결제 시작 로그 기록

def handle_virtual_account_issued(data):
    """가상계좌 발급 처리"""
    payment_id = data.get("paymentId")
    print(f"가상계좌 발급 - Payment ID: {payment_id}")
    
    # TODO: 사용자에게 가상계좌 정보 전송

def handle_pay_pending(data):
    """결제 승인 대기 처리"""
    payment_id = data.get("paymentId")
    print(f"결제 승인 대기 - Payment ID: {payment_id}")
    
    if payment_id in payment_store:
        payment_store[payment_id].status = "PENDING"

def handle_cancel_pending(data):
    """취소 대기 처리"""
    payment_id = data.get("paymentId")
    print(f"취소 대기 - Payment ID: {payment_id}")

def handle_dispute_created(data):
    """분쟁 발생 처리"""
    payment_id = data.get("paymentId")
    print(f"분쟁 발생 - Payment ID: {payment_id}")
    
    # TODO: 관리자에게 분쟁 알림

def handle_dispute_resolved(data):
    """분쟁 해소 처리"""
    payment_id = data.get("paymentId")
    print(f"분쟁 해소 - Payment ID: {payment_id}")

def handle_billing_key_issued(data):
    """빌링키 발급 처리"""
    billing_key = data.get("billingKey")
    store_id = data.get("storeId")
    
    print(f"빌링키 발급 완료 - Billing Key: {billing_key}")
    
    # TODO: 데이터베이스에 빌링키 정보 저장
    # TODO: 정기결제 설정 완료 알림

def handle_billing_key_failed(data):
    """빌링키 발급 실패 처리"""
    store_id = data.get("storeId")
    print(f"빌링키 발급 실패 - Store ID: {store_id}")
    
    # TODO: 사용자에게 빌링키 발급 실패 알림

def handle_billing_key_deleted(data):
    """빌링키 삭제 처리"""
    billing_key = data.get("billingKey")
    print(f"빌링키 삭제 - Billing Key: {billing_key}")
    
    # TODO: 정기결제 해지 처리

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

# TODO: 데이터베이스 관련 헬퍼 함수들 (구현 필요)
def save_trial_schedule_to_db(user_id: str, schedule_id: str, schedule_time: str, trial_days: int):
    """트라이얼 결제 예약 정보를 데이터베이스에 저장"""
    # 구현 예시:
    # - Supabase 또는 다른 DB에 trial_schedules 테이블에 저장
    # - user_id, schedule_id, schedule_time, trial_days, status, created_at 등 저장
    pass

def save_recurring_schedule_to_db(user_id: str, schedule_id: str, schedule_time: str):
    """정기 결제 예약 정보를 데이터베이스에 저장"""
    # 구현 예시:
    # - Supabase 또는 다른 DB에 recurring_schedules 테이블에 저장
    # - user_id, schedule_id, schedule_time, status, created_at 등 저장
    pass

def mark_user_trial_used(user_id: str, schedule_id: str):
    """사용자의 트라이얼 사용 이력을 DB에 기록"""
    # 구현 예시:
    # - users 테이블의 has_used_trial을 True로 업데이트
    # - trial_history 테이블에 사용 이력 추가
    # - 향후 check_user_trial_history에서 참조
    pass

def get_user_payment_history(user_id: str) -> dict:
    """사용자 결제 히스토리 조회"""
    # 구현 예시:
    # - trial_history, payments, subscriptions 테이블 조인 조회
    # - 트라이얼 사용 여부, 이전 구독 이력 등 반환
    # 
    # return {
    #     "has_used_trial": False,
    #     "active_subscriptions": [],
    #     "payment_count": 0,
    #     "last_payment_date": None,
    #     "failed_payment_count": 0
    # }
    pass

def update_subscription_schedule(user_id: str, schedule_id: str, schedule_time: str):
    """구독 예약 정보 업데이트"""
    # 구현 예시:
    # - 기존 예약을 업데이트하거나 새 예약으로 교체
    # - 이전 예약은 cancelled 상태로 변경
    pass

def get_user_subscription_info(user_id: str):
    """사용자 구독 정보 조회"""
    # 구현 예시:
    # - 현재 구독 상태, 빌링키, 다음 결제 예정일 등 반환
    pass

# TODO: 알림 관련 헬퍼 함수들 (구현 필요)
def send_next_payment_notification(user_id: str, next_payment_time: str):
    """다음 결제 예약 알림 발송"""
    # 구현 예시:
    # - 이메일, 푸시 알림, SMS 등으로 사용자에게 알림
    # - "다음 결제가 {next_payment_time}에 예약되었습니다" 메시지
    pass

def notify_admin_recurring_payment_failure(user_id: str, payment_id: str, error_message: str):
    """정기 결제 실패 시 관리자 알림"""
    # 구현 예시:
    # - Slack, 이메일 등으로 관리자에게 알림
    # - 에러 로그 수집 시스템에 기록
    pass

def send_payment_failure_notification(user_id: str, payment_id: str, error_message: str):
    """결제 실패 알림 발송"""
    # 구현 예시:
    # - 사용자에게 결제 실패 알림
    # - 다시 시도 링크 제공
    pass

# TODO: 결제 재시도 로직 (베스트 프랙티스)
def setup_payment_retry(billing_key: str, user_id: str, failed_payment_id: str, retry_count: int = 0):
    """결제 실패 시 재시도 설정"""
    from datetime import datetime, timedelta
    
    # 베스트 프랙티스: 지수 백오프로 재시도 간격 증가
    retry_intervals = [1, 3, 7]  # 1일, 3일, 7일 후 재시도
    
    if retry_count < len(retry_intervals):
        retry_time = (datetime.now() + timedelta(days=retry_intervals[retry_count])).isoformat() + "Z"
        retry_payment_id = f"retry_{failed_payment_id}_{retry_count + 1}"
        
        result = create_payment_schedule(billing_key, retry_payment_id, retry_time)
        
        if result["success"]:
            print(f"결제 재시도 예약 완료 - Payment ID: {retry_payment_id}, 재시도 횟수: {retry_count + 1}")
            # TODO: 재시도 정보를 데이터베이스에 저장
        else:
            print(f"결제 재시도 예약 실패: {result['message']}")
    else:
        print(f"최대 재시도 횟수 초과 - User ID: {user_id}, Payment ID: {failed_payment_id}")
        # TODO: 구독 일시정지 또는 해지 처리
        # TODO: 사용자에게 수동 결제 요청 알림

async def get_billing_key_with_payment_id_async(payment_id):
    # 페이먼트 아이디로 빌링키 조회 (subscription 테이블에서 조회)
    pass

# 예약하기
def create_payment_schedule(billing_key, payment_id, time_to_pay):
    """결제 예약 생성 함수"""
    try:
        response = portone_client.payment_schedule.create_payment_schedule(
            payment_id=payment_id,
            payment=portone.common.BillingKeyPaymentInput(
                billing_key=billing_key,
                order_name=SUBSCRIPTION_ORDER_NAME,
                amount=portone.common.PaymentAmountInput(
                    total=SUBSCRIPTION_AMOUNT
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
        
    except portone.errors.AlreadyPaidOrWaitingError as e:
        return {
            "success": False,
            "message": "결제가 이미 완료되었거나 대기중입니다.",
            "error_type": "ALREADY_PAID_OR_WAITING",
            "details": str(e)
        }
        
    except portone.errors.BillingKeyAlreadyDeletedError as e:
        return {
            "success": False,
            "message": "빌링키가 이미 삭제되었습니다.",
            "error_type": "BILLING_KEY_ALREADY_DELETED",
            "details": str(e)
        }
        
    except portone.errors.PaymentScheduleAlreadyExistsError as e:
        return {
            "success": False,
            "message": "결제 예약건이 이미 존재합니다.",
            "error_type": "PAYMENT_SCHEDULE_ALREADY_EXISTS",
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

def cancel_payment_schedule(payment_id):
    """결제 예약 취소 함수"""
    try:
        response = portone_client.payment_schedule.revoke_payment_schedules(schedule_ids=[payment_id])
        
        # 성공 케이스 (200 OK)
        if hasattr(response, 'revoked_schedule_ids') and payment_id in response.revoked_schedule_ids:
            return {
                "success": True,
                "message": "결제 예약이 성공적으로 취소되었습니다.",
                "revoked_schedule_ids": response.revoked_schedule_ids,
                "revoked_at": getattr(response, 'revoked_at', None)
            }
        else:
            return {
                "success": False,
                "message": "결제 예약 취소 요청은 처리되었으나 해당 ID가 취소 목록에 없습니다.",
                "error_type": "PARTIAL_SUCCESS"
            }
            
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
        
    except portone.errors.PaymentScheduleNotFoundError as e:
        return {
            "success": False,
            "message": "결제 예약건을 찾을 수 없습니다.",
            "error_type": "PAYMENT_SCHEDULE_NOT_FOUND",
            "details": str(e)
        }
        
    except portone.errors.BillingKeyAlreadyDeletedError as e:
        return {
            "success": False,
            "message": "빌링키가 이미 삭제되었습니다.",
            "error_type": "BILLING_KEY_ALREADY_DELETED",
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
        
    except Exception as e:
        return {
            "success": False,
            "message": "예상치 못한 오류가 발생했습니다.",
            "error_type": "UNKNOWN_ERROR",
            "details": str(e)
        }