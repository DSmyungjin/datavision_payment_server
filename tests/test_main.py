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
        return TEST_USER_ID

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
    with patch.object(app_module.db, "check_user_trial_history", return_value=False), \
         patch.object(app_module, "create_scheduled_payment", return_value={
            "success": True,
            "schedule_id": "sched-123",
            "schedule_time": datetime.now().isoformat() + "Z",
            "subscription_id": "sub-001",
        }) as create_sched_mock, \
         patch.object(app_module.db, "add_billing_key_to_trial", return_value=True):

        response = client.post(
            "/api/billings",
            json={"billingKey": "dummy-billing-key"},
            headers=_standard_headers(),
        )

        assert response.status_code == 200, response.json()
        data = response.json()
        assert data["success"] is True
        assert data["type"] == "trial"
        assert create_sched_mock.called


def test_billings_endpoint_for_existing_user(client):
    """/api/billings – 기존(유료) 사용자의 즉시결제+정기예약 플로우"""

    with patch.object(app_module.db, "check_user_trial_history", return_value=True), \
         patch.object(app_module.portone_client, "pay_with_billing_key", return_value={"status": "PAID"}) as pay_mock, \
         patch.object(app_module, "create_scheduled_payment", return_value={
            "success": True,
            "schedule_id": "sched-999",
            "schedule_time": datetime.now().isoformat() + "Z",
        }) as sched_mock, \
         patch.object(app_module.db, "create_full_subscription", return_value={"subscription_id": "sub-999"}):

        resp = client.post(
            "/api/billings",
            json={"billingKey": "dummy-key"},
            headers=_standard_headers(),
        )
        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert body["success"] is True
        assert body["type"] == "immediate_with_recurring"
        assert pay_mock.called and sched_mock.called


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

    with patch.object(app_module.portone_client.payment_schedule, "create_payment_schedule", side_effect=InvalidRequestError("bad")):
        result = app_module.create_payment_schedule("bk", "pid", datetime.now().isoformat())
        assert result["success"] is False
        assert result["error_type"] == "INVALID_REQUEST" 