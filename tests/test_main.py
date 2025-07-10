#!/usr/bin/env python3
"""test_main.py

FastAPI + pytest test-suite covering 주요 서비스 플로우.
모듈 의존(PortOne SDK, supabase 등)을 런타임에 가짜(stub) 모듈로 삽입해
CI 환경에서도 설치 없이 동작하도록 구성했다.
"""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

###############################################################################
# 1. Stub external dependencies BEFORE importing the application code.
###############################################################################

# ---------------------------------------------------------------------------
# (1) Fake PortOne SDK -------------------------------------------------------
# ---------------------------------------------------------------------------
_fake_portone = types.ModuleType("portone_server_sdk")

# • Sub-modules placeholders
years: list[str] = ["common", "errors", "webhook", "payment"]
for _name in years:
    setattr(_fake_portone, _name, types.ModuleType(_name))

# • Error 클래스들 (테스트에서 몇 개만 사용)
class _InvalidRequestError(Exception):
    pass

class _UnauthorizedError(Exception):
    pass

setattr(_fake_portone.errors, "InvalidRequestError", _InvalidRequestError)
setattr(_fake_portone.errors, "UnauthorizedError", _UnauthorizedError)
setattr(_fake_portone.errors, "PaymentScheduleNotFoundError", Exception)

# • payment.PaidPayment dummy 타입
class _PaidPayment:
    def __init__(self, order_name: str = "", amount_total: int = 0):
        self.order_name = order_name
        self.amount = types.SimpleNamespace(total=amount_total)
        self.customer = types.SimpleNamespace(id="dummy-user")

setattr(_fake_portone.payment, "PaidPayment", _PaidPayment)

# • PaymentClient stub -------------------------------------------------------
class _DummyPaymentSchedule:
    """Stub for payment_schedule client"""

    def create_payment_schedule(self, *args, **kwargs):
        return types.SimpleNamespace(schedule="dummy-schedule")

    def revoke_payment_schedules(self, schedule_ids=None):
        return types.SimpleNamespace(revoked_schedule_ids=schedule_ids or ["dummy"], revoked_at="now")


class _DummyPaymentClient:
    def __init__(self, *_, **__):
        self.payment_schedule = _DummyPaymentSchedule()

    # no-op stubs ------------------------------------------------------------
    def pay_with_billing_key(self, *_, **__):
        return {"status": "PAID"}

    def get_payment(self, payment_id: str):
        return _PaidPayment(order_name="월간 이용권 정기결제", amount_total=8900)

setattr(_fake_portone, "PaymentClient", _DummyPaymentClient)

# • webhook verifier dummy ---------------------------------------------------
class _DummyWebhookVerifier:
    @staticmethod
    def verify(*_args, **_kwargs):
        return True

setattr(_fake_portone.webhook, "verify", _DummyWebhookVerifier.verify)

# Register fake SDK into sys.modules
sys.modules.setdefault("portone_server_sdk", _fake_portone)

# ---------------------------------------------------------------------------
# (2) Fake database 모듈 ------------------------------------------------------
# ---------------------------------------------------------------------------
_fake_db = types.ModuleType("database")

# 필요한 함수만 간단히 stub (MagicMock 으로 지정해 테스트 중 덮어쓰기 쉬움)
for _fn in [
    "ensure_default_plan_exists",
    "check_user_trial_history",
    "start_trial",
    "create_full_subscription",
    "save_payment_record_safely",
    "add_billing_key_to_trial",
    "update_payment_status",
    "handle_successful_payment_webhook",
    "handle_failed_payment_webhook",
]:
    setattr(_fake_db, _fn, MagicMock())

# 기본 반환값 지정
_fake_db.ensure_default_plan_exists.return_value = True

# register
sys.modules.setdefault("database", _fake_db)

###############################################################################
# 2. 이제 애플리케이션(main.py) import --------------------------------------
###############################################################################
import main as app_module  # noqa: E402  (after stubs)

app = app_module.app

###############################################################################
# 3. Pytest fixtures & helpers
###############################################################################

