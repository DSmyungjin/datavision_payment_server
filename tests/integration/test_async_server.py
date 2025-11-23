"""
Test script for async server functionality
"""

import asyncio
import aiohttp
import json
import os
from dotenv import load_dotenv

load_dotenv()

# Test configuration
BASE_URL = "http://localhost:8001"  # Use different port for async server
TEST_JWT_TOKEN = os.getenv("TEST_JWT_TOKEN", "")  # You'll need to set this

async def test_health_check():
    """Test health check endpoint"""
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{BASE_URL}/") as response:
            data = await response.json()
            print(f"✅ Health check: {data}")
            assert data["status"] == "ok"
            assert data["service"] == "payment-server-async"

async def test_get_plans():
    """Test getting available plans"""
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{BASE_URL}/api/plans") as response:
            data = await response.json()
            print(f"✅ Available plans: {len(data)} plans found")
            for plan in data:
                print(f"   - {plan['name']} ({plan['billing_cycle']}): {plan['price']} KRW")

async def test_get_subscription(token: str):
    """Test getting user subscription status"""
    headers = {"Authorization": f"Bearer {token}"}
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{BASE_URL}/api/subscriptions", headers=headers) as response:
            if response.status == 200:
                data = await response.json()
                print(f"✅ Subscription status: {data}")
            else:
                print(f"❌ Failed to get subscription: {response.status}")

async def test_webhook():
    """Test webhook endpoint"""
    # This is a mock webhook payload - you'll need a real one for proper testing
    webhook_data = {
        "type": "Transaction.Paid",
        "timestamp": "2024-01-01T00:00:00Z",
        "data": {
            "paymentId": "test_payment_123"
        }
    }
    
    headers = {
        "Content-Type": "application/json",
        # Add proper webhook headers here
    }
    
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{BASE_URL}/api/payment/webhook", 
            json=webhook_data,
            headers=headers
        ) as response:
            data = await response.json()
            print(f"✅ Webhook test: {data}")

async def run_tests():
    """Run all tests"""
    print("🚀 Starting async server tests...\n")
    
    # Test 1: Health check
    print("1. Testing health check...")
    await test_health_check()
    print()
    
    # Test 2: Get plans
    print("2. Testing get plans...")
    await test_get_plans()
    print()
    
    # Test 3: Get subscription (requires valid JWT)
    if TEST_JWT_TOKEN:
        print("3. Testing get subscription...")
        await test_get_subscription(TEST_JWT_TOKEN)
        print()
    else:
        print("3. Skipping subscription test (no JWT token provided)")
        print()
    
    # Test 4: Webhook (basic test)
    print("4. Testing webhook endpoint...")
    try:
        await test_webhook()
    except Exception as e:
        print(f"   Webhook test failed (expected): {e}")
    print()
    
    print("✨ All tests completed!")

if __name__ == "__main__":
    print("Note: Make sure to run the async server first with:")
    print("  python -m uvicorn main_async:app --port 8001 --reload")
    print()
    
    asyncio.run(run_tests())