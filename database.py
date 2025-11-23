"""
비동기 데이터베이스 함수들 - 리팩토링된 버전

클라이언트 구분:
- admin_supabase: Service Role Key (관리자 권한, RLS 우회)
  → 모든 시스템 작업: 구독 생성/수정, 결제 처리, 웹훅 처리, 데이터 조회
- user_supabase: Anon Key (사용자 권한, RLS 적용) 
  → 클라이언트 앱에서 직접 사용할 때만 (현재 서버 API에서는 사용 안 함)

중요: 서버 API에서는 모든 함수가 admin_supabase를 사용합니다.
user_supabase는 향후 클라이언트에서 직접 접근할 때를 위해 남겨둡니다.
"""

import os
from typing import Dict, List, Optional, Literal, Union, Any
from datetime import datetime, timedelta, timezone
from supabase import acreate_client, AsyncClient
import dotenv
from enum import Enum
import logging
import uuid

dotenv.load_dotenv()

# Supabase 클라이언트 설정
url: str = os.environ.get("SUPABASE_URL")
service_key: str = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
anon_key: str = os.environ.get("SUPABASE_ANON_KEY")

# 비동기 클라이언트 인스턴스들 (나중에 초기화)
admin_supabase: Optional[AsyncClient] = None
user_supabase: Optional[AsyncClient] = None
supabase: Optional[AsyncClient] = None

# 비동기 클라이언트 초기화 함수
async def init_async_clients():
    """비동기 Supabase 클라이언트들을 초기화합니다."""
    global admin_supabase, user_supabase, supabase
    
    # 관리자 권한 클라이언트 (RLS 우회) - 시스템 작업용
    admin_supabase = await acreate_client(url, service_key)
    
    # 사용자 권한 클라이언트 (RLS 적용) - 사용자 데이터 조회용  
    user_supabase = await acreate_client(url, anon_key)
    
    # 호환성을 위한 기본 클라이언트 (관리자 권한)
    supabase = admin_supabase

# =============================================================================
# Enum Definitions (Step B)
# =============================================================================

class SubscriptionStatus(str, Enum):
    ACTIVE = 'active'
    PAST_DUE = 'past_due'
    CANCELED = 'canceled'

class PaymentStatus(str, Enum):
    PAID = 'paid'
    FAILED = 'failed'

class BillingCycle(str, Enum):
    MONTHLY = 'MONTHLY'
    YEARLY = 'YEARLY'

# =============================================================================
# Logging Configuration (Step D)
# =============================================================================