TEST_USER_ID = "test-user-123"

@pytest.fixture(autouse=True)
def _override_jwt_dep():
    """모든 테스트에서 JWT 의존성을 우회한다."""

    def _fake_jwt_checker(authorization: str | None = None):  # 같은 시그니처
        return app_module.UserInfo(
            id=TEST_USER_ID,
            email="test@example.com",
            full_name="Test User"
        )

    app.dependency_overrides[app_module.get_user_from_jwt] = _fake_jwt_checker
    yield
    app.dependency_overrides.pop(app_module.get_user_from_jwt, None)


@pytest.fixture()
def client():
    return TestClient(app)

###############################################################################
# 4. Tests --------------------------------------------------------------------
###############################################################################

def _standard_headers():
    return {"Authorization": "Bearer faketoken"}


def test_billings_endpoint_for_new_trial_user(client):
    """/api/billings – 신규(트라이얼) 사용자의 플로우 검증"""

    # 1) Mock 비즈니스 로직 동작 -------------------------------------------
    with patch.object(app_module.db, "get_user_subscription_status", return_value=None), \
         patch.object(app_module.db, "get_user_active_entitlement", return_value=None), \
         patch.object(app_module.db, "get_plan_by_id", return_value={
            "id": 1,
            "name": "Basic Plan",
            "price": 10000,
            "trial_period_days": 7,
            "is_active": True
         }), \
         patch.object(app_module, "create_scheduled_payment", return_value={
            "success": True,
            "schedule_id": "sched-123",
            "schedule_time": datetime.now().isoformat() + "Z",
            "subscription_id": "sub-001",
        }) as create_sched_mock, \
         patch.object(app_module.db, "save_billing_key", return_value="bk-123"), \
         patch.object(app_module.db, "start_trial", return_value={"subscription_id": "sub-001"}):

        response = client.post(
            "/api/billings",
            json={"billingKey": "dummy-billing-key", "planId": 1},
            headers=_standard_headers(),
        )

        assert response.status_code == 200, response.json()
        data = response.json()
        assert data["success"] is True
        assert data["type"] == "trial"
        assert create_sched_mock.called


