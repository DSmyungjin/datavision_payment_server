"""구독 서비스 BDD 스타일 테스트"""
import pytest
from unittest.mock import patch, Mock
from datetime import datetime, timedelta, timezone

import database as db
from config import KST


class TestSubscriptionService:
    """구독 서비스 비즈니스 로직 테스트"""
    
    class TestProcessBillingKeyPayment:
        """빌링키 결제 처리 시나리오"""
        
        def test_given_new_user_with_trial_plan_when_process_payment_then_start_trial(
            self, subscription_service, sample_user, sample_plan
        ):
            """시나리오: 신규 사용자가 트라이얼이 있는 플랜을 선택했을 때"""
            # Given: 신규 사용자와 트라이얼이 있는 플랜
            with patch.object(db, 'get_plan_by_id', return_value=sample_plan):
                with patch.object(db, 'get_user_active_entitlement', return_value=None):
                    with patch.object(db, 'get_user_subscription_status', return_value=None):
                        with patch.object(db, 'save_billing_key', return_value='bk-123'):
                            with patch.object(subscription_service.payment_service, 'create_trial_payment') as mock_create_trial:
                                mock_create_trial.return_value = {
                                    "success": True,
                                    "schedule_id": "trial_first_123",
                                    "schedule_time": "2024-01-08T10:00:00Z",
                                    "subscription_id": "sub-123"
                                }
                                
                                # When: 빌링키 결제 처리
                                result = subscription_service.process_billing_key_payment(
                                    user_id=sample_user['id'],
                                    billing_key='test-billing-key',
                                    plan_id=sample_plan['id'],
                                    user_info=sample_user
                                )
                                
                                # Then: 트라이얼이 시작되어야 함
                                assert result['success'] is True
                                assert result['type'] == 'trial'
                                assert result['trial_days'] == 7
                                assert '무료 체험' in result['message']
                                mock_create_trial.assert_called_once()
        
        def test_given_existing_user_without_subscription_when_process_payment_then_immediate_payment(
            self, subscription_service, sample_user, sample_plan
        ):
            """시나리오: 기존 사용자가 구독이 없을 때 결제 처리"""
            # Given: 트라이얼을 사용한 적 있는 사용자
            with patch.object(db, 'get_plan_by_id', return_value=sample_plan):
                with patch.object(db, 'get_user_active_entitlement', return_value=None):
                    with patch.object(db, 'get_user_subscription_status', return_value={"status": "canceled"}):
                        with patch.object(subscription_service, '_handle_existing_user_payment') as mock_handle:
                            mock_handle.return_value = {
                                "success": True,
                                "type": "immediate_with_recurring",
                                "payment_id": "payment_123"
                            }
                            
                            # When: 빌링키 결제 처리
                            result = subscription_service.process_billing_key_payment(
                                user_id=sample_user['id'],
                                billing_key='test-billing-key',
                                plan_id=sample_plan['id'],
                                user_info=sample_user
                            )
                            
                            # Then: 즉시 결제가 진행되어야 함
                            assert result['success'] is True
                            assert result['type'] == 'immediate_with_recurring'
                            mock_handle.assert_called_once()
        
        def test_given_active_subscription_when_process_payment_then_update_billing_key_only(
            self, subscription_service, sample_user, sample_plan, sample_subscription
        ):
            """시나리오: 활성 구독이 있는 사용자가 빌링키만 변경할 때"""
            # Given: 활성 구독과 권한이 있는 사용자
            entitlement = {"subscription_id": "sub-123", "expires_at": "2024-02-01T00:00:00Z"}
            
            with patch.object(db, 'get_plan_by_id', return_value=sample_plan):
                with patch.object(db, 'get_user_active_entitlement', return_value=entitlement):
                    with patch.object(db, 'get_user_subscription', return_value=sample_subscription):
                        with patch.object(subscription_service, '_handle_active_user_update_billing_key') as mock_update:
                            mock_update.return_value = {
                                "success": True,
                                "type": "update_billing_key_only",
                                "message": "빌링키가 업데이트되었습니다."
                            }
                            
                            # When: 빌링키 결제 처리
                            result = subscription_service.process_billing_key_payment(
                                user_id=sample_user['id'],
                                billing_key='new-billing-key',
                                plan_id=sample_plan['id'],
                                user_info=sample_user
                            )
                            
                            # Then: 빌링키만 업데이트되어야 함
                            assert result['success'] is True
                            assert result['type'] == 'update_billing_key_only'
                            mock_update.assert_called_once()
    
    class TestCancelSubscription:
        """구독 취소 시나리오"""
        
        def test_given_active_subscription_when_cancel_then_status_changed_to_canceled(
            self, subscription_service, sample_subscription
        ):
            """시나리오: 활성 구독을 취소할 때"""
            # Given: 활성 구독
            with patch.object(db, 'get_user_subscription', return_value=sample_subscription):
                with patch.object(db, 'log_subscription_history') as mock_log:
                    with patch.object(db, 'update_subscription') as mock_update:
                        with patch.object(subscription_service, '_cancel_subscription_schedules'):
                            # When: 구독 취소
                            result = subscription_service.cancel_subscription('test-user-123')
                            
                            # Then: 구독이 취소 상태로 변경되어야 함
                            assert result['success'] is True
                            assert '성공적으로 취소' in result['message']
                            
                            # 히스토리가 기록되어야 함
                            mock_log.assert_called_once()
                            log_args = mock_log.call_args[1]
                            assert log_args['new_status'] == 'canceled'
                            assert log_args['reason'] == 'USER_CANCELLED'
                            
                            # 구독 상태가 업데이트되어야 함
                            mock_update.assert_called_once()
                            update_args = mock_update.call_args[1]
                            assert update_args['status'] == 'canceled'
                            assert 'canceled_at' in update_args
        
        def test_given_no_active_subscription_when_cancel_then_raise_error(
            self, subscription_service
        ):
            """시나리오: 활성 구독이 없을 때 취소 시도"""
            # Given: 활성 구독이 없음
            with patch.object(db, 'get_user_subscription', return_value=None):
                # When/Then: 에러가 발생해야 함
                with pytest.raises(ValueError, match="취소할 활성 구독이 없습니다"):
                    subscription_service.cancel_subscription('test-user-123')
    
    class TestResumeSubscription:
        """구독 재개 시나리오"""
        
        def test_given_canceled_subscription_when_resume_then_reactivate_with_new_schedule(
            self, subscription_service, sample_subscription, sample_billing_key
        ):
            """시나리오: 취소된 구독을 재개할 때"""
            # Given: 취소된 구독과 유효한 빌링키
            canceled_subscription = {**sample_subscription, "status": "canceled"}
            
            with patch.object(db, 'get_user_subscription_status', return_value=canceled_subscription):
                with patch.object(db, 'get_billing_key_for_user', return_value=sample_billing_key):
                    with patch.object(subscription_service.payment_service, 'create_scheduled_payment') as mock_create:
                        mock_create.return_value = {
                            "success": True,
                            "payment_id": "recurring_123",
                            "schedule_id": "schedule_123"
                        }
                        
                        with patch.object(db, 'update_subscription', return_value=True):
                            with patch.object(db, 'log_subscription_history'):
                                # When: 구독 재개
                                result = subscription_service.resume_subscription('test-user-123')
                                
                                # Then: 구독이 활성화되고 새 결제가 예약되어야 함
                                assert result['success'] is True
                                assert '성공적으로 재개' in result['message']
                                assert 'next_billing_date' in result
                                mock_create.assert_called_once()
        
        def test_given_no_billing_key_when_resume_then_raise_error(
            self, subscription_service, sample_subscription
        ):
            """시나리오: 빌링키가 없을 때 구독 재개 시도"""
            # Given: 취소된 구독이지만 빌링키가 없음
            canceled_subscription = {**sample_subscription, "status": "canceled"}
            
            with patch.object(db, 'get_user_subscription_status', return_value=canceled_subscription):
                with patch.object(db, 'get_billing_key_for_user', return_value=None):
                    # When/Then: 에러가 발생해야 함
                    with pytest.raises(ValueError, match="유효한 결제 수단이 필요합니다"):
                        subscription_service.resume_subscription('test-user-123')
    
    class TestGetSubscriptionStatus:
        """구독 상태 조회 시나리오"""
        
        def test_given_subscription_with_billing_key_when_get_status_then_return_full_info(
            self, subscription_service, sample_subscription
        ):
            """시나리오: 빌링키가 있는 구독 상태 조회"""
            # Given: 구독과 빌링키 정보
            subscription_with_billing = {
                **sample_subscription,
                "billing_keys": {"deleted_at": None}
            }
            
            with patch.object(db, 'get_user_subscription_status', return_value=subscription_with_billing):
                # When: 구독 상태 조회
                result = subscription_service.get_subscription_status('test-user-123')
                
                # Then: 전체 정보가 반환되어야 함
                assert result['status'] == 'active'
                assert result['has_billing_key'] is True
                assert result['plan_name'] == 'Standard Plan'
                assert result['price'] == 10000
        
        def test_given_no_subscription_when_get_status_then_return_none(
            self, subscription_service
        ):
            """시나리오: 구독이 없을 때 상태 조회"""
            # Given: 구독이 없음
            with patch.object(db, 'get_user_subscription_status', return_value=None):
                # When: 구독 상태 조회
                result = subscription_service.get_subscription_status('test-user-123')
                
                # Then: None이 반환되어야 함
                assert result is None