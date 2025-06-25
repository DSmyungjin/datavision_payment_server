import os
import dotenv
import requests
import portone_server_sdk as portone
dotenv.load_dotenv()

client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

def get_schedules():
    url = "https://api.portone.io/payment-schedules"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"PortOne {os.environ['PORTONE_V2_API_KEY_SECRET']}"
    }
    print("token", os.environ["PORTONE_V2_API_KEY_SECRET"])
    response = requests.get(url, headers=headers, json={})
    response.raise_for_status()
    return response.json()

def get_all_schedules():
    schedules = []
    response = client.payment_schedule.get_payment_schedules()
    return response

# billing key 로 결제 예약 조회
def get_schedules_by_billing_key(billing_key: str):
    url = "https://api.portone.io/payment-schedules"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"PortOne {os.environ['PORTONE_V2_API_KEY_SECRET']}"
    }
    payload = {
        "page": {
            "number": 0,
            "size": 100
        },
        "filter": {
            "billing_key": billing_key
        }
    }
    response = requests.get(url, headers=headers, json=payload)
    response.raise_for_status()
    return response.json()

# delete schedule by id
def delete_schedule_by_id(schedule_id: str):
    response = client.payment_schedule.revoke_payment_schedules(schedule_ids=[schedule_id])
    return response

if __name__ == "__main__":
    schedules = delete_schedule_by_id("schedule-id-0727c4ee-d4a6-459a-8e11-39a7b3ea84f7")
    print(schedules)