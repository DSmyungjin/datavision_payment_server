"""
데이터베이스 함수들에 대한 단위 테스트 및 통합 테스트
"""

import pytest
import os
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime, timedelta
from database import (
    check_user_trial_history,
    mark_user_trial_used,
    get_user_payment_history,
    save_trial_schedule_to_db,
    save_recurring_schedule_to_db,
    update_schedule_status,
    get_active_schedules_by_user,
    create_subscription,
    get_user_subscription_info,
    update_subscription_status,
    save_payment_record,
    update_payment_status,
    handle_successful_payment_webhook,
    handle_failed_payment_webhook,
    get_payment_by_id,
    get_subscription_by_schedule_id,
    ensure_default_plan_exists
)

# 테스트용 더미 데이터
TEST_USER_ID = "550e8400-e29b-41d4-a716-446655440000"
TEST_SCHEDULE_ID = "test-schedule-456"
TEST_PAYMENT_ID = "test-payment-789"
TEST_BILLING_KEY = "test-billing-key-abc"

@pytest.fixture
def mock_admin_supabase():
    """admin_supabase 클라이언트 모킹 - database.py에서 실제 사용하는 클라이언트"""
    with patch('database.admin_supabase') as mock_client:
        # 기본 응답 설정
        mock_response = Mock()
        mock_response.data = []
        
        # 체인 메서드들 설정
        mock_table = Mock()
        mock_select = Mock()
        mock_eq = Mock()
        mock_in = Mock()
        mock_not = Mock()
        mock_is = Mock()
        mock_insert = Mock()
        mock_update = Mock()
        mock_execute = Mock()
        
        # 체인 연결 - 모든 가능한 조합
        mock_table.select.return_value = mock_select
        mock_select.eq.return_value = mock_eq
        mock_eq.eq.return_value = mock_eq
        mock_eq.in_.return_value = mock_in
        mock_in.not_.return_value = mock_not
        mock_not.is_.return_value = mock_is
        mock_eq.execute.return_value = mock_response
        mock_in.execute.return_value = mock_response
        mock_is.execute.return_value = mock_response
        mock_select.execute.return_value = mock_response
        
        mock_table.insert.return_value = mock_insert
        mock_insert.execute.return_value = mock_response
        
        mock_table.update.return_value = mock_update
        mock_update.eq.return_value = mock_eq
        mock_eq.execute.return_value = mock_response
        
        mock_client.table.return_value = mock_table
        yield mock_client

# =============================================================================
# 사용자 트라이얼 이력 관리 테스트
# =============================================================================

class TestTrialHistory:
    
    def test_check_user_trial_history_new_user(self, mock_admin_supabase):
        """신규 사용자 트라이얼 이력 확인 테스트"""
        # Given: 빈 응답 (신규 사용자)
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = []
        
        # When
        result = check_user_trial_history(TEST_USER_ID)
        
        # Then
        assert result == False
        mock_admin_supabase.table.assert_called_with('subscriptions')
    
    def test_check_user_trial_history_existing_user(self, mock_admin_supabase):
        """기존 사용자 트라이얼 이력 확인 테스트"""
        # Given: 기존 구독 데이터
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = [
            {'id': 1, 'user_id': TEST_USER_ID}
        ]
        
        # When
        result = check_user_trial_history(TEST_USER_ID)
        
        # Then
        assert result == True
    
    @patch('database.start_trial')
    def test_mark_user_trial_used_success(self, mock_start_trial, mock_admin_supabase):
        """트라이얼 사용 이력 기록 성공 테스트"""
        # Given: start_trial 함수가 성공적으로 실행
        mock_subscription = {'id': 1, 'user_id': TEST_USER_ID, 'status': 'pending'}
        mock_start_trial.return_value = mock_subscription
        
        # When
        result = mark_user_trial_used(TEST_USER_ID, TEST_SCHEDULE_ID)
        
        # Then
        assert result == True
        # mark_user_trial_used는 내부적으로 start_trial을 호출
        mock_start_trial.assert_called_once()
    
    def test_get_user_payment_history_empty(self, mock_admin_supabase):
        """빈 결제 히스토리 조회 테스트"""
        # Given: 모든 쿼리가 빈 결과 반환
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = []
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        
        # When
        result = get_user_payment_history(TEST_USER_ID)
        
        # Then
        assert result['has_used_trial'] == False
        assert result['payment_count'] == 0
        assert result['active_subscriptions'] == []
        assert result['last_payment_date'] is None
        assert result['failed_payment_count'] == 0

