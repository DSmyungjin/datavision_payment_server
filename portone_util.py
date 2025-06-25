import portone_server_sdk as portone
import os
import dotenv

dotenv.load_dotenv()

portone_client = portone.PaymentClient(secret=os.environ["PORTONE_V2_API_KEY_SECRET"])

def get_all_schedules():
    schedules = []
    response = portone_client.payment_schedule.get_payment_schedules()
    return response

# billing key 로 결제 예약 조회
def get_schedules_by_billing_key(billing_key: str):
    response = portone_client.payment_schedule.get_payment_schedules(
        # filter={"billing_key": {"eq": billing_key}}
    )
    return response

if __name__ == "__main__":
    schedules = get_schedules_by_billing_key("billing-key-0197a585-910d-6821-3ee9-962da2478dc5")
    print(schedules)