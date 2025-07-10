"""API 통합 테스트 - BDD 스타일 (수정된 버전)"""
import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, Mock, MagicMock
import jwt
from datetime import datetime, timedelta
import os


class TestAPIIntegration:
    """API 엔드포인트 통합 테스트"""
    
    @pytest.fixture
    def client(self):
        """FastAPI 테스트 클라이언트"""
        # 환경 변수 설정
        os.environ['SUPABASE_JWT_SECRET'] = 'test-secret'
        os.environ['PORTONE_V2_API_KEY_SECRET'] = 'test-portone-key'
        os.environ['PORTONE_WEBHOOK_SECRET'] = 'test-webhook-secret'
        
        # config 모듈의 값들을 패치하고 모듈을 다시 로드
        with patch('config.SUPABASE_JWT_SECRET', 'test-secret'):
            with patch('config.JWT_VERIFY_AUDIENCE', False):
                with patch('config.PORTONE_V2_API_KEY_SECRET', 'test-portone-key'):
                    # main_refactored 모듈의 전역 변수들도 패치
                    with patch('main_refactored.SUPABASE_JWT_SECRET', 'test-secret'):
                        with patch('main_refactored.JWT_VERIFY_AUDIENCE', False):
                            from main_refactored import app
                            return TestClient(app)
    
    @pytest.fixture
    def auth_headers(self):
        """인증 헤더"""
        # 테스트용 JWT 토큰 생성
        payload = {
            "sub": "test-user-123",
            "email": "test@example.com",
            "user_metadata": {"full_name": "Test User"},
            "aud": "authenticated",
            "exp": datetime.utcnow() + timedelta(hours=1)
        }
        
        token = jwt.encode(payload, 'test-secret', algorithm='HS256')
        return {"Authorization": f"Bearer {token}"}
    
    class TestPlansEndpoint:
        """요금제 조회 엔드포인트"""
        
        def test_given_active_plans_when_list_plans_then_return_all(self, client):
            """시나리오: 활성 요금제 목록 조회"""
            # Given: 활성 요금제가 존재
            mock_plans = [
                {
                    "id": 1,
                    "name": "Basic Plan",
                    "price": 10000,
                    "billing_cycle": "MONTHLY",
                    "trial_period_days": 7
                },
                {
                    "id": 2,
                    "name": "Pro Plan",
                    "price": 20000,
                    "billing_cycle": "MONTHLY",
                    "trial_period_days": 14
                }
            ]
            
            with patch('database.get_active_plans', return_value=mock_plans):
                # When: 요금제 목록 조회
                response = client.get("/api/plans")
                
                # Then: 모든 요금제가 반환되어야 함
                assert response.status_code == 200
                data = response.json()
                assert len(data) == 2
                assert data[0]["name"] == "Basic Plan"
                assert data[1]["price"] == 20000
    
    class TestSubscriptionStatusEndpoint:
        """구독 상태 조회 엔드포인트"""
        
        def test_given_active_subscription_when_get_status_then_return_info(
            self, client, auth_headers
        ):
            """시나리오: 활성 구독 상태 조회"""
            # Given: 활성 구독이 존재
            mock_status = {
                "status": "active",
                "plan_name": "Standard Plan",
                "price": 10000,
                "billing_cycle": "MONTHLY",
                "started_at": "2024-01-01T00:00:00Z",
                "next_billing_date": "2024-02-01",
                "canceled_at": None,
                "has_billing_key": True,
                "billing_key_id": "bk-123"
            }
            
            # 전체 서비스 스택을 mock
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.get_subscription_status.return_value = mock_status
                
                # When: 구독 상태 조회
                response = client.get("/api/subscription/status", headers=auth_headers)
                
                # Then: 구독 정보가 반환되어야 함
                assert response.status_code == 200
                data = response.json()
                assert data["status"] == "active"
                assert data["has_billing_key"] is True
        
        def test_given_no_subscription_when_get_status_then_return_404(
            self, client, auth_headers
        ):
            """시나리오: 구독이 없을 때 상태 조회"""
            # Given: 구독이 없음
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.get_subscription_status.return_value = None
                
                # When: 구독 상태 조회
                response = client.get("/api/subscription/status", headers=auth_headers)
                
                # Then: 404 에러가 반환되어야 함
                assert response.status_code == 404
                assert "구독 정보를 찾을 수 없습니다" in response.json()["detail"]
    
    class TestBillingKeyPaymentEndpoint:
        """빌링키 결제 처리 엔드포인트"""
        
        def test_given_new_user_when_process_payment_then_start_trial(
            self, client, auth_headers
        ):
            """시나리오: 신규 사용자 트라이얼 시작"""
            # Given: 빌링키와 플랜 ID
            request_data = {
                "billingKey": "test-billing-key",
                "planId": 1
            }
            
            mock_result = {
                "success": True,
                "type": "trial",
                "trial_days": 7,
                "message": "7일 무료 체험 후 자동 결제가 시작됩니다."
            }
            
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.process_billing_key_payment.return_value = mock_result
                
                # When: 빌링키 결제 처리
                response = client.post("/api/billings", json=request_data, headers=auth_headers)
                
                # Then: 트라이얼이 시작되어야 함
                assert response.status_code == 200
                data = response.json()
                assert data["type"] == "trial"
                assert data["trial_days"] == 7
        
        def test_given_invalid_plan_when_process_payment_then_return_400(
            self, client, auth_headers
        ):
            """시나리오: 잘못된 플랜 ID로 결제 시도"""
            # Given: 존재하지 않는 플랜 ID
            request_data = {
                "billingKey": "test-billing-key",
                "planId": 999
            }
            
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.process_billing_key_payment.side_effect = ValueError("요금제를 찾을 수 없거나 활성화되지 않았습니다.")
                
                # When: 빌링키 결제 처리
                response = client.post("/api/billings", json=request_data, headers=auth_headers)
                
                # Then: 400 에러가 반환되어야 함
                assert response.status_code == 400
                assert "요금제를 찾을 수 없거나" in response.json()["detail"]
    
    class TestSubscriptionCancelEndpoint:
        """구독 취소 엔드포인트"""
        
        def test_given_active_subscription_when_cancel_then_success(
            self, client, auth_headers
        ):
            """시나리오: 활성 구독 취소"""
            # Given: 활성 구독
            mock_result = {
                "success": True,
                "message": "구독이 성공적으로 취소되었습니다."
            }
            
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.cancel_subscription.return_value = mock_result
                
                # When: 구독 취소
                response = client.post("/api/subscription/cancel", headers=auth_headers)
                
                # Then: 취소가 성공해야 함
                assert response.status_code == 200
                data = response.json()
                assert data["success"] is True
                assert "성공적으로 취소" in data["message"]
        
        def test_given_no_subscription_when_cancel_then_return_400(
            self, client, auth_headers
        ):
            """시나리오: 구독이 없을 때 취소 시도"""
            # Given: 구독이 없음
            with patch('main_refactored.subscription_service') as mock_service:
                mock_service.cancel_subscription.side_effect = ValueError("취소할 활성 구독이 없습니다.")
                
                # When: 구독 취소
                response = client.post("/api/subscription/cancel", headers=auth_headers)
                
                # Then: 400 에러가 반환되어야 함
                assert response.status_code == 400
                assert "취소할 활성 구독이 없습니다" in response.json()["detail"]
    
    class TestWebhookEndpoint:
        """웹훅 엔드포인트"""
        
        def test_given_valid_webhook_when_receive_then_process_successfully(self, client):
            """시나리오: 유효한 웹훅 수신"""
            # Given: 유효한 웹훅 데이터
            webhook_data = {"payment_id": "payment-123"}
            
            mock_result = {
                "status": "ok",
                "message": "Webhook processed successfully"
            }
            
            with patch('main_refactored.PORTONE_WEBHOOK_SECRET', 'test-secret'):
                with patch('main_refactored.webhook_service') as mock_service:
                    mock_service.process_payment_webhook.return_value = mock_result
                    
                    # When: 웹훅 수신
                    response = client.post(
                        "/api/payment/webhook",
                        json=webhook_data,
                        headers={"X-Webhook-Signature": "valid-signature"}
                    )
                    
                    # Then: 성공적으로 처리되어야 함
                    assert response.status_code == 200
                    data = response.json()
                    assert data["status"] == "ok"