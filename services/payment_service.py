"""결제 관련 비즈니스 로직을 처리하는 비동기 서비스 계층"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional

import portone_server_sdk as portone
import database_async as db
from portone_async import AsyncPortOneClient
from config import KST, DEFAULT_PAYMENT_HOUR, SUBSCRIPTION_CURRENCY

logger = logging.getLogger(__name__)


class AsyncPaymentService:
    """비동기 결제 처리 비즈니스 로직"""
    
    def __init__(self, portone_client: AsyncPortOneClient):
        self.portone_client = portone_client
    
    async def create_scheduled_payment(self, billing_key: str, user_id: str, payment_time: str, 
                               payment_type: str, plan: dict, billing_key_id: Optional[str] = None) -> Dict[str, Any]:
        """결제 예약 생성 (비동기)"""
        payment_id = self._generate_payment_id(payment_type)
        
        logger.info(f"{payment_type} 결제 예약 - User ID: {user_id}, 예약 시간: {payment_time}, Plan: {plan['name']}")
        
        result = await self._create_payment_schedule_api_async(billing_key, payment_id, payment_time, plan, user_id)
        
        if result["success"]:
            scheduled_datetime = datetime.fromisoformat(payment_time.replace('Z', '+00:00'))
            actual_schedule_id = result.get("actual_schedule_id")
            
            # DB 저장 로직 (비동기)
            if payment_type == "trial_first":
                days_offset = (scheduled_datetime.date() - datetime.now(KST).date()).days
                next_billing_date = (datetime.now(KST) + timedelta(days=days_offset + 1)).date().isoformat()
                trial_subscription = await db.start_trial(
                    user_id,
                    next_billing_date,
                    payment_id,
                    billing_key_id,
                    plan['id'],
                )
                
                if trial_subscription:
                    await db.create_payment_schedule_record(
                        subscription_id=trial_subscription['id'],
                        user_id=user_id,
                        pg_schedule_id=payment_id,
                        actual_schedule_id=actual_schedule_id,
                        scheduled_time=scheduled_datetime,
                        plan_id=plan['id'],
                        reason="TRIAL_FIRST_PAYMENT"
                    )
                
                return {
                    "success": True,
                    "schedule_id": payment_id,
                    "actual_schedule_id": actual_schedule_id,
                    "schedule_time": payment_time,
                    "subscription_id": trial_subscription['id'] if trial_subscription else None,
                    "message": f"무료 체험 후 자동 결제가 시작됩니다."
                }
            else:  # recurring
                subscription = await db.get_user_subscription(user_id)
                if not subscription:
                    # 재개 시나리오를 위해 취소된 구독도 확인
                    subscription = await db.get_user_subscription_status(user_id)
                    if not subscription or subscription['status'] not in ['active', 'canceled']:
                        return {"success": False, "message": "정기결제를 예약할 구독을 찾을 수 없습니다."}
                
                await db.save_payment_schedule(subscription['id'], payment_id, payment_time)
                
                await db.create_payment_schedule_record(
                    subscription_id=subscription['id'],
                    user_id=user_id,
                    pg_schedule_id=payment_id,
                    actual_schedule_id=actual_schedule_id,
                    scheduled_time=scheduled_datetime,
                    plan_id=plan['id'],
                    reason="RECURRING_PAYMENT"
                )
                
                return {
                    "success": True,
                    "schedule_id": payment_id,
                    "actual_schedule_id": actual_schedule_id,
                    "schedule_time": payment_time,
                    "message": f"정기 결제가 예약되었습니다."
                }
        else:
            return {
                "success": False,
                "message": f"결제 예약에 실패했습니다: {result['message']}"
            }
    
    async def create_trial_payment(self, billing_key: str, user_id: str, trial_days: int, 
                           plan: dict, billing_key_id: str) -> Dict[str, Any]:
        """트라이얼 결제 예약 생성 (비동기)"""
        # 테스트 플랜(ID 11)인 경우 1분 후로 스케줄
        if plan.get('id') == 11:
            logger.info(f"테스트 플랜 감지 (ID: 11) - 1분 후 결제 예약")
            payment_time = self._format_payment_datetime_minutes(1)
        else:
            payment_time = self._format_payment_datetime(trial_days)
        return await self.create_scheduled_payment(
            billing_key, user_id, payment_time, "trial_first", plan, billing_key_id
        )
    
    async def create_recurring_payment(self, billing_key: str, user_id: str, days_offset: int, plan: dict) -> Dict[str, Any]:
        """정기 결제 예약 생성 (비동기)"""
        # 테스트 플랜(ID 11)인 경우 1분 후로 스케줄
        if plan.get('id') == 11:
            logger.info(f"테스트 플랜 감지 (ID: 11) - 1분 후 정기 결제 예약")
            payment_time = self._format_payment_datetime_minutes(1)
        else:
            payment_time = self._format_payment_datetime(days_offset)
        return await self.create_scheduled_payment(
            billing_key, user_id, payment_time, "recurring", plan
        )
    
    async def process_immediate_payment(self, user_id: str, billing_key: str, plan: dict, 
                                user_info: Dict[str, Any]) -> Dict[str, Any]:
        """즉시 결제 처리 (비동기)"""
        payment_id = self._generate_payment_id("payment")
        
        try:
            payment_response = await self.portone_client.pay_with_billing_key(
                payment_id=payment_id,
                billing_key=billing_key,
                order_name=plan['name'],
                customer=portone.common.CustomerInput(
                    id=user_id,
                    name=portone.common.CustomerNameInput(
                        full=user_info.get("full_name") or "고객명"
                    ),
                    email=user_info.get("email") or "customer@example.com"
                ),
                amount=portone.common.PaymentAmountInput(
                    total=plan['price']
                ),
                currency=SUBSCRIPTION_CURRENCY,
                products=[
                    portone.common.PaymentProduct(
                        id=f"plan_{plan['id']}",
                        name=plan['name'],
                        amount=plan['price'],
                        quantity=1
                    )
                ]
            )
            
            logger.info(f"즉시 결제 성공: {payment_response}")
            
            # 결제 기록 저장 (비동기)
            await self._save_payment_record_async(payment_id, user_id, plan['price'], "PAID")
            
            return {
                "success": True,
                "payment_id": payment_id,
                "payment_response": payment_response
            }
            
        except Exception as e:
            logger.error(f"즉시 결제 실패: {str(e)}")
            await self._save_payment_record_async(payment_id, user_id, plan['price'], "FAILED")
            raise
    
    async def cancel_payment_schedule(self, schedule_id: str) -> Dict[str, Any]:
        """결제 예약 취소 (비동기)"""
        try:
            await self.portone_client.payment_schedule.revoke_payment_schedules(schedule_ids=[schedule_id])
            return {
                "success": True,
                "message": "결제 예약 취소 요청이 성공적으로 처리되었습니다.",
                "revoked_schedule_id": schedule_id
            }
        except Exception as e:
            logger.error(f"결제 예약 취소 실패: {str(e)}")
            return {
                "success": False,
                "message": str(e),
                "error_type": type(e).__name__
            }
    
    async def get_payment_info(self, payment_id: str) -> Optional[Dict[str, Any]]:
        """결제 정보 조회 (비동기)"""
        try:
            payment_info = await self.portone_client.get_payment(payment_id=payment_id)
            
            user_id = getattr(getattr(payment_info, 'customer', None), 'id', None)
            billing_key = getattr(payment_info, 'billing_key', None)
            amount_from_portone = getattr(getattr(payment_info, 'amount', None), 'total', None)
            
            db_payment_info = await db.get_payment_by_id(payment_id)
            amount_from_db = db_payment_info.get('amount') if db_payment_info else None
            
            final_amount = amount_from_portone if amount_from_portone is not None else amount_from_db
            
            return {
                'payment_info': payment_info,
                'user_id': user_id,
                'billing_key': billing_key,
                'amount': final_amount
            }
        except Exception as e:
            logger.error(f"결제 정보 조회 중 오류 (ID: {payment_id}): {str(e)}")
            return None
    
    # Private helper methods (동기 - 비동기 변환 불필요)
    def _generate_payment_id(self, prefix: str) -> str:
        """결제 ID 생성"""
        return f"{prefix}_{uuid.uuid4().hex[:16]}"
    
    def _format_payment_datetime(self, days_offset: int, hour: int = DEFAULT_PAYMENT_HOUR) -> str:
        """결제 날짜/시간 포맷팅"""
        target_date = datetime.now(KST) + timedelta(days=days_offset)
        formatted_date = target_date.replace(
            hour=hour, 
            minute=0, 
            second=0, 
            microsecond=0
        )
        return formatted_date.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    
    def _format_payment_datetime_minutes(self, minutes_offset: int) -> str:
        """결제 시간을 분 단위로 포맷팅 (테스트용)"""
        target_date = datetime.now(KST) + timedelta(minutes=minutes_offset)
        formatted_date = target_date.replace(
            second=0, 
            microsecond=0
        )
        logger.info(f"테스트 결제 예약 시간: {formatted_date} (현재로부터 {minutes_offset}분 후)")
        return formatted_date.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    
    async def _save_payment_record_async(self, payment_id: str, user_id: str, amount: int, status: str, context: str = "manual"):
        """결제 기록 저장 (비동기)"""
        await db.save_payment_record_safely(
            payment_id=payment_id,
            user_id=user_id,
            amount=amount,
            status=status,
            operation_context=context,
        )
    
    async def _create_payment_schedule_api_async(self, billing_key: str, payment_id: str, time_to_pay: str, 
                                   plan: dict, user_id: str) -> Dict[str, Any]:
        """PortOne API를 통한 결제 예약 생성 (비동기)"""
        try:
            payment_input = portone.common.BillingKeyPaymentInput(
                billing_key=billing_key,
                order_name=plan['name'],
                amount=portone.common.PaymentAmountInput(
                    total=plan['price']
                ),
                currency=SUBSCRIPTION_CURRENCY,
            )
            
            if user_id:
                payment_input.customer = portone.common.CustomerInput(
                    id=user_id
                )
            
            response = await self.portone_client.payment_schedule.create_payment_schedule(
                payment_id=payment_id,
                payment=payment_input,
                time_to_pay=time_to_pay
            )
            
            actual_schedule_id = None
            try:
                if hasattr(response, 'schedule') and response.schedule:
                    if hasattr(response.schedule, 'id'):
                        actual_schedule_id = response.schedule.id
                    elif isinstance(response.schedule, dict):
                        actual_schedule_id = response.schedule.get('id')
            except Exception as e:
                logger.warning(f"actual_schedule_id 추출 중 오류 (무시됨): {e}")
            
            return {
                "success": True,
                "message": "결제 예약이 성공적으로 생성되었습니다.",
                "schedule": response.schedule,
                "payment_id": payment_id,
                "actual_schedule_id": actual_schedule_id
            }
        except Exception as e:
            logger.error(f"결제 예약 생성 실패: {str(e)}")
            return {
                "success": False,
                "message": str(e),
                "error_type": type(e).__name__
            }