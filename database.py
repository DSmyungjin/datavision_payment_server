"""
리팩토링된 데이터베이스 함수들 - 중복 제거 및 책임 분리

클라이언트 구분:
- admin_supabase: Service Role Key (관리자 권한, RLS 우회)
  → 모든 시스템 작업: 구독 생성/수정, 결제 처리, 웹훅 처리, 데이터 조회
- user_supabase: Anon Key (사용자 권한, RLS 적용) 
  → 클라이언트 앱에서 직접 사용할 때만 (현재 서버 API에서는 사용 안 함)

중요: 서버 API에서는 모든 함수가 admin_supabase를 사용합니다.
user_supabase는 향후 클라이언트에서 직접 접근할 때를 위해 남겨둡니다.
"""

import os
from typing import Dict, List, Optional, Literal
from datetime import datetime, timedelta
from supabase import create_client, Client
import dotenv

dotenv.load_dotenv()

# Supabase 클라이언트 설정
url: str = os.environ.get("SUPABASE_URL")
service_key: str = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
anon_key: str = os.environ.get("SUPABASE_ANON_KEY")

# 관리자 권한 클라이언트 (RLS 우회) - 시스템 작업용
admin_supabase: Client = create_client(url, service_key)

# 사용자 권한 클라이언트 (RLS 적용) - 사용자 데이터 조회용  
user_supabase: Client = create_client(url, anon_key)

# 호환성을 위한 기본 클라이언트 (관리자 권한)
supabase: Client = admin_supabase

# =============================================================================
# 1. 구독 관리 (통합된 책임)
# =============================================================================

def ensure_user_exists(user_id: str) -> bool:
    """
    사용자가 존재하지 않으면 생성 (관리자 권한 - RLS 우회)
    """
    try:
        # 사용자 존재 확인
        existing_user = admin_supabase.table('users').select('id').eq('id', user_id).execute()
        
        if not existing_user.data:
            # 사용자 생성
            user_data = {
                'id': user_id,
                'created_at': datetime.now().isoformat(),
                'updated_at': datetime.now().isoformat()
            }
            
            response = admin_supabase.table('users').insert(user_data).execute()
            
            if response.data:
                print(f"새 사용자 생성 완료 - User ID: {user_id}")
                return True
            else:
                print(f"사용자 생성 실패 - User ID: {user_id}")
                return False
        
        return True  # 이미 존재함
        
    except Exception as e:
        print(f"사용자 확인/생성 중 오류: {str(e)}")
        return False

def create_subscription(
    user_id: str, 
    next_billing_date: str,
    plan_id: int = 1,
    status: Literal['pending', 'active'] = 'pending',
    billing_key_id: Optional[int] = None,
    schedule_id: Optional[str] = None
) -> Optional[Dict]:
    """
    구독 생성 (관리자 권한 - RLS 우회)
    
    Args:
        user_id: 사용자 ID
        next_billing_date: 다음 결제일 (필수 - 비즈니스 로직에서 결정)
        plan_id: 플랜 ID
        status: 구독 상태 ('pending': 트라이얼, 'active': 정식)
        billing_key_id: 빌링키 ID (정식 구독용)
        schedule_id: 결제 스케줄 ID
    """
    try:
        # 1. 사용자 존재 확인 및 생성
        if not ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")
        
        # 2. 기존 구독 확인 (중복 방지) - 관리자 권한으로 조회
        existing = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).in_('status', ['active', 'pending']).execute()
        
        if existing.data:
            raise Exception("이미 활성 구독이 존재합니다")
        
        subscription_data = {
            'user_id': user_id,
            'plan_id': plan_id,
            'status': status,
            'started_at': datetime.now().isoformat(),
            'next_billing_date': next_billing_date,
            'billing_key_id': billing_key_id,
            'pg_schedule_id': schedule_id
        }
        
        # 관리자 권한으로 구독 생성
        response = admin_supabase.table('subscriptions').insert(subscription_data).execute()
        
        if response.data:
            subscription = response.data[0]
            print(f"구독 생성 완료 - User: {user_id}, Status: {status}, ID: {subscription['id']}")
            return subscription
        
        return None
        
    except Exception as e:
        print(f"구독 생성 중 오류: {str(e)}")
        return None