# =============================================================================
# 결제 스케줄 관리 테스트
# =============================================================================

class TestScheduleManagement:
    
    @patch('database.save_payment_schedule')
    def test_save_trial_schedule_new_subscription(self, mock_save_schedule, mock_admin_supabase):
        """새 트라이얼 스케줄 저장 테스트"""
        # Given: save_payment_schedule 함수가 성공
        mock_save_schedule.return_value = True
        
        schedule_time = datetime.now().isoformat() + 'Z'
        
        # When
        result = save_trial_schedule_to_db(TEST_USER_ID, TEST_SCHEDULE_ID, schedule_time, 14)
        
        # Then
        assert result == True
        mock_save_schedule.assert_called_once()
    
    @patch('database.save_payment_schedule')
    def test_save_recurring_schedule_existing_subscription(self, mock_save_schedule, mock_admin_supabase):
        """기존 구독에 정기 결제 스케줄 저장 테스트"""
        # Given: save_payment_schedule 함수가 성공
        mock_save_schedule.return_value = True
        
        schedule_time = datetime.now().isoformat() + 'Z'
        
        # When
        result = save_recurring_schedule_to_db(TEST_USER_ID, TEST_SCHEDULE_ID, schedule_time)
        
        # Then
        assert result == True
        mock_save_schedule.assert_called_once()
    
    def test_update_schedule_status_completed(self, mock_admin_supabase):
        """완료된 스케줄 상태 업데이트 테스트"""
        # Given: 스케줄에 해당하는 구독 존재
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {'id': 1, 'user_id': TEST_USER_ID, 'pg_schedule_id': TEST_SCHEDULE_ID}
        ]
        mock_admin_supabase.table.return_value.update.return_value.eq.return_value.execute.return_value.data = [{'id': 1}]
        
        # When
        result = update_schedule_status(TEST_SCHEDULE_ID, "COMPLETED")
        
        # Then
        assert result == True
    
    @patch('database.get_active_schedules')
    def test_get_active_schedules_by_user(self, mock_get_schedules, mock_admin_supabase):
        """사용자 활성 스케줄 조회 테스트"""
        # Given: get_active_schedules 함수가 데이터 반환
        mock_data = [
            {
                'id': 1,
                'user_id': TEST_USER_ID,
                'pg_schedule_id': TEST_SCHEDULE_ID,
                'next_billing_date': '2024-01-01',
                'status': 'active',
                'plan_id': 1
            }
        ]
        mock_get_schedules.return_value = mock_data
        
        # When
        result = get_active_schedules_by_user(TEST_USER_ID)
        
        # Then
        assert len(result) == 1
        assert result[0]['pg_schedule_id'] == TEST_SCHEDULE_ID

# =============================================================================
# 구독 정보 관리 테스트
# =============================================================================

