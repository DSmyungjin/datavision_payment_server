"""결제 서비스 BDD 스타일 테스트"""
import pytest
from unittest.mock import patch, Mock, MagicMock
from datetime import datetime, timedelta, timezone

import portone_server_sdk as portone
import database as db
from config import KST, DEFAULT_PAYMENT_HOUR, SUBSCRIPTION_CURRENCY


class TestPaymentService:
    """결제 서비스 비즈니스 로직 테스트"""
    
    class TestCreateScheduledPayment:
        """결제 예약 생성 시나리오"""
        
        def test_given_valid_billing_key_when_create_trial_payment_then_schedule_created(
            self, payment_service, mock_portone_client, sample_plan
        ):
            """시나리오: 유효한 빌링키로 트라이얼 결제 예약 생성"""
            # Given: 성공적인 PortOne 응답 설정
            mock_schedule = Mock()
            mock_schedule.id = "actual-schedule-123"
            mock_response = Mock()
            mock_response.schedule = mock_schedule
            
            mock_portone_client.payment_schedule.create_payment_schedule.return_value = mock_response
            
            with patch.object(db, 'start_trial', return_value={'id': 'sub-123'}):
                with patch.object(db, 'create_payment_schedule_record'):
                    # When: 트라이얼 결제 예약 생성
                    result = payment_service.create_trial_payment(
                        billing_key='test-billing-key',
                        user_id='test-user-123',
                        trial_days=7,
                        plan=sample_plan,
                        billing_key_id='bk-123'
                    )
                    
                    # Then: 예약이 성공적으로 생성되어야 함
                    assert result['success'] is True
                    assert 'schedule_id' in result
                    assert result['actual_schedule_id'] == 'actual-schedule-123'
                    assert '무료 체험' in result['message']
                    
                    # PortOne API가 호출되어야 함
                    mock_portone_client.payment_schedule.create_payment_schedule.assert_called_once()
        
        def test_given_active_subscription_when_create_recurring_payment_then_schedule_created(
            self, payment_service, mock_portone_client, sample_plan, sample_subscription
        ):
            """시나리오: 활성 구독에 대한 정기 결제 예약 생성"""
            # Given: 활성 구독과 성공적인 PortOne 응답
            mock_response = Mock()
            mock_response.schedule = {'id': 'actual-schedule-456'}
            mock_portone_client.payment_schedule.create_payment_schedule.return_value = mock_response
            
            with patch.object(db, 'get_user_subscription', return_value=sample_subscription):
                with patch.object(db, 'save_payment_schedule'):
                    with patch.object(db, 'create_payment_schedule_record'):
                        # When: 정기 결제 예약 생성
                        result = payment_service.create_recurring_payment(
                            billing_key='test-billing-key',
                            user_id='test-user-123',
                            days_offset=30,
                            plan=sample_plan
                        )
                        
                        # Then: 예약이 성공적으로 생성되어야 함
                        assert result['success'] is True
                        assert '정기 결제가 예약' in result['message']
    
    class TestProcessImmediatePayment:
        """즉시 결제 처리 시나리오"""
        
        def test_given_valid_billing_key_when_process_immediate_payment_then_payment_success(
            self, payment_service, mock_portone_client, sample_plan, sample_user
        ):
            """시나리오: 유효한 빌링키로 즉시 결제 성공"""
            # Given: 성공적인 결제 응답
            mock_payment_response = Mock()
            mock_portone_client.pay_with_billing_key.return_value = mock_payment_response
            
            with patch.object(db, 'save_payment_record_safely'):
                # When: 즉시 결제 처리
                result = payment_service.process_immediate_payment(
                    user_id=sample_user['id'],
                    billing_key='test-billing-key',
                    plan=sample_plan,
                    user_info=sample_user
                )
                
                # Then: 결제가 성공해야 함
                assert result['success'] is True
                assert 'payment_id' in result
                assert result['payment_id'].startswith('payment_')
                
                # PortOne API가 올바른 파라미터로 호출되어야 함
                mock_portone_client.pay_with_billing_key.assert_called_once()
                call_args = mock_portone_client.pay_with_billing_key.call_args[1]
                assert call_args['billing_key'] == 'test-billing-key'
                assert call_args['order_name'] == sample_plan['name']
        
        def test_given_payment_failure_when_process_immediate_payment_then_record_failure(
            self, payment_service, mock_portone_client, sample_plan, sample_user
        ):
            """시나리오: 즉시 결제 실패"""
            # Given: 결제 실패 예외
            mock_portone_client.pay_with_billing_key.side_effect = Exception("Payment failed")
            
            with patch.object(db, 'save_payment_record_safely') as mock_save:
                # When/Then: 예외가 발생하고 실패가 기록되어야 함
                with pytest.raises(Exception, match="Payment failed"):
                    payment_service.process_immediate_payment(
                        user_id=sample_user['id'],
                        billing_key='test-billing-key',
                        plan=sample_plan,
                        user_info=sample_user
                    )
                
                # 실패 상태로 저장되어야 함
                mock_save.assert_called()
                save_args = mock_save.call_args[1]
                assert save_args['status'] == 'FAILED'
    
    class TestCancelPaymentSchedule:
        """결제 예약 취소 시나리오"""
        
        def test_given_valid_schedule_id_when_cancel_then_success(
            self, payment_service, mock_portone_client
        ):
            """시나리오: 유효한 스케줄 ID로 취소 성공"""
            # Given: 성공적인 취소 응답
            mock_portone_client.payment_schedule.revoke_payment_schedules.return_value = None
            
            # When: 결제 예약 취소
            result = payment_service.cancel_payment_schedule('schedule-123')
            
            # Then: 취소가 성공해야 함
            assert result['success'] is True
            assert '성공적으로 처리' in result['message']
            assert result['revoked_schedule_id'] == 'schedule-123'
            
            # PortOne API가 호출되어야 함
            mock_portone_client.payment_schedule.revoke_payment_schedules.assert_called_once_with(
                schedule_ids=['schedule-123']
            )
        
        def test_given_api_error_when_cancel_then_return_failure(
            self, payment_service, mock_portone_client
        ):
            """시나리오: API 오류로 취소 실패"""
            # Given: API 오류
            mock_portone_client.payment_schedule.revoke_payment_schedules.side_effect = Exception("API Error")
            
            # When: 결제 예약 취소
            result = payment_service.cancel_payment_schedule('schedule-123')
            
            # Then: 실패 결과가 반환되어야 함
            assert result['success'] is False
            assert 'API Error' in result['message']
            assert result['error_type'] == 'Exception'
    
    class TestGetPaymentInfo:
        """결제 정보 조회 시나리오"""
        
        def test_given_valid_payment_id_when_get_info_then_return_complete_info(
            self, payment_service, mock_portone_client
        ):
            """시나리오: 유효한 결제 ID로 정보 조회"""
            # Given: PortOne 결제 정보
            mock_payment = Mock()
            mock_payment.customer = Mock(id='test-user-123')
            mock_payment.billing_key = 'test-billing-key'
            mock_payment.amount = Mock(total=10000)
            
            mock_portone_client.get_payment.return_value = mock_payment
            
            with patch.object(db, 'get_payment_by_id', return_value={'amount': 10000}):
                # When: 결제 정보 조회
                result = payment_service.get_payment_info('payment-123')
                
                # Then: 완전한 정보가 반환되어야 함
                assert result is not None
                assert result['user_id'] == 'test-user-123'
                assert result['billing_key'] == 'test-billing-key'
                assert result['amount'] == 10000
        
        def test_given_api_error_when_get_info_then_return_none(
            self, payment_service, mock_portone_client
        ):
            """시나리오: API 오류로 조회 실패"""
            # Given: API 오류
            mock_portone_client.get_payment.side_effect = Exception("Not found")
            
            # When: 결제 정보 조회
            result = payment_service.get_payment_info('invalid-payment-id')
            
            # Then: None이 반환되어야 함
            assert result is None