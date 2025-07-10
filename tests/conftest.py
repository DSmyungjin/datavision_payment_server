"""pytest 공통 fixture 설정"""
import pytest
from unittest.mock import Mock, MagicMock
from datetime import datetime, timezone, timedelta

from services.subscription_service import SubscriptionService
from services.payment_service import PaymentService
from services.billing_key_service import BillingKeyService
from services.webhook_service import WebhookService


@pytest.fixture
def mock_portone_client():
    """Mock PortOne 클라이언트"""
    client = Mock()
    client.payment_schedule = Mock()
    client.billing_key = Mock()
    return client


@pytest.fixture
def payment_service(mock_portone_client):
    """PaymentService 인스턴스"""
    return PaymentService(mock_portone_client)


@pytest.fixture
def billing_key_service(mock_portone_client):
    """BillingKeyService 인스턴스"""
    return BillingKeyService(mock_portone_client)


@pytest.fixture
def subscription_service(payment_service, billing_key_service):
    """SubscriptionService 인스턴스"""
    return SubscriptionService(payment_service, billing_key_service)


@pytest.fixture
def webhook_service(mock_portone_client, payment_service):
    """WebhookService 인스턴스"""
    return WebhookService(mock_portone_client, payment_service)


@pytest.fixture
def sample_user():
    """테스트용 사용자 정보"""
    return {
        "id": "test-user-123",
        "email": "test@example.com",
        "full_name": "Test User"
    }


@pytest.fixture
def sample_plan():
    """테스트용 요금제 정보"""
    return {
        "id": 1,
        "name": "Standard Plan",
        "price": 10000,
        "billing_cycle": "MONTHLY",
        "trial_period_days": 7,
        "is_active": True,
        "is_trial_allowed": True
    }


@pytest.fixture
def sample_subscription():
    """테스트용 구독 정보"""
    return {
        "id": "sub-123",
        "user_id": "test-user-123",
        "plan_id": 1,
        "status": "active",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "next_billing_date": (datetime.now(timezone.utc) + timedelta(days=30)).date().isoformat(),
        "billing_key_id": "bk-123",
        "pg_schedule_id": "schedule-123",
        "plans": {
            "id": 1,
            "name": "Standard Plan",
            "price": 10000,
            "billing_cycle": "MONTHLY"
        }
    }


@pytest.fixture
def sample_billing_key():
    """테스트용 빌링키 정보"""
    return {
        "id": "bk-123",
        "user_id": "test-user-123",
        "billing_key": "test-billing-key-456",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "deleted_at": None
    }