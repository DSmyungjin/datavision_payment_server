import os
import dotenv
import requests
import portone_server_sdk as portone
from datetime import datetime, timedelta, timezone
dotenv.load_dotenv()

# 서울 시간(KST, UTC+9) 정의
KST = timezone(timedelta(hours=9))

client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

def get_all_schedules():
    schedules = []
    response = client.payment_schedule.get_payment_schedules()
    return response

# billing key 로 결제 예약 조회
def get_schedules_by_billing_key(billing_key: str):
    # 오늘부터 한 달 후까지 (서울 시간 기준)
    today = datetime.now(KST) - timedelta(days=1)
    one_month_later = today + timedelta(days=30)
    
    url = "https://api.portone.io/payment-schedules"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"PortOne {os.environ['PORTONE_V2_API_KEY_SECRET']}"
    }
    payload = {
        "filter": {
            "billingKey": billing_key,
            "isForTest": True,
            "from": today.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "until": one_month_later.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        }
    }
    
    print(f"조회 범위: {today.strftime('%Y-%m-%d')} ~ {one_month_later.strftime('%Y-%m-%d')}")
    print(f"payload: {payload}")
    
    response = requests.get(url, headers=headers, json=payload)
    response.raise_for_status()
    return response.json()

# delete schedule by id
def delete_schedule_by_id(schedule_id: str):
    response = client.payment_schedule.revoke_payment_schedules(schedule_ids=[schedule_id])
    return response

def get_schedules():
    today = datetime.now(KST)
    one_month_later = today + timedelta(days=30)
    url = "https://api.portone.io/payment-schedules"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"PortOne {os.environ['PORTONE_V2_API_KEY_SECRET']}"
    }
    payload = {
        "filter": {
            "isForTest": True,
            "from": today.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "until": one_month_later.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        }
    }
    print("token", os.environ["PORTONE_V2_API_KEY_SECRET"])
    response = requests.get(url, headers=headers, json=payload)
    response.raise_for_status()
    return response.json()


def create_minutes_payment_schedule(billing_key: str, minutes: int = 3):
    """
    1분 후 예약결제 생성 (웹훅 테스트용)
    
    Args:
        billing_key: 결제에 사용할 빌링키
        
    Returns:
        결제 예약 생성 결과
    """
    try:
        # N분 후 시간 계산 (서울 시간 기준)
        n_minutes_later = datetime.now(KST) + timedelta(minutes=minutes)
        # PortOne API를 위해 UTC로 변환
        time_to_pay = n_minutes_later.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        
        # 테스트용 결제 ID 생성
        payment_id = f"webhook_test_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}"
        
        print(f"예약결제 생성 중...")
        print(f"빌링키: {billing_key}")
        print(f"결제 ID: {payment_id}")
        print(f"결제 예정 시간: {time_to_pay}")
    
        # PortOne 결제 예약 생성
        response = client.payment_schedule.create_payment_schedule(
            payment_id=payment_id,
            payment=portone.common.BillingKeyPaymentInput(
                billing_key=billing_key,
                order_name="웹훅 테스트 결제",
                amount=portone.common.PaymentAmountInput(
                    total=1000  # 1,000원 테스트 결제
                ),
                currency="KRW",
            ),
            time_to_pay=time_to_pay
        )
        print(response)
        print(f"✅ 예약결제 생성 완료!")
        print(f"Schedule ID: {response.schedule.id if hasattr(response, 'schedule') else 'N/A'}")
        print(f"Payment ID: {payment_id}")
        print(f"약 {minutes}분 후 ({time_to_pay}, UTC)에 자동 결제됩니다.")
        print(f"웹훅이 정상 작동하는지 서버 로그를 확인하세요!")
        
        return {
            "success": True,
            "payment_id": payment_id,
            "schedule_id": getattr(response.schedule, 'id', None) if hasattr(response, 'schedule') else None,
            "time_to_pay": time_to_pay,
            "message": f"{minutes}분 후 예약결제가 생성되었습니다."
        }
        
    except Exception as e:
        print(f"❌ 예약결제 생성 실패: {str(e)}")
        return {
            "success": False,
            "error": str(e),
            "message": "예약결제 생성에 실패했습니다."
        } 
    

if __name__ == "__main__":
    # 오늘부터 한 달 후까지의 미래 스케줄 조회
    # schedules = get_schedules_by_billing_key("billing-key-0197b02e-e24a-5f54-0aee-ba50b3035836")
    # print(schedules)
    # 오늘부터 한 달 후까지의 미래 스케줄 조회 전체
    # schedules = get_schedules()
    # print(schedules)

    # 스케줄 취소
    # result = delete_schedule_by_id("schedule-id-8d7abc5e-b7f0-4491-8c75-23a29af1ad5c")
    # print(result)

    test_billing_key = "billing-key-0197b04f-9937-2ca5-90b1-36c8ca9cc839"
    # 빌리키 삭제
    # delete billing key
    result = client.billing_key.delete_billing_key(billing_key=test_billing_key)
    print(result)
    
    # 빌리키 조회
    # test_billing_key = "billing-key-0197b04f-9937-2ca5-90b1-36c8ca9cc839"
    # schedules = get_schedules_by_billing_key(test_billing_key)
    # print(schedules)

    # 1분 후 예약결제 테스트
    
    # schedule_result = create_minutes_payment_schedule(test_billing_key, 1)
    # print("3분 후 예약결제 결과:", schedule_result)
# 