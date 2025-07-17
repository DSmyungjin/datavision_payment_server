"""구독 관련 비즈니스 로직을 처리하는 비동기 서비스 계층"""
import logging
from datetime import datetime, timedelta, date, timezone
from typing import Dict, Any, Optional, List
from calendar import monthrange

import database_async as db
from config import KST, DEFAULT_PAYMENT_HOUR
from services.payment_service_async import AsyncPaymentService
from services.billing_key_service_async import AsyncBillingKeyService

logger = logging.getLogger(__name__)


class AsyncSubscriptionService:
    """비동기 구독 관리 비즈니스 로직"""
    
    def __init__(self, payment_service: AsyncPaymentService, billing_key_service: AsyncBillingKeyService):
        self.payment_service = payment_service
        self.billing_key_service = billing_key_service
    
    async def get_subscription_status(self, user_id: str) -> Optional[Dict[str, Any]]:
        """사용자의 구독 상태 조회 - 구독이 없어도 entitlement 확인 (비동기)"""
        subscription = await db.get_user_subscription_status(user_id)
        logger.info(f"Subscription data for user {user_id}: {subscription}")
        
        # 구독이 없으면 활성 entitlement 확인
        if not subscription:
            active_entitlement = await db.get_user_active_entitlement(user_id)
            logger.info(f"Active entitlement for user {user_id}: {active_entitlement}")
            if active_entitlement:
                # entitlement 기반 상태 반환
                plan = await db.get_plan_by_id(active_entitlement.get('plan_id'))
                return {
                    "status": "active",  # entitlement가 있으면 active
                    "plan_name": plan.get("name") if plan else None,
                    "price": plan.get("price") if plan else None,
                    "billing_cycle": plan.get("billing_cycle") if plan else None,
                    "started_at": active_entitlement.get("granted_at"),
                    "next_billing_date": None,  # FREE 플랜은 결제 예정일 없음
                    "canceled_at": None,
                    "has_billing_key": False,
                    "billing_key_id": None,
                    "expires_at": active_entitlement.get("expires_at"),  # entitlement 만료일
                    "is_trial": plan.get("price") == 0 if plan else False  # 무료 플랜 여부
                }
            return None
        
        # has_billing_key 로직 개선
        billing_key_id = subscription.get("billing_key_id")
        billing_keys_info = subscription.get("billing_keys")
        
        has_billing_key = False
        if billing_key_id:
            if billing_keys_info is None:
                billing_key_record = await db.get_billing_key_for_user(billing_key_id, user_id)
                has_billing_key = bool(billing_key_record and not billing_key_record.get("deleted_at"))
            elif isinstance(billing_keys_info, dict):
                has_billing_key = not billing_keys_info.get("deleted_at")
            else:
                has_billing_key = False
        
        return {
            "status": subscription.get("status"),
            "plan_name": subscription.get("plans", {}).get("name") if subscription.get("plans") else None,
            "price": subscription.get("plans", {}).get("price") if subscription.get("plans") else None,
            "billing_cycle": subscription.get("plans", {}).get("billing_cycle") if subscription.get("plans") else None,
            "started_at": subscription.get("started_at"),
            "next_billing_date": subscription.get("next_billing_date"),
            "canceled_at": subscription.get("canceled_at"),
            "has_billing_key": has_billing_key,
            "billing_key_id": subscription.get("billing_key_id"),
        }
    
    async def process_billing_key_payment(self, user_id: str, billing_key: str, plan_id: int, user_info: Dict[str, Any]) -> Dict[str, Any]:
        """빌링키를 이용한 결제 처리 - Entitlement 기반 로직 (비동기)"""
        logger.info(f"빌링키 결제 요청 - User ID: {user_id}, Plan ID: {plan_id}")
        
        # 1. 요금제 정보 조회 및 검증
        plan = await db.get_plan_by_id(plan_id)
        if not plan or not plan.get('is_active'):
            raise ValueError("요금제를 찾을 수 없거나 활성화되지 않았습니다.")
        
        # 2. 사용자의 현재 '활성' 권한 확인
        active_entitlement = await db.get_user_active_entitlement(user_id, plan_id)
        
        # 3. 시나리오 분기
        if active_entitlement:
            subscription = await db.get_user_subscription(user_id)
            if subscription:
                # 빌링키만 교체하는 경우
                return await self._handle_active_user_update_billing_key_async(user_id, billing_key, plan['id'])
            else:
                # 구독은 취소했지만 권한은 남은 경우 -> 재개
                return await self._resume_subscription_with_new_key_async(user_id, billing_key, plan, active_entitlement)
        
        # 4. 유효한 권한이 없음 -> 신규 구독 또는 만료 후 재구독
        subscription_history = await db.get_user_subscription_status(user_id)
        has_used_trial = bool(subscription_history)
        
        if not has_used_trial and plan.get('trial_period_days', 0) > 0:
            # 트라이얼 사용한 적 없고, 플랜이 트라이얼을 제공
            return await self._handle_trial_user_payment_async(user_id, billing_key, plan)
        else:
            # 트라이얼 사용했거나, 플랜이 트라이얼 미제공
            return await self._handle_existing_user_payment_async(user_id, billing_key, plan, user_info)
    
    async def cancel_subscription(self, user_id: str) -> Dict[str, Any]:
        """구독 취소 처리 (비동기)"""
        # 1. 사용자의 활성 구독 정보 조회
        subscription = await db.get_user_subscription(user_id)
        if not subscription:
            raise ValueError("취소할 활성 구독이 없습니다.")
        
        # 히스토리 기록
        await db.log_subscription_history(
            subscription_id=subscription["id"],
            user_id=user_id,
            plan_id=subscription.get("plan_id"),
            previous_status=subscription.get("status"),
            new_status="canceled",
            reason="USER_CANCELLED"
        )
        
        # 2. DB 구독 상태 업데이트
        await db.update_subscription(
            subscription_id=subscription["id"],
            status="canceled",
            canceled_at=datetime.now(KST).isoformat()
        )
        
        # 3. 스케줄 취소 처리
        await self._cancel_subscription_schedules_async(subscription, user_id)
        
        return {
            "success": True,
            "message": "구독이 성공적으로 취소되었습니다."
        }
    
    async def resume_subscription(self, user_id: str) -> Dict[str, Any]:
        """취소된 구독 재개 (비동기)"""
        # 1. 취소된 구독 정보 확인
        subscription = await db.get_user_subscription_status(user_id)
        if not subscription or subscription['status'] != 'canceled':
            raise ValueError("재개할 수 있는 취소된 구독이 없습니다.")
        
        billing_key_id = subscription.get("billing_key_id")
        billing_key_info = await db.get_billing_key_for_user(billing_key_id, user_id) if billing_key_id else None
        
        if not billing_key_info or not billing_key_info.get("billing_key"):
            raise ValueError("구독을 재개하려면 유효한 결제 수단이 필요합니다.")
        
        # 2. 다음 결제일 및 요금제 정보 확인
        plan = subscription.get("plans")
        if not plan:
            raise ValueError("구독에 연결된 요금제 정보를 찾을 수 없습니다.")
        
        next_billing_date = self._calculate_next_billing_date(subscription)
        
        # 3. 결제 예약 생성
        schedule_result = await self.payment_service.create_scheduled_payment(
            billing_key=billing_key_info["billing_key"],
            user_id=user_id,
            payment_time=next_billing_date.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
            payment_type="recurring",
            plan=plan
        )
        
        if not schedule_result.get("success"):
            raise ValueError(f"결제 예약에 실패했습니다: {schedule_result.get('message')}")
        
        # 4. DB 구독 상태 업데이트
        db_update_success = await db.update_subscription(
            subscription_id=subscription['id'],
            status='active',
            canceled_at=None,
            next_billing_date=next_billing_date.date().isoformat(),
            pg_schedule_id=schedule_result["schedule_id"]
        )
        
        if not db_update_success:
            # 롤백
            await self.payment_service.cancel_payment_schedule(schedule_result["schedule_id"])
            raise ValueError("구독 재개 중 데이터베이스 오류가 발생했습니다.")
        
        # 히스토리 기록
        await db.log_subscription_history(
            subscription_id=subscription['id'],
            user_id=user_id,
            plan_id=plan.get("id"),
            previous_status="canceled",
            new_status="active",
            reason="USER_RESUMED"
        )
        
        return {
            "success": True,
            "message": "구독이 성공적으로 재개되었습니다.",
            "next_billing_date": next_billing_date.date().isoformat()
        }
    
    # Private helper methods (비동기 버전)
    async def _handle_active_user_update_billing_key_async(self, user_id: str, billing_key: str, plan_id: int) -> Dict[str, Any]:
        """활성 구독자의 빌링키 업데이트 (비동기)"""
        billing_key_id = await db.save_billing_key(user_id, billing_key)
        update_success = await db.update_subscription(user_id=user_id, billing_key_id=billing_key_id, plan_id=plan_id)
        
        if update_success:
            return {
                "success": True,
                "type": "update_billing_key_only",
                "message": "빌링키가 업데이트되었습니다. 남은 이용 기간 후 자동 결제가 진행됩니다.",
            }
        else:
            raise Exception("구독 업데이트 실패")
    
    async def _resume_subscription_with_new_key_async(self, user_id: str, billing_key: str, plan: dict, entitlement: dict) -> Dict[str, Any]:
        """권한은 남았지만 구독이 취소된 사용자가 새 빌링키로 재개 (비동기)"""
        logger.info(f"구독 재개 처리 (새 빌링키) - User ID: {user_id}")
        
        # 1. 새 빌링키 저장
        billing_key_id = await db.save_billing_key(user_id, billing_key)
        if not billing_key_id:
            raise ValueError("새로운 결제 수단 저장에 실패했습니다.")
        
        # 2. 기존 구독 재활성화
        subscription_id = entitlement.get('subscription_id')
        await db.update_subscription(
            subscription_id=subscription_id,
            status='active',
            billing_key_id=billing_key_id,
            plan_id=plan['id']
        )
        
        # 3. 남은 권한 만료일에 맞춰 결제 예약
        expires_at = datetime.fromisoformat(entitlement['expires_at'].replace('Z', '+00:00')).astimezone(KST)
        schedule_result = await self.payment_service.create_scheduled_payment(
            billing_key=billing_key,
            user_id=user_id,
            payment_time=expires_at.astimezone(timedelta(hours=0)).isoformat().replace('+00:00', 'Z'),
            payment_type="recurring",
            plan=plan
        )
        
        if not schedule_result.get("success"):
            raise ValueError(f"결제 예약에 실패했습니다: {schedule_result.get('message')}")
        
        # 4. 구독 정보 업데이트
        await db.update_subscription(subscription_id=subscription_id, pg_schedule_id=schedule_result["payment_id"])
        
        return {
            "success": True,
            "type": "resumed_with_new_key",
            "message": "구독이 성공적으로 재개되었습니다. 남은 기간 만료 후 새 결제 수단으로 자동 결제됩니다.",
            "next_payment_date": expires_at.date().isoformat()
        }
    
    async def _handle_trial_user_payment_async(self, user_id: str, billing_key: str, plan: dict) -> Dict[str, Any]:
        """신규 사용자 트라이얼 처리 (비동기)"""
        logger.info(f"신규 사용자 트라이얼 처리 - User ID: {user_id}")
        
        trial_days = plan.get('trial_period_days', 0)
        if not (trial_days > 0 and plan.get('is_trial_allowed', True)):
            raise ValueError("이 플랜은 무료 체험을 제공하지 않습니다.")
        
        # 빌링키 저장
        billing_key_id = await db.save_billing_key(user_id, billing_key)
        
        # 트라이얼 첫 결제 예약
        result = await self.payment_service.create_trial_payment(
            billing_key=billing_key,
            user_id=user_id,
            trial_days=trial_days,
            plan=plan,
            billing_key_id=billing_key_id
        )
        
        if result["success"]:
            return {
                "success": True,
                "type": "trial",
                "trial_days": trial_days,
                "schedule_id": result["schedule_id"],
                "schedule_time": result["schedule_time"],
                "subscription_id": result.get("subscription_id"),
                "message": f"{trial_days}일 무료 체험 후 자동 결제가 시작됩니다."
            }
        else:
            raise ValueError(f"트라이얼 결제 예약에 실패했습니다: {result['message']}")
    
    async def _handle_existing_user_payment_async(self, user_id: str, billing_key: str, plan: dict, user_info: Dict[str, Any]) -> Dict[str, Any]:
        """기존 사용자 즉시 결제 처리 (비동기)"""
        logger.info(f"기존 사용자 즉시 결제 처리 - User ID: {user_id}")
        
        # 즉시 결제 실행
        payment_result = await self.payment_service.process_immediate_payment(
            user_id=user_id,
            billing_key=billing_key,
            plan=plan,
            user_info=user_info
        )
        
        if not payment_result["success"]:
            raise ValueError(f"결제 처리에 실패했습니다: {payment_result.get('message')}")
        
        # 구독 생성/재활성화
        # 플랜의 billing cycle에 따라 일수 결정
        billing_cycle = plan.get('billing_cycle', 'MONTHLY')
        billing_days = 365 if billing_cycle == 'YEARLY' else 30
        
        next_billing_date = (datetime.now(KST) + timedelta(days=billing_days)).date().isoformat()
        subscription = await db.get_user_subscription_status(user_id)
        
        if subscription:
            subscription_info = await db.reactivate_subscription(
                user_id=user_id,
                billing_key=billing_key,
                next_billing_date=next_billing_date,
                plan_id=plan['id']
            )
        else:
            subscription_info = await db.create_full_subscription(
                user_id=user_id,
                billing_key=billing_key,
                next_billing_date=next_billing_date,
                plan_id=plan['id']
            )
        
        # 다음 정기 결제 예약
        next_payment_schedule = await self.payment_service.create_recurring_payment(
            billing_key=billing_key,
            user_id=user_id,
            days_offset=billing_days,
            plan=plan
        )
        
        # 스케줄 ID 업데이트
        if next_payment_schedule.get("success") and subscription_info:
            await db.update_subscription(
                subscription_id=subscription_info.get("subscription_id"),
                pg_schedule_id=next_payment_schedule.get("schedule_id")
            )
        
        return {
            "success": True,
            "type": "immediate_with_recurring",
            "payment_id": payment_result["payment_id"],
            "subscription_id": subscription_info.get("subscription_id") if subscription_info else None,
            "message": "결제가 완료되었고, 다음 달부터 정기결제가 시작됩니다.",
            "next_payment": {
                "scheduled": next_payment_schedule.get("success", False),
                "schedule_id": next_payment_schedule.get("schedule_id"),
                "schedule_time": next_payment_schedule.get("schedule_time"),
                "message": next_payment_schedule.get("message")
            } if next_payment_schedule else None
        }
    
    def _calculate_next_billing_date(self, subscription: Dict[str, Any]) -> datetime:
        """다음 결제일 계산 (동기 - 비동기 변환 불필요)"""
        trial_ends_at_str = subscription.get("trial_ends_at")
        
        if trial_ends_at_str:
            trial_ends_at_dt = datetime.fromisoformat(trial_ends_at_str).astimezone(KST)
            if trial_ends_at_dt > datetime.now(KST):
                return trial_ends_at_dt
        
        return self._calculate_next_monthly_payment_date()
    
    def _calculate_next_monthly_payment_date(self) -> datetime:
        """다음 월 정기 결제 날짜 계산 (동기 - 비동기 변환 불필요)"""
        now = datetime.now(KST)
        current_day = now.day
        
        if now.month == 12:
            next_year = now.year + 1
            next_month = 1
        else:
            next_year = now.year
            next_month = now.month + 1
        
        _, last_day_of_next_month = monthrange(next_year, next_month)
        
        if current_day > last_day_of_next_month:
            next_payment_day = last_day_of_next_month
        else:
            next_payment_day = current_day
        
        return datetime(
            year=next_year,
            month=next_month,
            day=next_payment_day,
            hour=DEFAULT_PAYMENT_HOUR,
            minute=0,
            second=0,
            microsecond=0,
            tzinfo=KST
        )
    
    async def _cancel_subscription_schedules_async(self, subscription: Dict[str, Any], user_id: str) -> None:
        """구독 관련 모든 스케줄 취소 (비동기)"""
        # DB에서 활성 스케줄 조회 및 취소
        db_schedule_ids = await db.get_active_schedule_ids_for_subscription(subscription["id"])
        if db_schedule_ids:
            logger.info(f"DB에서 조회한 {len(db_schedule_ids)}개의 스케줄 취소")
            # 병렬로 스케줄 취소
            tasks = []
            for schedule_id in db_schedule_ids:
                task = self.payment_service.cancel_payment_schedule(schedule_id)
                tasks.append(task)
            await asyncio.gather(*tasks, return_exceptions=True)
        
        # 스케줄 히스토리 업데이트
        canceled_count = await db.cancel_all_active_schedules_for_subscription(
            subscription["id"], 
            "USER_CANCELLED"
        )
        logger.info(f"구독 취소로 인해 {canceled_count}개의 스케줄이 취소되었습니다.")


# asyncio 임포트 추가 (맨 위로 이동)
import asyncio