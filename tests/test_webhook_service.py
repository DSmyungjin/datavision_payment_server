"""웹훅 서비스 BDD 스타일 테스트"""
import pytest
from unittest.mock import patch, Mock, MagicMock

import portone_server_sdk as portone
import database as db


class TestWebhookService:
    """웹훅 서비스 비즈니스 로직 테스트"""
    
    class TestProcessPaymentWebhook:
        """결제 웹훅 처리 시나리오"""
        
        def test_given_valid_payment_webhook_when_process_then_verify_and_handle(
            self, webhook_service, mock_portone_client
        ):
            """시나리오: 유효한 결제 웹훅 수신 및 처리"""
            # Given: 유효한 웹훅 데이터
            webhook_body = b'{"payment_id": "payment-123"}'
            headers = {'X-Webhook-Signature': 'valid-signature'}
            webhook_secret = 'test-secret'
            
            # Mock 웹훅 검증
            mock_webhook = {'payment_id': 'payment-123'}
            
            with patch.object(portone.webhook, 'verify', return_value=mock_webhook):
                with patch.object(webhook_service, '_process_payment_event') as mock_process:
                    mock_process.return_value = {"status": "ok", "message": "Processed"}
                    
                    # When: 웹훅 처리
                    result = webhook_service.process_payment_webhook(webhook_body, headers, webhook_secret)
                    
                    # Then: 웹훅이 검증되고 처리되어야 함
                    assert result['status'] == 'ok'
                    portone.webhook.verify.assert_called_once_with(
                        webhook_secret,
                        webhook_body.decode("utf-8"),
                        headers
                    )
                    mock_process.assert_called_once_with('payment-123')
        
        def test_given_invalid_webhook_signature_when_process_then_raise_error(
            self, webhook_service
        ):
            """시나리오: 잘못된 웹훅 서명"""
            # Given: 잘못된 서명
            webhook_body = b'{"payment_id": "payment-123"}'
            headers = {'X-Webhook-Signature': 'invalid-signature'}
            webhook_secret = 'test-secret'
            
            # Mock 웹훅 검증 실패
            with patch.object(portone.webhook, 'verify') as mock_verify:
                mock_verify.side_effect = portone.webhook.WebhookVerificationError("Invalid signature")
                
                # When/Then: 검증 에러가 발생해야 함
                with pytest.raises(ValueError, match="Webhook verification failed"):
                    webhook_service.process_payment_webhook(webhook_body, headers, webhook_secret)
        
        def test_given_non_payment_webhook_when_process_then_ignore(
            self, webhook_service
        ):
            """시나리오: 결제가 아닌 웹훅 수신"""
            # Given: 결제 ID가 없는 웹훅
            webhook_body = b'{"other_event": "data"}'
            headers = {'X-Webhook-Signature': 'valid-signature'}
            webhook_secret = 'test-secret'
            
            mock_webhook = {'other_event': 'data'}
            
            with patch.object(portone.webhook, 'verify', return_value=mock_webhook):
                # When: 웹훅 처리
                result = webhook_service.process_payment_webhook(webhook_body, headers, webhook_secret)
                
                # Then: 무시되어야 함
                assert result['status'] == 'ok'
                assert result['message'] == 'Not a payment webhook'
    
    class TestProcessPaymentEvent:
        """결제 이벤트 처리 시나리오"""
        
        def test_given_paid_event_when_process_then_handle_success(
            self, webhook_service, mock_portone_client
        ):
            """시나리오: 결제 성공 이벤트 처리"""
            # Given: 결제 성공 정보
            mock_payment = Mock()
            mock_payment.customer = Mock(id='test-user-123')
            mock_payment.billing_key = 'test-billing-key'
            mock_payment.amount = Mock(total=10000)
            mock_payment.id = 'payment-123'
            type(mock_payment).__name__ = 'PaidPayment'
            
            mock_portone_client.get_payment.return_value = mock_payment
            
            with patch.object(db, 'get_billing_key_by_key', return_value={'user_id': 'test-user-123'}):
                with patch.object(webhook_service, '_handle_paid_event') as mock_handle:
                    # When: 결제 이벤트 처리
                    result = webhook_service._process_payment_event('payment-123')
                    
                    # Then: 성공 처리가 호출되어야 함
                    assert result['status'] == 'ok'
                    assert result['message'] == 'Webhook processed successfully'
                    mock_handle.assert_called_once()
        
        def test_given_failed_event_when_process_then_handle_failure(
            self, webhook_service, mock_portone_client
        ):
            """시나리오: 결제 실패 이벤트 처리"""
            # Given: 결제 실패 정보
            mock_payment = Mock()
            mock_payment.customer = Mock(id='test-user-123')
            mock_payment.billing_key = 'test-billing-key'
            mock_payment.amount = Mock(total=10000)
            mock_payment.failureReason = 'Insufficient funds'
            type(mock_payment).__name__ = 'FailedPayment'
            
            mock_portone_client.get_payment.return_value = mock_payment
            
            with patch.object(db, 'get_billing_key_by_key', return_value={'user_id': 'test-user-123'}):
                with patch.object(webhook_service, '_handle_failed_event') as mock_handle:
                    # When: 결제 이벤트 처리
                    result = webhook_service._process_payment_event('payment-123')
                    
                    # Then: 실패 처리가 호출되어야 함
                    assert result['status'] == 'ok'
                    mock_handle.assert_called_once()
        
        def test_given_payment_not_found_when_process_then_return_not_found(
            self, webhook_service, mock_portone_client
        ):
            """시나리오: 결제 정보를 찾을 수 없음"""
            # Given: 결제 정보 없음
            mock_portone_client.get_payment.return_value = None
            
            # When: 결제 이벤트 처리
            result = webhook_service._process_payment_event('unknown-payment')
            
            # Then: Not found 응답
            assert result['status'] == 'ok'
            assert result['message'] == 'Payment not found'
    
    class TestHandlePaidEvent:
        """결제 성공 이벤트 처리 시나리오"""
        
        def test_given_recurring_payment_when_handle_paid_then_setup_next_payment(
            self, webhook_service, sample_subscription, sample_plan
        ):
            """시나리오: 정기 결제 성공 시 다음 결제 예약"""
            # Given: 정기 결제 정보
            payment_info = {
                'user_id': 'test-user-123',
                'amount': 10000,
                'billing_key': 'test-billing-key'
            }
            
            with patch.object(db, 'save_payment_record_safely'):
                with patch.object(db, 'handle_successful_payment_webhook'):
                    with patch.object(db, 'update_payment_schedule_status'):
                        with patch.object(webhook_service, '_setup_next_recurring_payment') as mock_setup:
                            # When: 정기 결제 성공 처리
                            webhook_service._handle_paid_event('recurring_payment_123', payment_info)
                            
                            # Then: 다음 결제가 예약되어야 함
                            mock_setup.assert_called_once_with(
                                'recurring_payment_123',
                                'test-user-123',
                                'test-billing-key'
                            )
        
        def test_given_trial_first_payment_when_handle_paid_then_update_schedule_status(
            self, webhook_service
        ):
            """시나리오: 트라이얼 첫 결제 성공"""
            # Given: 트라이얼 결제 정보
            payment_info = {
                'user_id': 'test-user-123',
                'amount': 10000,
                'billing_key': 'test-billing-key'
            }
            
            with patch.object(db, 'save_payment_record_safely'):
                with patch.object(db, 'handle_successful_payment_webhook'):
                    with patch.object(db, 'update_payment_schedule_status') as mock_update:
                        with patch.object(webhook_service, '_setup_next_recurring_payment'):
                            # When: 트라이얼 결제 성공 처리
                            webhook_service._handle_paid_event('trial_first_123', payment_info)
                            
                            # Then: 스케줄 상태가 완료로 업데이트되어야 함
                            mock_update.assert_called_once_with(
                                'trial_first_123',
                                'completed',
                                'PAYMENT_COMPLETED'
                            )