class TestSubscriptionManagement:
    
    @patch('database.ensure_user_exists')
    def test_create_subscription_success(self, mock_ensure_user, mock_admin_supabase):
        """구독 생성 성공 테스트"""
        # Given: 사용자 존재 확인 성공
        mock_ensure_user.return_value = True
        
        # 기존 구독 체크를 위한 체인 설정 - 빈 결과 반환
        mock_select_chain = Mock()
        mock_eq_chain = Mock()
        mock_in_chain = Mock()
        mock_execute_response = Mock()
        mock_execute_response.data = []  # 기존 구독 없음
        
        mock_select_chain.eq.return_value = mock_eq_chain
        mock_eq_chain.in_.return_value = mock_in_chain
        mock_in_chain.execute.return_value = mock_execute_response
        
        # 구독 생성을 위한 체인 설정
        mock_insert_chain = Mock()
        subscription_data = {
            'id': 1, 
            'user_id': TEST_USER_ID, 
            'started_at': datetime.now().isoformat(), 
            'status': 'active',
            'next_billing_date': (datetime.now() + timedelta(days=30)).date().isoformat()
        }
        mock_insert_response = Mock()
        mock_insert_response.data = [subscription_data]
        mock_insert_chain.execute.return_value = mock_insert_response
        
        # table 메서드 호출에 따라 다른 체인 반환
        def table_side_effect(table_name):
            mock_table = Mock()
            if table_name == 'subscriptions':
                mock_table.select.return_value = mock_select_chain
                mock_table.insert.return_value = mock_insert_chain
            return mock_table
        
        mock_admin_supabase.table.side_effect = table_side_effect
        
        # When
        next_billing_date = (datetime.now() + timedelta(days=30)).date().isoformat()
        result = create_subscription(
            user_id=TEST_USER_ID,
            next_billing_date=next_billing_date,
            plan_id=1,
            status='active',
            billing_key_id=1
        )
        
        # Then
        assert result is not None
        assert result['user_id'] == TEST_USER_ID
        assert result['status'] == 'active'
    
    @patch('database.get_user_subscription')
    def test_get_user_subscription_info_found(self, mock_get_subscription, mock_admin_supabase):
        """구독 정보 조회 성공 테스트"""
        # Given: get_user_subscription 함수가 데이터 반환
        mock_subscription_data = {
            'id': 1,
            'user_id': TEST_USER_ID,
            'status': 'active',
            'next_billing_date': '2024-01-01',
            'started_at': '2023-12-01T00:00:00',
            'pg_schedule_id': TEST_SCHEDULE_ID,
            'plans': {'id': 1, 'name': 'Monthly Plan'},
            'billing_keys': {'id': 1, 'billing_key': TEST_BILLING_KEY}
        }
        
        mock_get_subscription.return_value = mock_subscription_data
        
        # When
        result = get_user_subscription_info(TEST_USER_ID)
        
        # Then
        assert result is not None
        assert result['user_id'] == TEST_USER_ID
        assert result['status'] == 'active'
        assert result['subscription_id'] == 1
    
    @patch('database.update_subscription')
    def test_update_subscription_status_success(self, mock_update_sub, mock_admin_supabase):
        """구독 상태 업데이트 성공 테스트"""
        # Given: update_subscription 함수가 성공
        mock_update_sub.return_value = True
        
        # When
        result = update_subscription_status(TEST_USER_ID, "canceled")
        
        # Then
        assert result == True
        mock_update_sub.assert_called_once()

# =============================================================================
# 결제 이력 관리 테스트
# =============================================================================

class TestPaymentManagement:
    
    @patch('database.ensure_user_exists')
    def test_save_payment_record_success(self, mock_ensure_user, mock_admin_supabase):
        """결제 기록 저장 성공 테스트"""
        # Given: 사용자 존재 확인 성공
        mock_ensure_user.return_value = True
        
        # 구독 조회 성공
        subscription_response = Mock()
        subscription_response.data = [{'id': 1}]
        
        payment_response = Mock()
        payment_response.data = [{'id': 1, 'pg_payment_id': TEST_PAYMENT_ID}]
        
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value = subscription_response
        mock_admin_supabase.table.return_value.insert.return_value.execute.return_value = payment_response
        
        # When
        result = save_payment_record(TEST_PAYMENT_ID, TEST_USER_ID, 8900, "PAID")
        
        # Then
        assert result == True
    
    def test_update_payment_status_success(self, mock_admin_supabase):
        """결제 상태 업데이트 성공 테스트"""
        # Given
        mock_admin_supabase.table.return_value.update.return_value.eq.return_value.execute.return_value.data = [{'id': 1}]
        
        # When
        result = update_payment_status(TEST_PAYMENT_ID, "PAID")
        
        # Then
        assert result == True

# =============================================================================
# 웹훅 처리 테스트
# =============================================================================

class TestWebhookHandlers:
    
    @patch('database.handle_payment_success')
    def test_handle_successful_payment_webhook(self, mock_handle_success):
        """결제 성공 웹훅 처리 테스트"""
        # Given: handle_payment_success 함수가 성공
        mock_handle_success.return_value = True
        
        # When
        result = handle_successful_payment_webhook(TEST_PAYMENT_ID, TEST_USER_ID, 8900)
        
        # Then
        assert result == True
        mock_handle_success.assert_called_once_with(TEST_PAYMENT_ID, TEST_USER_ID, 8900)
    
    @patch('database.handle_payment_failure')
    def test_handle_failed_payment_webhook(self, mock_handle_failure):
        """결제 실패 웹훅 처리 테스트"""
        # Given: handle_payment_failure 함수가 성공
        mock_handle_failure.return_value = True
        failure_reason = "카드 한도 초과"
        
        # When
        result = handle_failed_payment_webhook(TEST_PAYMENT_ID, TEST_USER_ID, failure_reason)
        
        # Then
        assert result == True
        mock_handle_failure.assert_called_once_with(TEST_PAYMENT_ID, TEST_USER_ID, failure_reason)

