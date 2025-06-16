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

# 웹훅용 엔드포인트 (경로 분리)
@app.post("/api/payment/webhook")
def receive_webhook(request: Request, body=Depends(get_raw_body)):
    try:
        webhook = portone.webhook.verify(
            os.environ["PORTONE_V2_API_KEY_SECRET"],
            body.decode("utf-8"),
            request.headers,
        )
    except portone.webhook.WebhookVerificationError:
        return "Bad Request", 400
    if not isinstance(webhook, dict) and isinstance(
        webhook.data, portone.webhook.WebhookTransactionData
    ):
        sync_payment(webhook.data.payment_id)
    return "OK", 200

@app.get("/api/item")
def get_item():
    return items["shoes"]

# portone_server_sdk.payment.payment_schedule
def create_reservation(user_id, item_id, quantity):
  pass

def cancel_reservation(user_id, reservation_id):
  pass

# 빌링키 결제 처리 엔드포인트
@app.post("/api/billings")
def process_billing_key_payment(
    billing_key: Annotated[str, Body(embed=True, alias="billingKey")],
    user_id: Annotated[str, Depends(get_user_from_jwt)]
):
    """빌링키를 이용한 결제 처리 API"""
    print(f"빌링키 결제 요청 - User ID: {user_id}, Billing Key: {billing_key}")  # 디버깅용
    
    # 새로운 결제 ID 생성
    payment_id = f"payment_{uuid.uuid4().hex[:16]}"
    
    try:
        # 포트원 빌링키 결제 API 호출
        payment_response = portone_client.pay_with_billing_key(
            payment_id=payment_id,
            billing_key=billing_key,
            order_name="월간 이용권 정기결제",
            customer=portone.common.CustomerInput(
                id=user_id,
                name=portone.common.CustomerNameInput(
                    full="고객명"  # CustomerNameInput으로 감쌈
                ),
                email="customer@example.com"  # 실제로는 사용자 정보에서 가져와야 함
            ),
            amount=portone.common.PaymentAmountInput(
                total=8900
            ),
            currency="KRW",
            products=[
                portone.common.PaymentProduct(
                    id="monthly_subscription",
                    name="월간 이용권",
                    amount=8900,
                    quantity=1
                )
            ]
        )
        
        # 결제 상태를 저장
        payment_store[payment_id] = Payment("PAID")
        
        print(f"빌링키 결제 성공: {payment_response}")
        
        return {
            "success": True,
            "payment_id": payment_id,
            "payment": payment_response,
            "message": "결제가 성공적으로 처리되었습니다."
        }
        
    except Exception as e:
        print(f"빌링키 결제 실패: {str(e)}")
        # HTTP 500 에러로 응답
        raise HTTPException(
            status_code=500, 
            detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}"
        )

async def get_billing_key_async(payment_id):
  # 페이먼트 아이디로 빌링키 조회
  pass

# 예약하기
def create_reservation(user_id, item_id, quantity):
    pass
# TODO 예약 취소하기

# TODO 웹훅 처리하기