def update_subscription(
    user_id: str = None,
    subscription_id: str = None,
    **updates
) -> bool:
    """
    구독 업데이트 (관리자 권한 - RLS 우회)
    """
    try:
        if subscription_id:
            query = admin_supabase.table('subscriptions').update(updates).eq('id', subscription_id)
        elif user_id:
            query = admin_supabase.table('subscriptions').update(updates).eq('user_id', user_id).eq('status', 'active')
        else:
            raise ValueError("subscription_id 또는 user_id가 필요합니다")
        
        response = query.execute()
        return bool(response.data)
        
    except Exception as e:
        print(f"구독 업데이트 중 오류: {str(e)}")
        return False

def get_user_subscription(user_id: str, include_details: bool = False) -> Optional[Dict]:
    """
    사용자 구독 정보 조회 (관리자 권한 - RLS 우회)
    """
    try:
        if include_details:
            response = admin_supabase.table('subscriptions').select(
                '*, plans(*), billing_keys(*)'
            ).eq('user_id', user_id).in_('status', ['active', 'pending']).execute()
        else:
            response = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).in_('status', ['active', 'pending']).execute()
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        print(f"구독 조회 중 오류: {str(e)}")
        return None

# =============================================================================
# 2. 빌링키 관리 (분리된 책임)
# =============================================================================

def save_billing_key(user_id: str, billing_key: str, provider: str = 'portone') -> Optional[int]:
    """
    빌링키 저장 (관리자 권한 - RLS 우회)
    """
    try:
        # 사용자 존재 확인 및 생성
        if not ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")
        
        billing_key_data = {
            'user_id': user_id,
            'pg_provider': provider,
            'billing_key': billing_key,
            'is_default': True
        }
        
        response = admin_supabase.table('billing_keys').insert(billing_key_data).execute()
        
        if response.data:
            return response.data[0]['id']
        
        return None
        
    except Exception as e:
        print(f"빌링키 저장 중 오류: {str(e)}")
        return None

# =============================================================================
# 3. 트라이얼 관리 (명확한 책임)
# =============================================================================

def has_used_trial(user_id: str) -> bool:
    """
    트라이얼 사용 이력 확인 (관리자 권한 - RLS 우회)
    """
    try:
        response = admin_supabase.table('subscriptions').select('id').eq('user_id', user_id).execute()
        return len(response.data) > 0
        
    except Exception as e:
        print(f"트라이얼 이력 확인 중 오류: {str(e)}")
        return False

def start_trial(user_id: str, next_billing_date: str, schedule_id: Optional[str] = None, billing_key_id: Optional[int] = None) -> Optional[Dict]:
    """
    트라이얼 시작 (트라이얼 전용)
    
    Args:
        user_id: 사용자 ID
        next_billing_date: 트라이얼 종료 후 결제일
        schedule_id: 결제 스케줄 ID (선택사항)
        billing_key_id: 빌링키 ID (선택사항)
    """
    if has_used_trial(user_id):
        print(f"사용자 {user_id}는 이미 트라이얼을 사용했습니다")
        return None
    
    return create_subscription(
        user_id=user_id,
        next_billing_date=next_billing_date,
        status='pending',
        schedule_id=schedule_id,
        billing_key_id=billing_key_id
    )