# =============================================================================
# 헬퍼 함수 테스트
# =============================================================================

class TestHelperFunctions:
    
    def test_get_payment_by_id_found(self, mock_admin_supabase):
        """결제 정보 조회 성공 테스트"""
        # Given
        mock_data = [{'id': 1, 'pg_payment_id': TEST_PAYMENT_ID, 'amount': 89}]
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = mock_data
        
        # When
        result = get_payment_by_id(TEST_PAYMENT_ID)
        
        # Then
        assert result is not None
        assert result['pg_payment_id'] == TEST_PAYMENT_ID
    
    def test_get_subscription_by_schedule_id_found(self, mock_admin_supabase):
        """스케줄 ID로 구독 조회 성공 테스트"""
        # Given
        mock_data = [{'id': 1, 'pg_schedule_id': TEST_SCHEDULE_ID, 'user_id': TEST_USER_ID}]
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = mock_data
        
        # When
        result = get_subscription_by_schedule_id(TEST_SCHEDULE_ID)
        
        # Then
        assert result is not None
        assert result['pg_schedule_id'] == TEST_SCHEDULE_ID
    
    def test_ensure_default_plan_exists_creates_plan(self, mock_admin_supabase):
        """기본 플랜 생성 테스트"""
        # Given: 기본 플랜이 존재하지 않음
        select_response = Mock()
        select_response.data = []
        
        insert_response = Mock()
        insert_response.data = [{'id': 1, 'name': 'Monthly Plan'}]
        
        mock_admin_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = select_response
        mock_admin_supabase.table.return_value.insert.return_value.execute.return_value = insert_response
        
        # When
        result = ensure_default_plan_exists()
        
        # Then
        assert result == True

# =============================================================================
# 에러 처리 테스트
# =============================================================================

class TestErrorHandling:
    
    def test_check_user_trial_history_exception_handling(self, mock_admin_supabase):
        """트라이얼 이력 확인 예외 처리 테스트"""
        # Given: 예외 발생
        mock_admin_supabase.table.side_effect = Exception("DB 연결 실패")
        
        # When
        result = check_user_trial_history(TEST_USER_ID)
        
        # Then
        assert result == False  # 예외 시 신규 사용자로 처리
    
    @patch('database.ensure_user_exists')
    def test_save_payment_record_exception_handling(self, mock_ensure_user, mock_admin_supabase):
        """결제 기록 저장 예외 처리 테스트"""
        # Given: ensure_user_exists는 성공하지만 나머지에서 예외 발생
        mock_ensure_user.return_value = True
        mock_admin_supabase.table.side_effect = Exception("DB 오류")
        
        # When
        result = save_payment_record(TEST_PAYMENT_ID, TEST_USER_ID, 8900, "PAID")
        
        # Then
        assert result == False

# =============================================================================
# 통합 테스트
# =============================================================================

class TestIntegration:
    """실제 데이터베이스 연동 테스트 (선택적)"""
    
    @pytest.mark.integration
    @pytest.mark.skipif(not os.getenv("RUN_INTEGRATION_TESTS"), reason="통합 테스트 비활성화")
    def test_full_subscription_flow(self):
        """전체 구독 플로우 통합 테스트"""
        # 이 테스트는 실제 Supabase 연결이 필요합니다
        # 테스트용 사용자 ID 생성
        test_user = f"integration-test-{datetime.now().timestamp()}"
        
        try:
            # 1. 신규 사용자 확인
            assert check_user_trial_history(test_user) == False
            
            # 2. 트라이얼 이력 기록
            assert mark_user_trial_used(test_user, f"schedule-{test_user}")
            
            # 3. 구독 정보 생성
            subscription = create_subscription(test_user, f"billing-{test_user}")
            assert subscription['user_id'] == test_user
            
            # 4. 구독 정보 조회
            sub_info = get_user_subscription_info(test_user)
            assert sub_info is not None
            
        finally:
            # 테스트 데이터 정리 (실제 환경에서는 주의 필요)
            pass

if __name__ == "__main__":
    # 테스트 실행 명령어
    print("테스트 실행 방법:")
    print("1. 단위 테스트만: pytest test_database.py -v")
    print("2. 통합 테스트 포함: RUN_INTEGRATION_TESTS=1 pytest test_database.py -v")
    print("3. 특정 클래스만: pytest test_database.py::TestTrialHistory -v")
    print("4. 커버리지 포함: pytest test_database.py --cov=database --cov-report=html") 