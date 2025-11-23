#!/usr/bin/env python
"""
Test script to create a payment scheduled for 1 minute later
Usage: python test_payment_1min.py <user_jwt_token> <billing_key>
"""
import sys
import requests
import json
from datetime import datetime, timedelta, timezone

def test_payment_1min(jwt_token: str, billing_key: str, plan_id: int = 11):
    """Test payment with 1 minute delay"""
    
    # API endpoint
    url = "http://localhost:8000/api/billings"
    
    # Headers with JWT token
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Content-Type": "application/json"
    }
    
    # Request body
    data = {
        "billingKey": billing_key,
        "planId": plan_id  # testBASIC plan with no trial
    }
    
    print(f"Testing payment with plan {plan_id} (testBASIC - no trial)")
    print(f"Billing key: {billing_key}")
    print(f"Current time: {datetime.now(timezone.utc).isoformat()}")
    print(f"Expected payment time: {(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()}")
    
    # Make request
    response = requests.post(url, json=data, headers=headers)
    
    print(f"\nResponse status: {response.status_code}")
    print(f"Response body: {json.dumps(response.json(), indent=2)}")
    
    if response.status_code == 200:
        result = response.json()
        if result.get('type') == 'payment':
            print("\n✅ Immediate payment was processed!")
        elif result.get('schedule_id'):
            print(f"\n✅ Payment scheduled with ID: {result.get('schedule_id')}")
            print(f"Scheduled time: {result.get('schedule_time')}")
    else:
        print("\n❌ Request failed!")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python test_payment_1min.py <jwt_token> <billing_key>")
        sys.exit(1)
    
    jwt_token = sys.argv[1]
    billing_key = sys.argv[2]
    plan_id = int(sys.argv[3]) if len(sys.argv) > 3 else 11
    
    test_payment_1min(jwt_token, billing_key, plan_id)