def add_billing_key_to_trial(user_id: str, billing_key: str) -> bool:
    """
    기존 트라이얼 구독에 빌링키 추가 (간단 버전)
    
    Args:
        user_id: 사용자 ID
        billing_key: 빌링키
    
    Returns:
        bool: 성공 여부
    """
    try:
        # 1. 빌링키 저장
        billing_key_id = save_billing_key(user_id, billing_key)
        if not billing_key_id:
            print(f"빌링키 저장 실패")
            return False
        
        # 2. 구독에 빌링키 ID 업데이트
        success = update_subscription(
            user_id=user_id,
            billing_key_id=billing_key_id
        )
        
        if success:
            print(f"✅ 트라이얼 구독에 빌링키 추가 완료 - User: {user_id}, BillingKey ID: {billing_key_id}")
        else:
            print(f"❌ 구독 업데이트 실패")
        
        return success
        
    except Exception as e:
        print(f"빌링키 추가 중 오류: {str(e)}")
        return False

# =============================================================================
# 4. 스케줄 관리 (통합된 책임)
# =============================================================================

def save_payment_schedule(
    user_id: str, 
    schedule_id: str, 
    schedule_time: str,
    subscription_type: Literal['trial', 'recurring'] = 'trial'
) -> bool:
    """
    결제 스케줄 저장 (관리자 권한 - RLS 우회)
    """
    try:
        # 구독 찾기 - 관리자 권한으로 조회
        if subscription_type == 'trial':
            subscription = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).eq('status', 'pending').execute()
        else:
            subscription = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).eq('status', 'active').execute()
        
        next_billing_date = datetime.fromisoformat(schedule_time.replace('Z', '+00:00')).date().isoformat()
        
        if subscription.data:
            # 기존 구독 업데이트
            subscription_id = subscription.data[0]['id']
            return update_subscription(
                subscription_id=subscription_id,
                pg_schedule_id=schedule_id,
                next_billing_date=next_billing_date
            )
        else:
            # 새 구독 생성 (정기결제의 경우)
            if subscription_type == 'recurring':
                new_subscription = create_subscription(
                    user_id=user_id,
                    next_billing_date=next_billing_date,
                    status='active',
                    schedule_id=schedule_id
                )
                return new_subscription is not None
        
        return False
        
    except Exception as e:
        print(f"스케줄 저장 중 오류: {str(e)}")
        return False

def get_active_schedules(user_id: str) -> List[Dict]:
    """
    활성 스케줄 조회 (관리자 권한 - RLS 우회)
    """
    try:
        response = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).in_('status', ['active', 'pending']).not_.is_('pg_schedule_id', 'null').execute()
        
        schedules = []
        if response.data:
            for subscription in response.data:
                schedule = {
                    'subscription_id': subscription['id'],
                    'schedule_id': subscription['pg_schedule_id'],
                    'schedule_time': subscription['next_billing_date'],
                    'status': subscription['status'],
                    'plan_id': subscription['plan_id']
                }
                schedules.append(schedule)
        
        return schedules
        
    except Exception as e:
        print(f"활성 스케줄 조회 중 오류: {str(e)}")
        return []

# =============================================================================
# 5. 결제 관리 (명확한 책임) - 중복 방지 및 멱등성 보장
# =============================================================================

def is_payment_already_processed(payment_id: str) -> bool:
    """
    결제가 이미 처리되었는지 확인
    """
    try:
        response = admin_supabase.table('payments').select('id, status').eq('pg_payment_id', payment_id).execute()
        return len(response.data) > 0
    except Exception as e:
        print(f"결제 처리 이력 확인 중 오류: {str(e)}")
        return False