def test_billings_endpoint_for_existing_user(client):
    """/api/billings – 기존(유료) 사용자의 즉시결제+정기예약 플로우"""

    # Test case: User has subscription history but no active subscription
    with patch.object(app_module.db, "get_user_subscription_status", return_value={"id": "sub-old"}), \
         patch.object(app_module.db, "get_user_active_entitlement", return_value=None), \
         patch.object(app_module.db, "get_plan_by_id", return_value={
            "id": 1,
            "name": "Basic Plan",
            "price": 10000,
            "trial_period_days": 7,
            "is_active": True
         }), \
         patch.object(app_module.portone_client, "pay_with_billing_key", return_value={"status": "PAID"}) as pay_mock, \
         patch.object(app_module, "save_payment_record_with_status") as save_payment_mock, \
         patch.object(app_module.db, "get_user_subscription_status", return_value={"id": "sub-old"}) as get_sub_mock, \
         patch.object(app_module.db, "reactivate_subscription", return_value={
            "subscription_id": "sub-999",
            "billing_key_id": "bk-999"
         }) as reactivate_mock, \
         patch.object(app_module, "create_scheduled_payment", return_value={
            "success": True,
            "schedule_id": "sched-999", 
            "schedule_time": datetime.now().isoformat() + "Z",
        }) as sched_mock, \
         patch.object(app_module.db, "update_subscription") as update_sub_mock:

        # Need to handle multiple calls to get_user_subscription_status
        get_sub_mock.side_effect = [{"id": "sub-old"}, {"id": "sub-old"}]

        resp = client.post(
            "/api/billings",
            json={"billingKey": "dummy-key", "planId": 1},
            headers=_standard_headers(),
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["success"] is True
        assert body["type"] == "immediate_with_recurring"
        assert pay_mock.called
        assert sched_mock.called
        assert save_payment_mock.called
        assert reactivate_mock.called  # Should reactivate existing subscription


def test_billings_endpoint_for_canceled_user_with_entitlement(client):
    """/api/billings – 취소했지만 권한이 남은 사용자의 재개 플로우"""

    # Test case: User has active entitlement but canceled subscription (scenario C)
    with patch.object(app_module.db, "get_user_subscription_status", return_value=None), \
         patch.object(app_module.db, "get_user_active_entitlement", return_value={
            "id": "ent-123",
            "end_date": (datetime.now() + timedelta(days=15)).isoformat()
         }), \
         patch.object(app_module.db, "get_plan_by_id", return_value={
            "id": 1,
            "name": "Basic Plan", 
            "price": 10000,
            "is_active": True
         }), \
         patch.object(app_module.db, "get_user_subscription", return_value=None), \
         patch.object(app_module, "resume_subscription_with_new_key", return_value={
            "success": True,
            "type": "resumed_with_new_key",
            "message": "구독이 재개되었습니다.",
            "next_billing_date": (datetime.now() + timedelta(days=15)).date().isoformat()
         }) as resume_mock:

        resp = client.post(
            "/api/billings",
            json={"billingKey": "dummy-key", "planId": 1},
            headers=_standard_headers(),
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["success"] is True
        assert body["type"] == "resumed_with_new_key"
        resume_mock.assert_called_once()


def test_billings_endpoint_for_active_user_update_billing_key(client):
    """/api/billings – 활성 구독자가 빌링키만 변경하는 플로우"""

    # Test case: User has active subscription and just wants to update billing key (scenario D)
    with patch.object(app_module.db, "get_user_subscription_status", return_value={"id": "sub-active"}), \
         patch.object(app_module.db, "get_user_active_entitlement", return_value={
            "id": "ent-123",
            "end_date": (datetime.now() + timedelta(days=20)).isoformat()
         }), \
         patch.object(app_module.db, "get_plan_by_id", return_value={
            "id": 1,
            "name": "Basic Plan",
            "price": 10000, 
            "is_active": True
         }), \
         patch.object(app_module.db, "get_user_subscription", return_value={
            "id": "sub-active",
            "status": "active"
         }), \
         patch.object(app_module, "handle_active_user_update_billing_key", return_value={
            "success": True,
            "type": "update_billing_key_only",
            "message": "빌링키가 업데이트되었습니다."
         }) as update_key_mock:

        resp = client.post(
            "/api/billings",
            json={"billingKey": "new-billing-key", "planId": 1},
            headers=_standard_headers(),
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["success"] is True
        assert body["type"] == "update_billing_key_only"
        update_key_mock.assert_called_once()


def test_payment_schedule_cancel_endpoint(client):
    """/api/payment-schedule/cancel – 성공 응답 케이스"""

    with patch.object(app_module, "cancel_payment_schedule", return_value={
        "success": True,
        "message": "cancelled",
    }) as cancel_mock:
        res = client.post(
            "/api/payment-schedule/cancel",
            json={"scheduleId": "schedule-abc"},
            headers=_standard_headers(),
        )
        assert res.status_code == 200, res.json()
        assert res.json()["success"] is True
        cancel_mock.assert_called_once_with("schedule-abc")

###############################################################################
# 5. Optional: decorator(handle_portone_errors) quick check -------------------
###############################################################################

from portone_server_sdk.errors import InvalidRequestError  # type: ignore


def test_handle_portone_errors_decorator():
    """create_payment_schedule 가 InvalidRequestError 를 raise 하면 dict 변환되는지"""

    # Create a mock error with message attribute
    mock_error = types.SimpleNamespace(message="bad request")
    error_instance = InvalidRequestError(_error=mock_error)
    
    plan = {"name": "Test Plan", "price": 10000}
    
    with patch.object(app_module.portone_client.payment_schedule, "create_payment_schedule", side_effect=error_instance):
        result = app_module.create_payment_schedule("bk", "pid", datetime.now().isoformat(), plan, "user-123")
        assert result["success"] is False
        assert result["error_type"] == "INVALID_REQUEST" 