LOG_LEVEL = os.getenv('APP_LOG_LEVEL', 'INFO').upper()
logging.basicConfig(
    level=LOG_LEVEL,
    format='[%(levelname)s] %(asctime)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

# Silence noisy third-party HTTP client loggers
for noisy in ("httpx", "httpcore", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

# =============================================================================
# 1. 구독 관리 (통합된 책임) - 비동기 버전
# =============================================================================

async def get_user_active_entitlement(user_id: str, plan_id: int = None) -> Optional[Dict]:
    """
    사용자의 현재 권한을 조회합니다.
    user_id당 하나의 권한만 존재하므로 단순 조회
    """
    try:
        response = await admin_supabase.table('user_entitlements')\
            .select('*')\
            .eq('user_id', user_id)\
            .single()\
            .execute()
        
        if response.data:
            # 만료 여부 확인
            expires_at = datetime.fromisoformat(response.data['expires_at'].replace('Z', '+00:00'))
            if expires_at > datetime.now(timezone.utc):
                # plan_id 필터링 (옵션)
                if plan_id is None or response.data['plan_id'] == plan_id:
                    return response.data
        return None
    except Exception as e:
        logging.error(f"사용자 권한 조회 중 오류: {str(e)}")
        return None

async def create_user_entitlement(
    user_id: str,
    plan_id: int,
    expires_at: datetime,
    subscription_id: str
) -> Optional[Dict]:
    """
    사용자의 권한을 생성하거나 업데이트합니다.
    user_id당 하나의 권한만 유지 (UPSERT)
    """
    try:
        entitlement_data = {
            "user_id": user_id,
            "plan_id": plan_id,
            "expires_at": expires_at.isoformat(),
            "subscription_id": subscription_id,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        
        # UPSERT: user_id로 충돌 시 업데이트
        response = await admin_supabase.table('user_entitlements')\
            .upsert(entitlement_data, on_conflict='user_id')\
            .execute()
            
        if response.data:
            logging.info(f"사용자 권한 설정 완료 - User: {user_id}, Plan: {plan_id}, Expires: {expires_at}")
            return response.data[0]
        return None
    except Exception as e:
        logging.error(f"사용자 권한 설정 중 오류: {str(e)}")
        return None

async def ensure_user_exists(user_id: str) -> bool:
    """
    사용자가 존재하지 않으면 생성 (관리자 권한 - RLS 우회)
    """
    try:
        # 사용자 존재 확인
        existing_user = await admin_supabase.table('users').select('id').eq('id', user_id).execute()
        
        if not existing_user.data:
            # 사용자 생성
            user_data = {
                'id': user_id,
                'created_at': datetime.now().isoformat(),
                'updated_at': datetime.now().isoformat()
            }
            
            response = await admin_supabase.table('users').insert(user_data).execute()
            
            if response.data:
                logging.info(f"새 사용자 생성 완료 - User ID: {user_id}")
                return True
            else:
                logging.error(f"사용자 생성 실패 - User ID: {user_id}")
                return False
        
        return True  # 이미 존재함
        
    except Exception as e:
        logging.error(f"사용자 확인/생성 중 오류: {str(e)}")
        return False

async def create_subscription(
    user_id: str, 
    next_billing_date: str,
    plan_id: int = 1,
    status: str = 'active',
    billing_key_id: Optional[int] = None,
    schedule_id: Optional[str] = None,
    trial_ends_at: Optional[str] = None
) -> Optional[Dict]:
    """
    구독 생성 (관리자 권한 - RLS 우회)
    """
    try:
        # 1. 사용자 존재 확인 및 생성
        if not await ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")
        
        # 2. 기존 구독 확인 (중복 방지) - 관리자 권한으로 조회
        existing = await admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).eq('status', 'active').execute()
        
        if existing.data:
            raise Exception("이미 활성 구독이 존재합니다")
        
        subscription_data = {
            'user_id': user_id,
            'plan_id': plan_id,
            'status': status,
            'started_at': datetime.now().isoformat(),
            'next_billing_date': next_billing_date,
            'billing_key_id': billing_key_id,
            'pg_schedule_id': schedule_id,
            'trial_ends_at': trial_ends_at
        }
        
        # 관리자 권한으로 구독 생성
        response = await admin_supabase.table('subscriptions').insert(subscription_data).execute()
        
        if response.data:
            subscription = response.data[0]
            logging.info(f"구독 생성 완료 - User: {user_id}, Status: {status}, ID: {subscription['id']}")
            
            # --- 히스토리 기록 추가 ---
            await log_subscription_history(
                subscription_id=subscription['id'],
                user_id=user_id,
                plan_id=plan_id,
                new_status=status,
                reason='INITIAL_CREATION'
            )
            # --- 히스토리 기록 끝 ---

            # NEW: 구독 생성 시 서비스 이용 권한(Entitlement)도 함께 생성
            expires_at_str = trial_ends_at if trial_ends_at else next_billing_date
            expires_at_dt = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00'))
            
            await create_user_entitlement(
                user_id=user_id,
                plan_id=plan_id,
                expires_at=expires_at_dt,
                subscription_id=subscription['id']
            )
            
            return subscription
        
        return None
        
    except Exception as e:
        logging.error(f"구독 생성 중 오류: {str(e)}")
        return None

async def update_subscription(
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
            # 활성(active) 또는 트라이얼(pending) 상태 모두 업데이트 대상
            query = (
                admin_supabase.table("subscriptions")
                .update(updates)
                .eq("user_id", user_id)
                .eq("status", "active")
            )
        else:
            raise ValueError("subscription_id 또는 user_id가 필요합니다")
        
        response = await query.execute()
        return bool(response.data)
        
    except Exception as e:
        logging.error(f"구독 업데이트 중 오류: {str(e)}")
        return False

async def log_subscription_history(
    subscription_id: str,
    user_id: str,
    plan_id: int,
    new_status: str,
    reason: str,
    previous_status: Optional[str] = None,
    metadata: Optional[Dict] = None
):
    """구독의 모든 상태 변경 이력을 subscription_history 테이블에 기록합니다."""
    try:
        history_data = {
            "subscription_id": subscription_id,
            "user_id": user_id,
            "plan_id": plan_id,
            "new_status": new_status,
            "reason": reason,
            "previous_status": previous_status,
            "metadata": metadata
        }
        
        response = await admin_supabase.table("subscription_history").insert(history_data).execute()
        
        if response.data:
            logging.info(f"구독 히스토리 기록 완료 - Subscription ID: {subscription_id}, Status: {previous_status} -> {new_status}")
        
    except Exception as e:
        logging.error(f"구독 히스토리 기록 중 오류: {str(e)}")
        # 히스토리 기록 실패가 메인 비즈니스 로직에 영향을 주지 않도록 예외를 삼킴

async def get_user_subscription(user_id: str, include_details: bool = False) -> Optional[Dict]:
    """
    사용자 구독 정보 조회 (관리자 권한 - RLS 우회)
    """
    try:
        if include_details:
            response = await admin_supabase.table('subscriptions').select(
                '*, plans(*), billing_keys(*)'
            ).eq('user_id', user_id).eq('status', 'active').execute()
        else:
            response = await admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).eq('status', 'active').execute()
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        logging.error(f"구독 조회 중 오류: {str(e)}")
        return None

async def get_user_subscription_status(user_id: str) -> Optional[Dict]:
    """
    사용자의 가장 최신 구독 상태를 포함한 모든 정보를 조회합니다. (관리자 권한 - RLS 우회)
    상태와 관계없이 가장 최근에 생성된 구독을 가져옵니다.
    """
    try:
        response = await admin_supabase.table('subscriptions').select(
            '*, plans(*), billing_keys(*)'
        ).eq('user_id', user_id).order('created_at', desc=True).limit(1).execute()
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        logging.error(f"구독 상태 조회 중 오류: {str(e)}")
        return None

# =============================================================================
# 2. 빌링키 관리 (분리된 책임) - 비동기 버전
# =============================================================================

async def get_billing_key_by_key(billing_key: str) -> Optional[Dict]:
    """
    빌링키 값으로 빌링키 정보 조회 (관리자 권한 - RLS 우회)
    """
    try:
        response = await (
            admin_supabase.table("billing_keys")
            .select("*")
            .eq("billing_key", billing_key)
            .is_("deleted_at", "null")
            .limit(1)
            .execute()
        )
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        logging.error(f"빌링키 조회 중 오류: {str(e)}")
        return None

async def save_billing_key(user_id: str, billing_key: str, provider: str = 'portone') -> Optional[int]:
    """
    빌링키 저장 (관리자 권한 - RLS 우회)
    """
    try:
        # 사용자 존재 확인 및 생성
        if not await ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")

        # 1) 이미 기본(default) 빌링키가 존재하는지 확인 -------------------
        existing = await (
            admin_supabase.table("billing_keys")
            .select("id, billing_key")
            .eq("user_id", user_id)
            .eq("is_default", True)
            .execute()
        )

        if existing.data:
            existing_id = existing.data[0]["id"]

            # 내용이 동일하면 그대로 사용, 다르면 업데이트
            if existing.data[0]["billing_key"] != billing_key:
                await admin_supabase.table("billing_keys").update(
                    {
                        "billing_key": billing_key,
                        "pg_provider": provider,
                    }
                ).eq("id", existing_id).execute()

            logging.info(
                "기존 기본 빌링키 재사용 - User: %s, BillingKey ID: %s", user_id, existing_id
            )
            return existing_id

        # 2) 신규 삽입 ----------------------------------------------------
        billing_key_data = {
            "user_id": user_id,
            "pg_provider": provider,
            "billing_key": billing_key,
            "is_default": True,
        }

        response = await (
            admin_supabase.table("billing_keys").insert(billing_key_data).execute()
        )

        if response.data:
            return response.data[0]["id"]

        return None

    except Exception as e:
        # duplicate 키 예외가 발생하면 재조회하여 ID 반환(멱등성 보장)
        if "duplicate key value" in str(e):
            try:
                dup = await (
                    admin_supabase.table("billing_keys")
                    .select("id")
                    .eq("user_id", user_id)
                    .eq("is_default", True)
                    .execute()
                )
                if dup.data:
                    return dup.data[0]["id"]
            except Exception:
                pass

        logging.error(f"빌링키 저장 중 오류: {str(e)}")
        return None

# =============================================================================
# 3. 트라이얼 관리 (명확한 책임) - 비동기 버전
# =============================================================================

async def has_used_trial(user_id: str) -> bool:
    """
    트라이얼 사용 이력 확인 (관리자 권한 - RLS 우회)
    """
    try:
        response = await admin_supabase.table('subscriptions').select('id').eq('user_id', user_id).execute()
        return len(response.data) > 0
        
    except Exception as e:
        logging.error(f"트라이얼 이력 확인 중 오류: {str(e)}")
        return False

async def start_trial(user_id: str, next_billing_date: str, schedule_id: Optional[str] = None, billing_key_id: Optional[int] = None, plan_id: Optional[int] = None) -> Optional[Dict]:
    """
    사용자의 무료 체험 구독을 시작합니다.
    내부적으로 create_full_subscription을 호출하여 멱등성을 보장합니다.
    """
    logging.info(f"사용자 {user_id}의 트라이얼 시작 요청")
    if await has_used_trial(user_id):
        logging.warning(f"사용자 {user_id}는 이미 트라이얼을 사용했습니다. 중복 시작을 방지합니다.")
        return None
    
    # 트라이얼 종료 날짜 계산 (다음 결제일과 동일)
    trial_ends_at = next_billing_date
    
    # create_full_subscription 호출
    # billing_key_id가 제공된 경우 이를 활용하여 연결
    if billing_key_id:
        # 빌링키 ID가 있는 경우 create_subscription에서 직접 연결
        subscription = await create_subscription(
            user_id=user_id,
            next_billing_date=next_billing_date,
            plan_id=plan_id,
            status='active',
            billing_key_id=billing_key_id,
            schedule_id=schedule_id,
            trial_ends_at=trial_ends_at
        )
    else:
        # 기존 로직: billing_key 없이 트라이얼 시작
        subscription = await create_full_subscription(
            user_id=user_id,
            billing_key=None,
            next_billing_date=next_billing_date,
            plan_id=plan_id,
            schedule_id=schedule_id,
            status='active',
            trial_ends_at=trial_ends_at
        )
    
    return subscription

async def add_billing_key_to_trial(user_id: str, billing_key: str) -> bool:
    """
    기존 트라이얼 구독에 빌링키 추가 (간단 버전)
    """
    try:
        # 1. 빌링키 저장
        billing_key_id = await save_billing_key(user_id, billing_key)
        if not billing_key_id:
            logging.error(f"빌링키 저장 실패")
            return False
        
        # 2. 구독에 빌링키 ID 업데이트
        success = await update_subscription(
            user_id=user_id,
            billing_key_id=billing_key_id
        )
        
        if success:
            logging.info(f"✅ 트라이얼 구독에 빌링키 추가 완료 - User: {user_id}, BillingKey ID: {billing_key_id}")
        else:
            logging.error(f"❌ 구독 업데이트 실패")
        
        return success
        
    except Exception as e:
        logging.error(f"빌링키 추가 중 오류: {str(e)}")
        return False

# =============================================================================
# 4. 스케줄 관리 (통합된 책임) - 비동기 버전
# =============================================================================

async def save_payment_schedule(
    subscription_id: str, 
    schedule_id: str, 
    schedule_time: str,
) -> bool:
    """
    기존 구독에 결제 스케줄 ID를 업데이트합니다.
    """
    try:
        next_billing_date = datetime.fromisoformat(schedule_time.replace('Z', '+00:00')).date().isoformat()
        
        return await update_subscription(
            subscription_id=subscription_id,
            pg_schedule_id=schedule_id,
            next_billing_date=next_billing_date
        )
    except Exception as e:
        logging.error(f"스케줄 저장 중 오류: {str(e)}")
        return False

# =============================================================================
# 5. 결제 스케줄 히스토리 관리 (NEW) - 비동기 버전
# =============================================================================

async def create_payment_schedule_record(
    subscription_id: str,
    user_id: str,
    pg_schedule_id: str,
    scheduled_time: datetime,
    plan_id: Optional[int] = None,
    reason: str = "SCHEDULE_CREATED",
    actual_schedule_id: Optional[str] = None
) -> Optional[Dict]:
    """
    결제 스케줄 히스토리 레코드를 생성합니다.
    """
    try:
        schedule_data = {
            "subscription_id": subscription_id,
            "user_id": user_id,
            "pg_schedule_id": pg_schedule_id,
            "plan_id": plan_id,
            "scheduled_time": scheduled_time.isoformat(),
            "status": "active",
            "reason": reason,
        }
        
        # actual_schedule_id가 제공된 경우만 추가 (DB 컬럼이 있다면)
        if actual_schedule_id:
            schedule_data["actual_schedule_id"] = actual_schedule_id
        
        response = await admin_supabase.table('payment_schedules_history').insert(schedule_data).execute()
        
        if response.data:
            logging.info(f"결제 스케줄 히스토리 생성 - Payment ID: {pg_schedule_id}, Actual Schedule ID: {actual_schedule_id}, User: {user_id}")
            return response.data[0]
        return None
        
    except Exception as e:
        logging.error(f"결제 스케줄 히스토리 생성 중 오류: {str(e)}")
        return None

async def update_payment_schedule_status(
    pg_schedule_id: str,
    status: str,
    reason: Optional[str] = None
) -> bool:
    """
    결제 스케줄의 상태를 업데이트합니다.
    """
    try:
        update_data = {
            "status": status,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        
        if reason:
            update_data["reason"] = reason
            
        if status == "canceled":
            update_data["canceled_at"] = datetime.now(timezone.utc).isoformat()
        elif status == "completed":
            update_data["completed_at"] = datetime.now(timezone.utc).isoformat()
        
        response = await admin_supabase.table('payment_schedules_history')\
            .update(update_data)\
            .eq('pg_schedule_id', pg_schedule_id)\
            .execute()
        
        if response.data:
            logging.info(f"결제 스케줄 상태 업데이트 - Schedule ID: {pg_schedule_id}, Status: {status}")
            return True
        return False
        
    except Exception as e:
        logging.error(f"결제 스케줄 상태 업데이트 중 오류: {str(e)}")
        return False

async def get_payment_schedule_by_id(pg_schedule_id: str) -> Optional[Dict]:
    """
    스케줄 ID로 결제 스케줄 정보를 조회합니다.
    """
    try:
        response = await admin_supabase.table('payment_schedules_history')\
            .select('*')\
            .eq('pg_schedule_id', pg_schedule_id)\
            .order('created_at', desc=True)\
            .limit(1)\
            .execute()
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        logging.error(f"결제 스케줄 조회 중 오류: {str(e)}")
        return None

async def get_active_payment_schedules_for_user(user_id: str) -> List[Dict]:
    """
    사용자의 활성 결제 스케줄들을 조회합니다.
    """
    try:
        response = await admin_supabase.table('payment_schedules_history')\
            .select('*')\
            .eq('user_id', user_id)\
            .eq('status', 'active')\
            .order('scheduled_time', desc=False)\
            .execute()
        
        return response.data if response.data else []
        
    except Exception as e:
        logging.error(f"사용자 활성 스케줄 조회 중 오류: {str(e)}")
        return []

async def cancel_all_active_schedules_for_subscription(
    subscription_id: str,
    reason: str = "SUBSCRIPTION_CANCELLED"
) -> int:
    """
    구독의 모든 활성 스케줄을 취소합니다.
    """
    try:
        # 1. 해당 구독의 활성 스케줄들 조회
        active_schedules = await admin_supabase.table('payment_schedules_history')\
            .select('pg_schedule_id')\
            .eq('subscription_id', subscription_id)\
            .eq('status', 'active')\
            .execute()
        
        if not active_schedules.data:
            logging.info(f"구독 {subscription_id}에 취소할 활성 스케줄이 없습니다.")
            return 0
        
        # 2. 모든 활성 스케줄을 취소 상태로 업데이트
        schedule_ids = [s['pg_schedule_id'] for s in active_schedules.data]
        
        update_data = {
            "status": "canceled",
            "reason": reason,
            "canceled_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        
        response = await admin_supabase.table('payment_schedules_history')\
            .update(update_data)\
            .in_('pg_schedule_id', schedule_ids)\
            .execute()
        
        canceled_count = len(response.data) if response.data else 0
        logging.info(f"구독 {subscription_id}의 {canceled_count}개 스케줄을 취소했습니다.")
        
        return canceled_count
        
    except Exception as e:
        logging.error(f"구독 스케줄 일괄 취소 중 오류: {str(e)}")
        return 0

async def get_schedule_ids_for_cleanup(user_id: str) -> List[str]:
    """
    빌링키 삭제 전 정리해야 할 스케줄 ID들을 조회합니다.
    """
    try:
        # 활성 상태의 스케줄들만 조회
        response = await admin_supabase.table('payment_schedules_history')\
            .select('pg_schedule_id')\
            .eq('user_id', user_id)\
            .eq('status', 'active')\
            .execute()
        
        schedule_ids = [s['pg_schedule_id'] for s in response.data] if response.data else []
        logging.info(f"사용자 {user_id}의 정리 대상 스케줄: {len(schedule_ids)}개")
        
        return schedule_ids
        
    except Exception as e:
        logging.error(f"정리 대상 스케줄 조회 중 오류: {str(e)}")
        return []

# =============================================================================
# 기존 스케줄 관리 함수들 (호환성 유지) - 비동기 버전
# =============================================================================

async def get_active_schedules(user_id: str) -> List[Dict]:
    """
    활성 스케줄 조회 (관리자 권한 - RLS 우회)
    """
    try:
        response = await admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).eq('status', 'active').not_.is_('pg_schedule_id', 'null').execute()
        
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
        logging.error(f"활성 스케줄 조회 중 오류: {str(e)}")
        return []

# =============================================================================
# 6. 결제 관리 (명확한 책임) - 중복 방지 및 멱등성 보장 - 비동기 버전
# =============================================================================

async def is_payment_already_processed(payment_id: str) -> bool:
    """이미 처리된 결제인지 확인합니다."""
    response = await admin_supabase.table('payments').select('id').eq('pg_payment_id', payment_id).execute()
    return bool(response.data)

async def get_payment_by_id(payment_id: str) -> Optional[Dict]:
    """
    payment_id로 결제 기록을 조회합니다.
    """
    try:
        response = await admin_supabase.table('payments').select('*').eq('pg_payment_id', payment_id).limit(1).execute()
        return response.data[0] if response.data else None
    except Exception as e:
        logging.error(f"결제 기록 조회 중 오류 (ID: {payment_id}): {str(e)}")
        return None

async def save_payment_record(payment_id: str, user_id: str, amount: int, status: str) -> bool:
    """
    결제 기록을 데이터베이스에 저장합니다.
    (주의: 이 함수는 멱등성을 보장하지 않으므로 save_payment_record_safely 사용을 권장)
    """
    try:
        # 중복 결제 처리 방지 - 멱등성 보장
        if await is_payment_already_processed(payment_id):
            logging.info(f"결제 {payment_id}는 이미 처리되었습니다. 중복 처리를 건너뜁니다.")
            return True  # 이미 처리된 것은 성공으로 간주
        
        # 사용자 존재 확인 및 생성
        if not await ensure_user_exists(user_id):
            raise Exception(f"사용자 생성 실패: {user_id}")
        
        # 구독 조회
        subscription = await get_user_subscription(user_id)
        subscription_id = subscription['id'] if subscription else None
        
        # 결제 금액은 PG(PortOne) 기준으로 원화 단위 그대로 저장합니다.
        payment_data = {
            'subscription_id': subscription_id,
            'user_id': user_id,
            'pg_payment_id': payment_id,
            'amount': amount,  # 원화(KRW) 단위 그대로 보관
            'status': status.lower()
        }
        
        if status.lower() == 'paid':
            payment_data['paid_at'] = datetime.now().isoformat()
        
        # 관리자 권한으로 결제 기록 저장
        response = await admin_supabase.table('payments').insert(payment_data).execute()
        
        if response.data:
            logging.info(
                "결제 기록 저장 완료 | payment_id=%s amount=%s status=%s user_id=%s",
                payment_id,
                amount,
                status.lower(),
                user_id,
            )
            return True
        
        return False
        
    except Exception as e:
        # UNIQUE 제약조건 위반인 경우 (이미 처리됨)
        if 'duplicate key value violates unique constraint' in str(e):
            logging.info(f"결제 {payment_id}는 이미 처리되었습니다. (DB 제약조건으로 확인)")
            return True  # 이미 처리된 것은 성공으로 간주
        
        logging.error("결제 기록 저장 중 오류: %s", str(e))
        return False

async def save_payment_record_safely(payment_id: str, user_id: str, amount: int, status: str, 
                              operation_context: str = "manual") -> Dict:
    """
    결제 기록을 멱등성을 보장하며 안전하게 저장/업데이트합니다.
    """
    try:
        # 1. pg_payment_id로 기존 기록 조회
        existing_payment_response = await admin_supabase.table('payments').select('*').eq('pg_payment_id', payment_id).limit(1).execute()
        existing_payment = existing_payment_response.data[0] if existing_payment_response.data else None

        if existing_payment:
            # 2. 이미 존재할 경우
            if existing_payment['status'] == status:
                # 상태도 동일하면 아무것도 안 함 (중복)
                logging.warning(f"중복된 결제 기록 요청 건너뜀 (ID: {payment_id}, Status: {status})")
                return {"operation": "skipped_duplicate", "data": existing_payment, "success": True}
            else:
                # 상태가 다르면 업데이트
                update_data = {
                    'status': status
                }
                # updated_at은 트리거가 자동으로 처리
                updated_response = await admin_supabase.table('payments').update(update_data).eq('pg_payment_id', payment_id).execute()
                logging.info(f"결제 상태 업데이트 완료 (ID: {payment_id}, Status: {status})")
                return {"operation": "updated", "data": updated_response.data[0], "success": True}
        else:
            # 3. 존재하지 않으면 새로 생성
            payment_data = {
                'pg_payment_id': payment_id,
                'user_id': user_id,
                'amount': amount,
                'status': status,
            }
            inserted_response = await admin_supabase.table('payments').insert(payment_data).execute()
            logging.info(f"결제 기록 생성 완료 (ID: {payment_id})")
            return {"operation": "created", "data": inserted_response.data[0], "success": True}

    except Exception as e:
        logging.error(f"결제 기록 저장 중 오류: {str(e)}")
        return {"operation": "error", "error": str(e), "success": False}

async def get_user_payment_summary(user_id: str) -> Dict:
    """
    사용자의 결제 요약 정보(총 결제 횟수, 총 결제 금액)를 조회합니다.
    """
    try:
        # 결제 이력 - 관리자 권한으로 조회
        payments = await admin_supabase.table('payments').select('*').eq('user_id', user_id).execute()
        
        # 활성 구독
        active_subscription = await get_user_subscription(user_id)
        
        # 실패한 결제 - 관리자 권한으로 조회
        failed_payments = await admin_supabase.table('payments').select('*').eq('user_id', user_id).eq('status', 'failed').execute()
        
        # 마지막 결제
        last_payment = None
        if payments.data:
            sorted_payments = sorted(payments.data, key=lambda x: x['created_at'], reverse=True)
            if sorted_payments:
                last_payment = sorted_payments[0]['created_at']
        
        return {
            "has_used_trial": await has_used_trial(user_id),
            "active_subscription": active_subscription,
            "payment_count": len(payments.data) if payments.data else 0,
            "last_payment_date": last_payment,
            "failed_payment_count": len(failed_payments.data) if failed_payments.data else 0
        }
        
    except Exception as e:
        logging.error(f"결제 요약 조회 중 오류: {str(e)}")
        return {
            "has_used_trial": False,
            "active_subscription": None,
            "payment_count": 0,
            "last_payment_date": None,
            "failed_payment_count": 0
        }

# =============================================================================
# 7. 웹훅 처리 (고수준 비즈니스 로직) - 비동기 버전
# =============================================================================

async def handle_payment_success(payment_id: str, user_id: str, amount: int) -> bool:
    """
    결제 성공 처리 (중복 방지)
    """
    try:
        logging.info("결제 성공 처리 시작 | payment_id=%s user_id=%s amount=%s", payment_id, user_id, amount)
        
        # 1. 안전한 결제 기록 저장 (중복 방지)
        payment_result = await save_payment_record_safely(payment_id, user_id, amount, "paid", "webhook_success")
        logging.info("결제 기록 처리: %s", payment_result['operation'])
        
        # 에러 체크
        if payment_result['operation'] == 'error':
            logging.error("결제 기록 저장 실패: %s", payment_result.get('error', 'Unknown error'))
            return False
        
        # 2. 구독 정보 업데이트 (새 결제 기록인 경우에만)
        if payment_result['operation'] == 'created':
            subscription = await get_user_subscription(user_id)
            if subscription:
                # 플랜 정보 가져오기 (billing cycle 확인용)
                plan_id = subscription.get('plan_id')
                billing_days = 30  # 기본값
                
                if plan_id:
                    plan = await get_plan_by_id(plan_id)
                    if plan:
                        billing_cycle = plan.get('billing_cycle', 'MONTHLY')
                        billing_days = 365 if billing_cycle == 'YEARLY' else 30
                
                # 다음 결제일 갱신 (트라이얼 종료 후 첫 결제 또는 정기결제)
                next_billing_date = (datetime.now() + timedelta(days=billing_days)).date()
                update_success = await update_subscription(
                    user_id=user_id,
                    next_billing_date=next_billing_date.isoformat()
                )
                logging.info("구독의 다음 결제일 갱신 결과: %s (주기: %s일)", '성공' if update_success else '실패', billing_days)
                
                # 3. Entitlement 연장 - 이것이 핵심!
                # 플랜 정보 가져오기 (billing cycle 확인용)
                plan_id = subscription.get('plan_id')
                if plan_id:
                    plan = await get_plan_by_id(plan_id)
                    if plan:
                        # 플랜의 billing_cycle에 따라 연장 기간 결정
                        billing_cycle = plan.get('billing_cycle', 'MONTHLY')
                        if billing_cycle == 'YEARLY':
                            extension_days = 365
                        else:  # MONTHLY or default
                            extension_days = 30
                        
                        # 사용자의 entitlement 갱신 또는 생성
                        active_entitlement = await get_user_active_entitlement(user_id)
                        
                        if active_entitlement:
                            # 기존 권한이 있으면 만료일부터 연장
                            current_expires = datetime.fromisoformat(active_entitlement['expires_at'].replace('Z', '+00:00'))
                            base_date = datetime.now(timezone.utc) if current_expires < datetime.now(timezone.utc) else current_expires
                            new_expires_at = base_date + timedelta(days=extension_days)
                        else:
                            # 권한이 없으면 현재부터 시작
                            new_expires_at = datetime.now(timezone.utc) + timedelta(days=extension_days)
                        
                        # UPSERT로 간단하게 처리
                        await create_user_entitlement(
                            user_id=user_id,
                            plan_id=plan_id,
                            expires_at=new_expires_at,
                            subscription_id=subscription['id']
                        )
                        logging.info(f"Entitlement 갱신 완료 - User: {user_id}, Plan: {plan_id}, 새 만료일: {new_expires_at}, 기간: {extension_days}일")
        
        return True
        
    except Exception as e:
        logging.exception("결제 성공 처리 중 오류: %s", str(e))
        return False

async def handle_payment_failure(payment_id: str, user_id: str, reason: str) -> bool:
    """
    결제 실패 처리 (중복 방지)
    """
    try:
        logging.warning("결제 실패 처리 시작 | payment_id=%s user_id=%s reason=%s", payment_id, user_id, reason)
        
        # 1. 안전한 결제 기록 저장 (중복 방지)
        payment_result = await save_payment_record_safely(payment_id, user_id, 0, "failed", "webhook_failure")
        logging.info("결제 기록 처리: %s", payment_result['operation'])
        
        if not payment_result['success']:
            return False
        
        # 2. 구독 상태 변경 및 재시도 스케줄링 (새 실패 기록인 경우에만)
        if payment_result['operation'] == 'created':
            subscription = await get_user_subscription(user_id)
            if not subscription:
                logging.warning(f"결제 실패 처리를 위한 활성 구독을 찾지 못함 - User ID: {user_id}")
                return True # 구독이 없으므로 처리 중단

            retry_count = (subscription.get('retry_count') or 0) + 1

            attempt_delays = [3, 7, 14]  # 1차 3일, 2차 7일, 3차 14일 재시도
            next_retry_days = attempt_delays[min(retry_count - 1, len(attempt_delays) - 1)]
            next_retry_at = (datetime.now() + timedelta(days=next_retry_days)).isoformat()

            updates = {
                'status': SubscriptionStatus.PAST_DUE.value,
                'retry_count': retry_count,
                'next_retry_at': next_retry_at
            }

            update_success = await update_subscription(user_id=user_id, **updates)
            logging.info(
                "구독 past_due 및 재시도 스케줄링 | retry=%s next_retry_at=%s result=%s",
                retry_count,
                next_retry_at,
                '성공' if update_success else '실패'
            )
        else:
            logging.info("구독 처리 건너뜀: 중복 실패 처리")
        
        return True
        
    except Exception as e:
        logging.exception("결제 실패 처리 중 오류: %s", str(e))
        return False

async def handle_successful_payment_webhook(payment_id: str, user_id: str, amount: int) -> bool:
    """
    결제 성공 웹훅 처리
    handle_payment_success 함수가 이미 entitlement 갱신을 처리하므로
    여기서는 추가 처리가 필요하지 않습니다.
    """
    try:
        logging.info("결제 성공 웹훅 처리 시작 | payment_id=%s user_id=%s amount=%s", payment_id, user_id, amount)
        
        # handle_payment_success가 모든 처리를 담당 (entitlement 갱신 포함)
        success = await handle_payment_success(payment_id, user_id, amount)
        
        return success
        
    except Exception as e:
        logging.exception("결제 성공 웹훅 처리 중 오류: %s", str(e))
        return False

async def handle_failed_payment_webhook(payment_id: str, user_id: str, failure_reason: str) -> bool:
    """
    결제 실패 웹훅 처리
    """
    try:
        logging.warning("결제 실패 웹훅 처리 시작 | payment_id=%s user_id=%s", payment_id, user_id)
        
        # 기본 결제 실패 처리 호출
        return await handle_payment_failure(payment_id, user_id, failure_reason)
        
    except Exception as e:
        logging.exception("결제 실패 웹훅 처리 중 오류: %s", str(e))
        return False

# =============================================================================
# 8. 고수준 비즈니스 함수들 - 비동기 버전
# =============================================================================

async def create_full_subscription(user_id: str, billing_key: Optional[str], next_billing_date: str, plan_id: int, schedule_id: Optional[str] = None, status: str = 'active', trial_ends_at: Optional[str] = None) -> Optional[Dict]:
    """
    정식 구독을 생성하고, 빌링키를 저장하며, 구독과 빌링키를 연결합니다.
    """
    try:
        billing_key_id = None
        if billing_key:
            # 1. 빌링키 저장
            billing_key_id = await save_billing_key(user_id, billing_key)
            if not billing_key_id:
                raise Exception("빌링키 저장 실패")

        # 2. 구독 정보 준비
        subscription_data = {
            'user_id': user_id,
            'plan_id': plan_id,
            'billing_key_id': billing_key_id,
            'status': status,
            'started_at': datetime.now(timezone.utc).isoformat(),
            'next_billing_date': next_billing_date,
            'pg_schedule_id': schedule_id,
        }

        # 3. 기존 구독 확인 및 생성/업데이트
        existing_subscription = await get_user_subscription(user_id)
        if existing_subscription:
            # 기존 구독 업데이트
            response = await admin_supabase.table('subscriptions').update(subscription_data).eq('id', existing_subscription['id']).execute()
        else:
            # 신규 구독 생성
            response = await admin_supabase.table('subscriptions').insert(subscription_data).execute()

        if response.data:
            logging.info(f"✅ 구독 생성/업데이트 성공 - User ID: {user_id}")
            
            # --- 히스토리 기록 추가 ---
            await log_subscription_history(
                subscription_id=response.data[0]['id'],
                user_id=user_id,
                plan_id=plan_id,
                new_status=status,
                reason='INITIAL_CREATION'
            )
            # --- 히스토리 기록 끝 ---

            # NEW: 구독 생성 시 서비스 이용 권한(Entitlement)도 함께 생성
            expires_at_str = trial_ends_at if trial_ends_at else next_billing_date
            expires_at_dt = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00'))
            
            await create_user_entitlement(
                user_id=user_id,
                plan_id=plan_id,
                expires_at=expires_at_dt,
                subscription_id=response.data[0]['id']
            )
            
            return response.data[0]
        else:
            raise Exception("구독 생성 또는 업데이트 실패")

    except Exception as e:
        logging.error(f"❌ 정식 구독 생성 중 오류: {str(e)}")
        return None

async def reactivate_subscription(user_id: str, billing_key: str, next_billing_date: str, plan_id: int) -> Optional[Dict]:
    """
    기존의 취소된 구독을 새 결제 정보와 플랜으로 재활성화합니다.
    """
    try:
        logging.info(f"사용자 구독 재활성화 시작 - User ID: {user_id}")

        # 1. 새 결제수단(빌링키) 저장
        billing_key_id = await save_billing_key(user_id, billing_key)
        if not billing_key_id:
            raise Exception("새 빌링키 저장에 실패했습니다.")
        logging.info(f"새 빌링키 저장 완료 - User ID: {user_id}, BillingKeyID: {billing_key_id}")

        # 2. 사용자의 가장 최근 구독 레코드 가져오기 (상태 무관)
        subscription = await get_user_subscription_status(user_id)
        if not subscription:
            # 이 경우는 이론적으로 발생하면 안 됨. main.py의 로직이 이미 사용자를 분기했기 때문.
            raise Exception(f"재활성화할 구독 레코드를 찾을 수 없습니다: User ID {user_id}")

        subscription_id = subscription['id']
        logging.info(f"기존 구독 확인 - ID: {subscription_id}, 현재 상태: {subscription.get('status')}")
        
        # 3. 구독 정보 업데이트
        # pg_schedule_id는 main.py의 비즈니스 로직에서 별도로 업데이트해야 함
        updates = {
            'status': 'active',
            'billing_key_id': billing_key_id,
            'plan_id': plan_id,
            'next_billing_date': next_billing_date,
            'canceled_at': None,
            'updated_at': datetime.now(timezone.utc).isoformat()
        }
        
        success = await update_subscription(
            subscription_id=subscription_id,
            **updates
        )

        if not success:
            raise Exception(f"DB에서 구독 정보 업데이트 실패: Subscription ID {subscription_id}")

        logging.info(f"구독 재활성화 완료 - ID: {subscription_id}")

        # --- 히스토리 기록 추가 ---
        await log_subscription_history(
            subscription_id=subscription_id,
            user_id=user_id,
            plan_id=plan_id,
            previous_status=subscription.get("status"), # 'canceled'
            new_status='active',
            reason='REACTIVATED'
        )
        # --- 히스토리 기록 끝 ---

        return {"subscription_id": subscription_id}

    except Exception as e:
        logging.error(f"구독 재활성화 중 오류 발생: {str(e)}")
        # 필요하다면 여기서 생성된 빌링키 롤백 등의 로직 추가 가능
        return None

# =============================================================================
# 8. 레거시 호환 – 트라이얼을 유료 구독으로 업그레이드 - 비동기 버전
# =============================================================================

async def upgrade_trial_to_paid_subscription(user_id: str, billing_key: str) -> Dict:
    """트라이얼(pending) 구독을 유료(active) 구독으로 업그레이드합니다."""
    try:
        # 1. 현재 구독 확인 (pending 또는 active 이면서 빌링키 미연결 상태)
        subscription = await get_user_subscription(user_id)
        if not subscription or (subscription.get('billing_key_id') is not None):
            return {
                'success': False,
                'message': '업그레이드 대상 구독이 없거나 이미 빌링키가 연결되어 있습니다',
                'billing_key_id': None
            }

        # 2. 빌링키 저장
        billing_key_id = await save_billing_key(user_id, billing_key)
        if not billing_key_id:
            return {
                'success': False,
                'message': '빌링키 저장 실패',
                'billing_key_id': None
            }

        # 3. 구독 업데이트 → active (status 유지 또는 활성화)
        next_billing_date = (datetime.now() + timedelta(days=30)).date().isoformat()

        updates = {
            'billing_key_id': billing_key_id,
            'next_billing_date': next_billing_date
        }
        # pending 상태는 더 이상 사용하지 않으므로, status 변경 로직 제거
        update_success = await update_subscription(user_id=user_id, **updates)

        return {
            'success': update_success,
            'message': '업그레이드 완료' if update_success else '구독 업데이트 실패',
            'billing_key_id': billing_key_id
        }

    except Exception as e:
        logging.error(f"트라이얼 업그레이드 중 오류: {str(e)}")
        return {
            'success': False,
            'message': f'예외 발생: {str(e)}',
            'billing_key_id': None
        }

# =============================================================================
# NEW Helper functions for subscription cancellation / resume and billing key deletion - 비동기 버전
# =============================================================================

async def get_user_subscription_by_status(user_id: str, status: str) -> Optional[Dict]:
    """특정 상태의 사용자 구독 한 건 조회 (관리자 권한 - RLS 우회)"""
    try:
        response = await (
            admin_supabase.table("subscriptions")
            .select("*")
            .eq("user_id", user_id)
            .eq("status", status)
            .execute()
        )
        return response.data[0] if response.data else None
    except Exception as e:
        logging.error("구독 조회 중 오류: %s", str(e))
        return None

async def mark_billing_key_deleted(billing_key_id: str) -> bool:
    """빌링키를 논리적으로 삭제 처리 (deleted_at 설정 및 is_default 해제)"""
    try:
        update_data = {
            "deleted_at": datetime.now().isoformat(),
            "is_default": False,
        }
        response = await (
            admin_supabase.table("billing_keys")
            .update(update_data)
            .eq("id", billing_key_id)
            .execute()
        )
        return bool(response.data)
    except Exception as e:
        logging.error("빌링키 삭제 표기 중 오류: %s", str(e))
        return False

async def get_billing_key_value(billing_key_id: str) -> Optional[str]:
    """Billing Key의 원본 문자열 조회 (관리자 권한 - RLS 우회)"""
    try:
        response = await (
            admin_supabase.table("billing_keys")
            .select("billing_key")
            .eq("id", billing_key_id)
            .execute()
        )
        if response.data:
            return response.data[0]["billing_key"]
        return None
    except Exception as e:
        logging.error("빌링키 값 조회 중 오류: %s", str(e))
        return None

async def get_billing_key_for_user(billing_key_id: str, user_id: str) -> Optional[Dict]:
    """특정 사용자의 빌링키 정보를 조회 (소유권 확인용, 관리자 권한 - RLS 우회)"""
    try:
        response = await (
            admin_supabase.table("billing_keys")
            .select("*")
            .eq("id", billing_key_id)
            .eq("user_id", user_id)
            .is_('deleted_at', 'null')
            .single()
            .execute()
        )
        return response.data if response.data else None
    except Exception as e:
        logging.error("사용자 빌링키 조회 중 오류: %s", str(e))
        return None

# =============================================================================
# 9. 테스트 및 개발용 함수들 - 비동기 버전
# =============================================================================

async def cleanup_test_user_data(user_id: str, confirm_deletion: bool = False) -> Dict[str, int]:
    """
    테스트 사용자의 모든 데이터를 정리 (관리자 권한 - RLS 우회)
    """
    try:
        cleanup_result = {
            'subscriptions': 0,
            'payments': 0,
            'billing_keys': 0,
            'user_deleted': False
        }
        
        logging.info(f"🧹 사용자 {user_id} 데이터 정리 {'실행' if confirm_deletion else '시뮬레이션'}")
        
        # 1. 결제 기록 조회 및 삭제 (먼저 수행하여 FK 제약 위반 방지)
        payments = await admin_supabase.table('payments').select('*').eq('user_id', user_id).execute()
        cleanup_result['payments'] = len(payments.data) if payments.data else 0

        if confirm_deletion and payments.data:
            for payment in payments.data:
                logging.info(f"   결제 기록 삭제: ID={payment['pg_payment_id']}, Status={payment['status']}")
            await admin_supabase.table('payments').delete().eq('user_id', user_id).execute()

        # 2. 구독 정보 조회 및 삭제 (결제 기록 삭제 후 안전하게 수행)
        subscriptions = await admin_supabase.table('subscriptions').select('*').eq('user_id', user_id).execute()
        cleanup_result['subscriptions'] = len(subscriptions.data) if subscriptions.data else 0

        if confirm_deletion and subscriptions.data:
            for subscription in subscriptions.data:
                logging.info(f"   구독 삭제: ID={subscription['id']}, Status={subscription['status']}")
            await admin_supabase.table('subscriptions').delete().eq('user_id', user_id).execute()
        
        # 3. 빌링키 조회 및 삭제
        billing_keys = await admin_supabase.table('billing_keys').select('*').eq('user_id', user_id).execute()
        cleanup_result['billing_keys'] = len(billing_keys.data) if billing_keys.data else 0
        
        if confirm_deletion and billing_keys.data:
            for billing_key in billing_keys.data:
                logging.info(f"   빌링키 삭제: ID={billing_key['id']}, Key={billing_key['billing_key'][:10]}...")
            await admin_supabase.table('billing_keys').delete().eq('user_id', user_id).execute()
        
        # 4. 사용자 정보는 유지 (실제 사용자 계정이므로)
        # 필요시 주석 해제: await admin_supabase.table('users').delete().eq('id', user_id).execute()
        
        logging.info(f"📊 정리 {'완료' if confirm_deletion else '예상'} 결과:")
        logging.info(f"   - 구독: {cleanup_result['subscriptions']}건")
        logging.info(f"   - 결제 기록: {cleanup_result['payments']}건") 
        logging.info(f"   - 빌링키: {cleanup_result['billing_keys']}건")
        logging.info(f"   - 사용자: 유지됨 (실제 계정)")
        
        return cleanup_result
        
    except Exception as e:
        logging.error(f"❌ 데이터 정리 중 오류: {str(e)}")
        return {'error': str(e), 'subscriptions': 0, 'payments': 0, 'billing_keys': 0, 'user_deleted': False}

async def reset_test_user_to_fresh_state(user_id: str) -> bool:
    """
    테스트 사용자를 신규 사용자 상태로 초기화
    """
    try:
        logging.info(f"🔄 사용자 {user_id}를 신규 상태로 초기화")
        
        # 1. 기존 데이터 정리
        cleanup_result = await cleanup_test_user_data(user_id, confirm_deletion=True)
        
        if 'error' in cleanup_result:
            return False
        
        # 2. 사용자 존재 확인 (없으면 생성)
        user_created = await ensure_user_exists(user_id)
        
        if user_created:
            logging.info(f"✅ 사용자 {user_id} 신규 상태 초기화 완료")
            return True
        else:
            logging.error(f"❌ 사용자 {user_id} 초기화 실패")
            return False
            
    except Exception as e:
        logging.error(f"❌ 사용자 초기화 중 오류: {str(e)}")
        return False

async def get_active_plans(is_test: bool = False) -> List[Dict]:
    """활성화된 모든 요금제 목록을 조회합니다."""
    response = await admin_supabase.table('plans').select('*').eq('is_active', True).eq('is_test', is_test).execute()
    return response.data if response.data else []

async def get_plan_by_id(plan_id: int) -> Optional[Dict]:
    """ID로 특정 요금제 정보를 조회합니다."""
    response = await admin_supabase.table('plans').select('*').eq('id', plan_id).single().execute()
    return response.data if response.data else None

async def get_active_schedule_ids_for_subscription(subscription_id: str) -> List[str]:
    """
    구독의 모든 활성 스케줄들의 actual_schedule_id를 조회합니다.
    """
    try:
        response = await admin_supabase.table('payment_schedules_history')\
            .select('actual_schedule_id, pg_schedule_id')\
            .eq('subscription_id', subscription_id)\
            .eq('status', 'active')\
            .execute()
        
        schedule_ids = []
        if response.data:
            for record in response.data:
                # actual_schedule_id가 있으면 우선 사용, 없으면 pg_schedule_id 사용 (하위 호환성)
                if record.get('actual_schedule_id'):
                    schedule_ids.append(record['actual_schedule_id'])
                elif record.get('pg_schedule_id'):
                    schedule_ids.append(record['pg_schedule_id'])
        
        logging.info(f"구독 {subscription_id}의 활성 스케줄 {len(schedule_ids)}개 조회됨")
        return schedule_ids
        
    except Exception as e:
        logging.error(f"활성 스케줄 조회 중 오류: {str(e)}")
        return []

# =============================================================================
# 10. Entitlement 유틸리티 함수들
# =============================================================================

async def extend_user_entitlement(user_id: str, additional_days: int) -> Optional[Dict]:
    """
    사용자의 현재 권한을 연장합니다.
    """
    try:
        current = await get_user_active_entitlement(user_id)
        if not current:
            return None
        
        current_expires = datetime.fromisoformat(current['expires_at'].replace('Z', '+00:00'))
        new_expires = current_expires + timedelta(days=additional_days)
        
        return await create_user_entitlement(
            user_id=user_id,
            plan_id=current['plan_id'],
            expires_at=new_expires,
            subscription_id=current['subscription_id']
        )
    except Exception as e:
        logging.error(f"권한 연장 중 오류: {str(e)}")
        return None


async def change_user_plan(
    user_id: str,
    new_plan_id: int,
    immediate: bool = False
) -> Dict[str, Any]:
    """
    사용자의 플랜을 변경합니다.
    
    Args:
        user_id: 사용자 ID
        new_plan_id: 새로운 플랜 ID
        immediate: True면 즉시 변경, False면 현재 플랜 만료 후 변경
    
    Returns:
        Dict: {'success': bool, 'message': str, 'effective_date': str}
    """
    try:
        # 1. 현재 구독 확인
        subscription = await get_user_subscription(user_id)
        if not subscription:
            return {
                'success': False,
                'message': '활성 구독이 없습니다',
                'effective_date': None
            }
        
        current_plan_id = subscription.get('plan_id')
        if current_plan_id == new_plan_id:
            return {
                'success': False,
                'message': '이미 동일한 플랜을 사용 중입니다',
                'effective_date': None
            }
        
        # 2. 새 플랜 정보 조회
        new_plan = await get_plan_by_id(new_plan_id)
        if not new_plan:
            return {
                'success': False,
                'message': '유효하지 않은 플랜입니다',
                'effective_date': None
            }
        
        # 3. 현재 활성 entitlement 조회
        current_entitlement = await get_user_active_entitlement(user_id, current_plan_id)
        
        if immediate:
            # 즉시 변경 모드
            # 3a. 구독 정보 업데이트
            update_success = await update_subscription(
                subscription_id=subscription['id'],
                plan_id=new_plan_id
            )
            
            if not update_success:
                return {
                    'success': False,
                    'message': '구독 업데이트 실패',
                    'effective_date': None
                }
            
            # 3b. 새 플랜의 entitlement로 직접 업데이트 (덮어쓰기)
            
            # 3c. 새 플랜의 entitlement 생성
            # 기존 만료일까지 또는 현재부터 billing cycle에 따라
            if current_entitlement:
                current_expires = datetime.fromisoformat(current_entitlement['expires_at'].replace('Z', '+00:00'))
                # 업그레이드인 경우 남은 기간 유지, 다운그레이드인 경우 즉시 적용
                current_plan = await get_plan_by_id(current_plan_id)
                if new_plan.get('price', 0) > current_plan.get('price', 0):
                    # 업그레이드: 기존 만료일 유지
                    new_expires = current_expires
                else:
                    # 다운그레이드: 즉시 적용, 새로운 billing cycle 시작
                    billing_cycle = new_plan.get('billing_cycle', 'MONTHLY')
                    days = 365 if billing_cycle == 'YEARLY' else 30
                    new_expires = datetime.now(timezone.utc) + timedelta(days=days)
            else:
                # entitlement가 없는 경우 새로 시작
                billing_cycle = new_plan.get('billing_cycle', 'MONTHLY')
                days = 365 if billing_cycle == 'YEARLY' else 30
                new_expires = datetime.now(timezone.utc) + timedelta(days=days)
            
            await create_user_entitlement(
                user_id=user_id,
                plan_id=new_plan_id,
                expires_at=new_expires,
                subscription_id=subscription['id']
            )
            
            effective_date = datetime.now(timezone.utc).isoformat()
            message = f"플랜이 즉시 변경되었습니다: {new_plan.get('name')}"
            
        else:
            # 예약 변경 모드 (현재 플랜 만료 후 변경)
            # 구독에 예약된 플랜 정보 저장
            update_success = await update_subscription(
                subscription_id=subscription['id'],
                scheduled_plan_id=new_plan_id
            )
            
            if not update_success:
                return {
                    'success': False,
                    'message': '플랜 변경 예약 실패',
                    'effective_date': None
                }
            
            effective_date = current_entitlement['expires_at'] if current_entitlement else subscription.get('next_billing_date')
            message = f"플랜 변경이 예약되었습니다. {effective_date}부터 {new_plan.get('name')} 플랜이 적용됩니다"
        
        # 4. 히스토리 기록
        await log_subscription_history(
            subscription_id=subscription['id'],
            user_id=user_id,
            plan_id=new_plan_id,
            new_status='active',
            reason=f'PLAN_CHANGE_{"IMMEDIATE" if immediate else "SCHEDULED"}',
            previous_status='active',
            metadata={
                'from_plan_id': current_plan_id,
                'to_plan_id': new_plan_id,
                'immediate': immediate
            }
        )
        
        return {
            'success': True,
            'message': message,
            'effective_date': effective_date
        }
        
    except Exception as e:
        logging.error(f"플랜 변경 중 오류: {str(e)}")
        return {
            'success': False,
            'message': f'플랜 변경 중 오류가 발생했습니다: {str(e)}',
            'effective_date': None
        }