def save_payment_record(payment_id: str, user_id: str, amount: int, status: str) -> bool:
    """
    결제 기록 저장 (관리자 권한 - RLS 우회) - 중복 방지
    """
    try:
        # 중복 결제 처리 방지 - 멱등성 보장
        if is_payment_already_processed(payment_id):
            print(f"결제 {payment_id}는 이미 처리되었습니다. 중복 처리를 건너뜁니다.")
            return True  # 이미 처리된 것은 성공으로 간주
        
        # 사용자 존재 확인 및 생성
        if not ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")
        
        # 구독 조회
        subscription = get_user_subscription(user_id)
        subscription_id = subscription['id'] if subscription else None
        
        payment_data = {
            'subscription_id': subscription_id,
            'user_id': user_id,
            'pg_payment_id': payment_id,
            'amount': amount / 100,
            'status': status.lower()
        }
        
        if status.lower() == 'paid':
            payment_data['paid_at'] = datetime.now().isoformat()
        
        # 관리자 권한으로 결제 기록 저장
        response = admin_supabase.table('payments').insert(payment_data).execute()
        
        if response.data:
            print(f"새 결제 기록 저장 완료 - Payment ID: {payment_id}, Amount: {amount/100}, Status: {status}")
            return True
        
        return False
        
    except Exception as e:
        # UNIQUE 제약조건 위반인 경우 (이미 처리됨)
        if 'duplicate key value violates unique constraint' in str(e):
            print(f"결제 {payment_id}는 이미 처리되었습니다. (DB 제약조건으로 확인)")
            return True  # 이미 처리된 것은 성공으로 간주
        
        print(f"결제 기록 저장 중 오류: {str(e)}")
        return False

def save_payment_record_safely(payment_id: str, user_id: str, amount: int, status: str, 
                              operation_context: str = "manual") -> Dict:
    """
    안전한 결제 기록 저장 (상세한 결과 반환)
    
    Args:
        payment_id: 결제 ID
        user_id: 사용자 ID  
        amount: 결제 금액 (원 단위)
        status: 결제 상태
        operation_context: 작업 컨텍스트 ("manual", "webhook", "api" 등)
    
    Returns:
        Dict: 처리 결과 상세 정보
    """
    try:
        result = {
            'success': False,
            'payment_id': payment_id,
            'user_id': user_id,
            'amount': amount,
            'status': status,
            'context': operation_context,
            'action': 'unknown',
            'message': ''
        }
        
        # 기존 결제 확인
        existing_payment = get_payment_by_id(payment_id)
        
        if existing_payment:
            result['action'] = 'duplicate_prevented'
            result['success'] = True
            result['message'] = f"결제 {payment_id}는 이미 처리됨 (기존 상태: {existing_payment['status']})"
            
            # 상태가 다른 경우 경고
            if existing_payment['status'] != status.lower():
                result['message'] += f" - 상태 불일치 감지: 기존({existing_payment['status']}) vs 요청({status.lower()})"
            
            return result
        
        # 새 결제 처리
        save_success = save_payment_record(payment_id, user_id, amount, status)
        
        if save_success:
            result['action'] = 'created'
            result['success'] = True
            result['message'] = f"새 결제 기록 생성 완료 - Context: {operation_context}"
        else:
            result['action'] = 'failed'
            result['message'] = f"결제 기록 생성 실패 - Context: {operation_context}"
        
        return result
        
    except Exception as e:
        return {
            'success': False,
            'payment_id': payment_id,
            'user_id': user_id,
            'amount': amount,
            'status': status,
            'context': operation_context,
            'action': 'error',
            'message': f"결제 처리 중 예외: {str(e)}"
        }

def get_user_payment_summary(user_id: str) -> Dict:
    """
    사용자 결제 요약 정보 (관리자 권한 - RLS 우회)
    """
    try:
        # 결제 이력 - 관리자 권한으로 조회
        payments = admin_supabase.table('payments').select('*').eq('user_id', user_id).execute()
        
        # 활성 구독
        active_subscription = get_user_subscription(user_id)
        
        # 실패한 결제 - 관리자 권한으로 조회
        failed_payments = admin_supabase.table('payments').select('*').eq('user_id', user_id).eq('status', 'failed').execute()
        
        # 마지막 결제
        last_payment = None
        if payments.data:
            sorted_payments = sorted(payments.data, key=lambda x: x['created_at'], reverse=True)
            if sorted_payments:
                last_payment = sorted_payments[0]['created_at']
        
        return {
            "has_used_trial": has_used_trial(user_id),
            "active_subscription": active_subscription,
            "payment_count": len(payments.data) if payments.data else 0,
            "last_payment_date": last_payment,
            "failed_payment_count": len(failed_payments.data) if failed_payments.data else 0
        }
        
    except Exception as e:
        print(f"결제 요약 조회 중 오류: {str(e)}")
        return {
            "has_used_trial": False,
            "active_subscription": None,
            "payment_count": 0,
            "last_payment_date": None,
            "failed_payment_count": 0
        }

