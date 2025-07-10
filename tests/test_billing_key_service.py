"""빌링키 서비스 BDD 스타일 테스트"""
import pytest
from unittest.mock import patch, Mock

import database as db


class TestBillingKeyService:
    """빌링키 서비스 비즈니스 로직 테스트"""
    
    class TestDeleteBillingKey:
        """빌링키 삭제 시나리오"""
        
        def test_given_no_active_subscription_when_delete_then_success(
            self, billing_key_service, mock_portone_client, sample_billing_key
        ):
            """시나리오: 활성 구독이 없을 때 빌링키 삭제"""
            # Given: 비활성 구독과 유효한 빌링키
            with patch.object(db, 'get_user_subscription_status', return_value={'status': 'canceled'}):
                with patch.object(db, 'get_schedule_ids_for_cleanup', return_value=[]):
                    with patch.object(db, 'get_billing_key_for_user', return_value=sample_billing_key):
                        with patch.object(db, 'mark_billing_key_deleted'):
                            # Mock PortOne 응답
                            mock_response = Mock()
                            mock_response.deleted_at = '2024-01-01T00:00:00Z'
                            mock_portone_client.billing_key.delete_billing_key.return_value = mock_response
                            
                            # When: 빌링키 삭제
                            result = billing_key_service.delete_billing_key('bk-123', 'test-user-123')
                            
                            # Then: 삭제가 성공해야 함
                            assert result['success'] is True
                            assert result['billing_key_id'] == 'bk-123'
                            assert '성공적으로 삭제' in result['message']
                            
                            # PortOne API와 DB가 호출되어야 함
                            mock_portone_client.billing_key.delete_billing_key.assert_called_once()
                            db.mark_billing_key_deleted.assert_called_once_with('bk-123')
        
        def test_given_active_subscription_when_delete_then_raise_error(
            self, billing_key_service
        ):
            """시나리오: 활성 구독이 있을 때 빌링키 삭제 시도"""
            # Given: 활성 구독
            with patch.object(db, 'get_user_subscription_status', return_value={'status': 'active'}):
                # When/Then: 에러가 발생해야 함
                with pytest.raises(ValueError, match="구독이 활성 상태"):
                    billing_key_service.delete_billing_key('bk-123', 'test-user-123')
        
        def test_given_active_schedules_when_delete_then_cleanup_schedules_first(
            self, billing_key_service, mock_portone_client, sample_billing_key
        ):
            """시나리오: 활성 스케줄이 있을 때 빌링키 삭제"""
            # Given: 비활성 구독과 활성 스케줄
            active_schedules = ['schedule-1', 'schedule-2']
            
            with patch.object(db, 'get_user_subscription_status', return_value={'status': 'canceled'}):
                with patch.object(db, 'get_schedule_ids_for_cleanup', return_value=active_schedules):
                    with patch.object(db, 'update_payment_schedule_status') as mock_update_status:
                        with patch.object(db, 'get_billing_key_for_user', return_value=sample_billing_key):
                            with patch.object(db, 'mark_billing_key_deleted'):
                                # Mock PortOne 응답
                                mock_response = Mock()
                                mock_response.deleted_at = '2024-01-01T00:00:00Z'
                                mock_portone_client.billing_key.delete_billing_key.return_value = mock_response
                                mock_portone_client.payment_schedule.revoke_payment_schedules.return_value = None
                                
                                # When: 빌링키 삭제
                                result = billing_key_service.delete_billing_key('bk-123', 'test-user-123')
                                
                                # Then: 스케줄이 정리되고 빌링키가 삭제되어야 함
                                assert result['success'] is True
                                
                                # 각 스케줄이 취소 상태로 업데이트되어야 함
                                assert mock_update_status.call_count == 2
                                mock_update_status.assert_any_call('schedule-1', 'canceled', 'BILLING_KEY_DELETED')
                                mock_update_status.assert_any_call('schedule-2', 'canceled', 'BILLING_KEY_DELETED')
        
        def test_given_billing_key_not_owned_by_user_when_delete_then_raise_error(
            self, billing_key_service
        ):
            """시나리오: 다른 사용자의 빌링키 삭제 시도"""
            # Given: 빌링키가 사용자 소유가 아님
            with patch.object(db, 'get_user_subscription_status', return_value={'status': 'canceled'}):
                with patch.object(db, 'get_schedule_ids_for_cleanup', return_value=[]):
                    with patch.object(db, 'get_billing_key_for_user', return_value=None):
                        # When/Then: 에러가 발생해야 함
                        with pytest.raises(ValueError, match="빌링키를 찾을 수 없거나"):
                            billing_key_service.delete_billing_key('bk-123', 'test-user-123')
    
    class TestSaveBillingKey:
        """빌링키 저장 시나리오"""
        
        def test_given_valid_billing_key_when_save_then_return_id(
            self, billing_key_service
        ):
            """시나리오: 유효한 빌링키 저장"""
            # Given: DB 저장 성공
            with patch.object(db, 'save_billing_key', return_value='bk-new-123'):
                # When: 빌링키 저장
                result = billing_key_service.save_billing_key('test-user-123', 'new-billing-key')
                
                # Then: ID가 반환되어야 함
                assert result == 'bk-new-123'
        
        def test_given_save_failure_when_save_then_raise_error(
            self, billing_key_service
        ):
            """시나리오: 빌링키 저장 실패"""
            # Given: DB 저장 실패
            with patch.object(db, 'save_billing_key', return_value=None):
                # When/Then: 에러가 발생해야 함
                with pytest.raises(ValueError, match="빌링키 저장에 실패"):
                    billing_key_service.save_billing_key('test-user-123', 'new-billing-key')
    
    class TestGetBillingKeyInfo:
        """빌링키 정보 조회 시나리오"""
        
        def test_given_valid_id_when_get_info_then_return_billing_key_data(
            self, billing_key_service, sample_billing_key
        ):
            """시나리오: 유효한 ID로 빌링키 정보 조회"""
            # Given: DB에 빌링키 존재
            with patch.object(db, 'get_billing_key_for_user', return_value=sample_billing_key):
                # When: 빌링키 정보 조회
                result = billing_key_service.get_billing_key_info('bk-123', 'test-user-123')
                
                # Then: 빌링키 정보가 반환되어야 함
                assert result == sample_billing_key
                assert result['billing_key'] == 'test-billing-key-456'
        
        def test_given_invalid_id_when_get_info_then_return_none(
            self, billing_key_service
        ):
            """시나리오: 존재하지 않는 빌링키 조회"""
            # Given: DB에 빌링키 없음
            with patch.object(db, 'get_billing_key_for_user', return_value=None):
                # When: 빌링키 정보 조회
                result = billing_key_service.get_billing_key_info('invalid-id', 'test-user-123')
                
                # Then: None이 반환되어야 함
                assert result is None