# =============================================================================
# 6. 웹훅 처리 (고수준 비즈니스 로직)
# =============================================================================

def handle_payment_success(payment_id: str, user_id: str, amount: int) -> bool:
    """
    결제 성공 처리 (중복 방지)
    """
    try:
        print(f"🎉 결제 성공 처리 시작 - Payment: {payment_id}, User: {user_id}, Amount: {amount}")
        
        # 1. 안전한 결제 기록 저장 (중복 방지)
        payment_result = save_payment_record_safely(payment_id, user_id, amount, "PAID", "webhook_success")
        print(f"   결제 기록 처리: {payment_result['action']} - {payment_result['message']}")
        
        if not payment_result['success']:
            return False
        
        # 2. 구독 활성화 (새 결제인 경우에만)
        if payment_result['action'] == 'created':
            subscription = get_user_subscription(user_id)
            if subscription and subscription['status'] == 'pending':
                # 트라이얼에서 정식으로 전환
                update_success = update_subscription(
                    user_id=user_id,
                    status='active',
                    next_billing_date=(datetime.now() + timedelta(days=30)).date().isoformat()
                )
                print(f"   구독 활성화: {'성공' if update_success else '실패'}")
        else:
            print(f"   구독 처리 건너뜀: 중복 결제 처리")
        
        return True
        
    except Exception as e:
        print(f"❌ 결제 성공 처리 중 오류: {str(e)}")
        return False

def handle_payment_failure(payment_id: str, user_id: str, reason: str) -> bool:
    """
    결제 실패 처리 (중복 방지)
    """
    try:
        print(f"❌ 결제 실패 처리 시작 - Payment: {payment_id}, User: {user_id}, Reason: {reason}")
        
        # 1. 안전한 결제 기록 저장 (중복 방지)
        payment_result = save_payment_record_safely(payment_id, user_id, 0, "FAILED", "webhook_failure")
        print(f"   결제 기록 처리: {payment_result['action']} - {payment_result['message']}")
        
        if not payment_result['success']:
            return False
        
        # 2. 구독 상태 변경 (새 실패 기록인 경우에만)
        if payment_result['action'] == 'created':
            update_success = update_subscription(user_id=user_id, status='past_due')
            print(f"   구독 상태 변경 (past_due): {'성공' if update_success else '실패'}")
        else:
            print(f"   구독 처리 건너뜀: 중복 실패 처리")
        
        return True
        
    except Exception as e:
        print(f"❌ 결제 실패 처리 중 오류: {str(e)}")
        return False

# =============================================================================
# 7. 고수준 비즈니스 함수들
# =============================================================================

def create_full_subscription(user_id: str, billing_key: str, next_billing_date: str, plan_id: int = 1) -> Optional[Dict]:
    """
    완전한 구독 생성 (빌링키 + 구독)
    
    Args:
        user_id: 사용자 ID
        billing_key: 빌링키
        next_billing_date: 다음 결제일
        plan_id: 플랜 ID
    """
    try:
        # 1. 빌링키 저장
        billing_key_id = save_billing_key(user_id, billing_key)
        if not billing_key_id:
            return None
        
        # 2. 구독 생성
        subscription = create_subscription(
            user_id=user_id,
            next_billing_date=next_billing_date,
            plan_id=plan_id,
            status='active',
            billing_key_id=billing_key_id
        )
        
        if subscription:
            return {
                "subscription_id": subscription['id'],
                "user_id": user_id,
                "billing_key": billing_key,
                "status": "active",
                "created_at": subscription['started_at']
            }
        
        return None
        
    except Exception as e:
        print(f"완전한 구독 생성 중 오류: {str(e)}")
        return None

# =============================================================================
# 8. 레거시 호환성 함수들 (기존 코드와의 호환성)
# =============================================================================

def check_user_trial_history(user_id: str) -> bool:
    """레거시 호환: has_used_trial과 동일"""
    return has_used_trial(user_id)

def mark_user_trial_used(user_id: str, schedule_id: str) -> bool:
    """레거시 호환: start_trial과 동일 - 기본 14일 트라이얼"""
    # 14일 트라이얼 기본값
    next_billing_date = (datetime.now() + timedelta(days=14)).date().isoformat()
    result = start_trial(user_id, next_billing_date, schedule_id)
    return result is not None

def get_user_payment_history(user_id: str) -> Dict:
    """레거시 호환: get_user_payment_summary와 유사"""
    summary = get_user_payment_summary(user_id)
    return {
        "has_used_trial": summary["has_used_trial"],
        "active_subscriptions": [summary["active_subscription"]] if summary["active_subscription"] else [],
        "payment_count": summary["payment_count"],
        "last_payment_date": summary["last_payment_date"],
        "failed_payment_count": summary["failed_payment_count"]
    }

def save_trial_schedule_to_db(user_id: str, schedule_id: str, schedule_time: str, trial_days: int) -> bool:
    """레거시 호환: save_payment_schedule 사용"""
    return save_payment_schedule(user_id, schedule_id, schedule_time, 'trial')

def save_recurring_schedule_to_db(user_id: str, schedule_id: str, schedule_time: str) -> bool:
    """레거시 호환: save_payment_schedule 사용"""
    return save_payment_schedule(user_id, schedule_id, schedule_time, 'recurring')

def update_schedule_status(schedule_id: str, status: str, processed_at: Optional[str] = None) -> bool:
    """스케줄 상태 업데이트 (관리자 권한 - RLS 우회)"""
    try:
        # pg_schedule_id로 구독 찾기 - 관리자 권한으로 조회
        subscription_response = admin_supabase.table('subscriptions').select('*').eq('pg_schedule_id', schedule_id).execute()
        
        if not subscription_response.data:
            print(f"스케줄 ID에 해당하는 구독을 찾을 수 없음: {schedule_id}")
            return False
        
        subscription = subscription_response.data[0]
        subscription_id = subscription['id']
        
        # 상태에 따른 처리
        if status == "COMPLETED":
            # 결제 완료 시 구독을 활성화하고 다음 결제일 설정
            next_billing_date = (datetime.now() + timedelta(days=30)).date().isoformat()
            return update_subscription(
                subscription_id=subscription_id,
                status='active',
                next_billing_date=next_billing_date,
                pg_schedule_id=None
            )
        elif status == "FAILED":
            # 결제 실패 시 구독 상태를 past_due로 변경
            return update_subscription(subscription_id=subscription_id, status='past_due')
        elif status == "CANCELLED":
            # 취소 시 구독 취소
            return update_subscription(
                subscription_id=subscription_id,
                status='canceled',
                canceled_at=datetime.now().isoformat(),
                pg_schedule_id=None
            )
        
        return False
        
    except Exception as e:
        print(f"스케줄 상태 업데이트 중 오류: {str(e)}")
        return False

def get_active_schedules_by_user(user_id: str) -> List[Dict]:
    """레거시 호환: get_active_schedules와 동일"""
    return get_active_schedules(user_id)

def get_user_subscription_info(user_id: str) -> Optional[Dict]:
    """레거시 호환: get_user_subscription과 유사"""
    subscription = get_user_subscription(user_id, include_details=True)
    if subscription:
        return {
            'subscription_id': subscription['id'],
            'user_id': subscription['user_id'],
            'plan': subscription.get('plans'),
            'billing_key_info': subscription.get('billing_keys'),
            'status': subscription['status'],
            'next_billing_date': subscription['next_billing_date'],
            'started_at': subscription['started_at'],
            'pg_schedule_id': subscription['pg_schedule_id']
        }
    return None

def update_subscription_status(user_id: str, status: str, reason: Optional[str] = None) -> bool:
    """레거시 호환: update_subscription 사용"""
    updates = {'status': status}
    if status == 'canceled':
        updates['canceled_at'] = datetime.now().isoformat()
    
    return update_subscription(user_id=user_id, **updates)

def update_payment_status(payment_id: str, status: str, failure_reason: Optional[str] = None) -> bool:
    """결제 상태 업데이트 (관리자 권한 - RLS 우회)"""
    try:
        update_data = {'status': status.lower()}
        
        if status.lower() == 'paid':
            update_data['paid_at'] = datetime.now().isoformat()
        elif status.lower() == 'failed' and failure_reason:
            update_data['error_message'] = failure_reason
        
        response = admin_supabase.table('payments').update(update_data).eq('pg_payment_id', payment_id).execute()
        return bool(response.data)
        
    except Exception as e:
        print(f"결제 상태 업데이트 중 오류: {str(e)}")
        return False

def handle_successful_payment_webhook(payment_id: str, user_id: str, amount: int) -> bool:
    """레거시 호환: handle_payment_success와 동일"""
    return handle_payment_success(payment_id, user_id, amount)

def handle_failed_payment_webhook(payment_id: str, user_id: str, failure_reason: str) -> bool:
    """레거시 호환: handle_payment_failure와 동일"""
    return handle_payment_failure(payment_id, user_id, failure_reason)

def get_payment_by_id(payment_id: str) -> Optional[Dict]:
    """결제 정보 조회 (관리자 권한 - RLS 우회)"""
    try:
        response = admin_supabase.table('payments').select('*').eq('pg_payment_id', payment_id).execute()
        return response.data[0] if response.data else None
        
    except Exception as e:
        print(f"결제 정보 조회 중 오류: {str(e)}")
        return None

def get_subscription_by_schedule_id(schedule_id: str) -> Optional[Dict]:
    """스케줄 ID로 구독 정보 조회 (관리자 권한 - RLS 우회)"""
    try:
        response = admin_supabase.table('subscriptions').select('*').eq('pg_schedule_id', schedule_id).execute()
        return response.data[0] if response.data else None
        
    except Exception as e:
        print(f"스케줄로 구독 조회 중 오류: {str(e)}")
        return None

def cleanup_old_completed_payments(days_old: int = 90) -> int:
    """오래된 완료 결제 기록 정리 (관리자 권한 - RLS 우회)"""
    try:
        cutoff_date = (datetime.now() - timedelta(days=days_old)).isoformat()
        response = admin_supabase.table('payments').select('id').eq('status', 'paid').lt('paid_at', cutoff_date).execute()
        return len(response.data) if response.data else 0
        
    except Exception as e:
        print(f"오래된 결제 기록 정리 중 오류: {str(e)}")
        return 0

def ensure_default_plan_exists() -> bool:
    """기본 요금제가 존재하는지 확인하고 없으면 생성 (관리자 권한 - RLS 우회)"""
    try:
        response = admin_supabase.table('plans').select('*').eq('name', 'BASIC').execute()
        
        if not response.data:
            default_plan = {
                'name': 'BASIC',
                'price': 20000,
                'billing_cycle': 'MONTHLY',
                'is_active': True
            }
            
            insert_response = admin_supabase.table('plans').insert(default_plan).execute()
            
            if insert_response.data:
                print("기본 월간 플랜 생성 완료")
                return True
        else:
            print("기본 월간 플랜이 이미 존재함")
            return True
        
        return False
        
    except Exception as e:
        print(f"기본 플랜 확인/생성 중 오류: {str(e)}")
        return False

# =============================================================================
# 9. 테스트 및 개발용 함수들
# =============================================================================

def cleanup_test_user_data(user_id: str, confirm_deletion: bool = False) -> Dict[str, int]:
    """
    테스트 사용자의 모든 데이터를 정리 (관리자 권한 - RLS 우회)
    
    Args:
        user_id: 정리할 사용자 ID
        confirm_deletion: 실제 삭제 실행 여부 (False면 카운트만 반환)
    
    Returns:
        Dict: 삭제된 레코드 수 정보
        
    주의: 이 함수는 테스트/개발 용도로만 사용하세요!
    """
    try:
        cleanup_result = {
            'subscriptions': 0,
            'payments': 0,
            'billing_keys': 0,
            'user_deleted': False
        }
        
        print(f"🧹 사용자 {user_id} 데이터 정리 {'실행' if confirm_deletion else '시뮬레이션'}")
        
        # 1. 구독 정보 조회 및 삭제
        subscriptions = admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).execute()
        cleanup_result['subscriptions'] = len(subscriptions.data) if subscriptions.data else 0
        
        if confirm_deletion and subscriptions.data:
            for subscription in subscriptions.data:
                print(f"   구독 삭제: ID={subscription['id']}, Status={subscription['status']}")
            admin_supabase.table('subscriptions').delete().eq('user_id', user_id).execute()
        
        # 2. 결제 기록 조회 및 삭제
        payments = admin_supabase.table('payments').select('*').eq('user_id', user_id).execute()
        cleanup_result['payments'] = len(payments.data) if payments.data else 0
        
        if confirm_deletion and payments.data:
            for payment in payments.data:
                print(f"   결제 기록 삭제: ID={payment['pg_payment_id']}, Status={payment['status']}")
            admin_supabase.table('payments').delete().eq('user_id', user_id).execute()
        
        # 3. 빌링키 조회 및 삭제
        billing_keys = admin_supabase.table('billing_keys').select('*').eq('user_id', user_id).execute()
        cleanup_result['billing_keys'] = len(billing_keys.data) if billing_keys.data else 0
        
        if confirm_deletion and billing_keys.data:
            for billing_key in billing_keys.data:
                print(f"   빌링키 삭제: ID={billing_key['id']}, Key={billing_key['billing_key'][:10]}...")
            admin_supabase.table('billing_keys').delete().eq('user_id', user_id).execute()
        
        # 4. 사용자 정보는 유지 (실제 사용자 계정이므로)
        # 필요시 주석 해제: admin_supabase.table('users').delete().eq('id', user_id).execute()
        
        print(f"📊 정리 {'완료' if confirm_deletion else '예상'} 결과:")
        print(f"   - 구독: {cleanup_result['subscriptions']}건")
        print(f"   - 결제 기록: {cleanup_result['payments']}건") 
        print(f"   - 빌링키: {cleanup_result['billing_keys']}건")
        print(f"   - 사용자: 유지됨 (실제 계정)")
        
        return cleanup_result
        
    except Exception as e:
        print(f"❌ 데이터 정리 중 오류: {str(e)}")
        return {'error': str(e), 'subscriptions': 0, 'payments': 0, 'billing_keys': 0, 'user_deleted': False}

def reset_test_user_to_fresh_state(user_id: str) -> bool:
    """
    테스트 사용자를 신규 사용자 상태로 초기화
    
    Args:
        user_id: 초기화할 사용자 ID
        
    Returns:
        bool: 성공 여부
    """
    try:
        print(f"🔄 사용자 {user_id}를 신규 상태로 초기화")
        
        # 1. 기존 데이터 정리
        cleanup_result = cleanup_test_user_data(user_id, confirm_deletion=True)
        
        if 'error' in cleanup_result:
            return False
        
        # 2. 사용자 존재 확인 (없으면 생성)
        user_created = ensure_user_exists(user_id)
        
        if user_created:
            print(f"✅ 사용자 {user_id} 신규 상태 초기화 완료")
            return True
        else:
            print(f"❌ 사용자 {user_id} 초기화 실패")
            return False
            
    except Exception as e:
        print(f"❌ 사용자 초기화 중 오류: {str(e)}")
        return False 