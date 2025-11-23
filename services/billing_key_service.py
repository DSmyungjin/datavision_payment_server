"""빌링키 관련 비즈니스 로직을 처리하는 비동기 서비스 계층"""
import logging
import asyncio
from typing import Dict, Any, Optional, List
from datetime import datetime, timedelta, timezone
import aiohttp

import database_async as db
from portone_async import AsyncPortOneClient
from config import KST, PORTONE_V2_API_KEY_SECRET

logger = logging.getLogger(__name__)


class AsyncBillingKeyService:
    """비동기 빌링키 관리 비즈니스 로직"""
    
    def __init__(self, portone_client: AsyncPortOneClient):
        self.portone_client = portone_client
    
    async def delete_billing_key(self, billing_key_id: str, user_id: str) -> Dict[str, Any]:
        """빌링키 삭제 처리 (비동기)"""
        # 1. 활성 구독 확인
        subscription_info = await db.get_user_subscription_status(user_id)
        if subscription_info and subscription_info.get("status") == "active":
            raise ValueError("구독이 활성 상태인 경우 빌링키를 삭제할 수 없습니다. 먼저 구독을 취소하세요.")
        
        # 2. 활성 스케줄 정리
        await self._cleanup_active_schedules_async(user_id)
        
        # 3. 빌링키 소유권 확인
        billing_key_record = await db.get_billing_key_for_user(billing_key_id, user_id)
        if not billing_key_record:
            raise ValueError("빌링키를 찾을 수 없거나 사용자의 빌링키가 아닙니다.")
        
        billing_key_value = billing_key_record.get("billing_key")
        
        # 4. PortOne에서 빌링키 삭제
        result = await self._delete_billing_key_from_pg_async(billing_key_value)
        
        if not result["success"]:
            # 스케줄이 남아있는 경우 추가로 정리 시도
            if result.get("error_type") == "PaymentScheduleAlreadyExistsError":
                logger.warning("PortOne에 활성 스케줄이 남아있습니다. PortOne API로 직접 조회하여 정리합니다.")
                
                # PortOne에서 이 빌링키와 관련된 모든 스케줄 직접 조회
                portone_schedules = await self._get_all_schedules_from_portone_async(billing_key_value)
                
                if portone_schedules:
                    logger.info(f"PortOne에서 발견된 스케줄 {len(portone_schedules)}개를 취소합니다: {portone_schedules}")
                    
                    # 모든 스케줄 취소 (병렬 처리)
                    cancel_tasks = []
                    for schedule_id in portone_schedules:
                        task = self._cancel_schedule_with_logging(schedule_id)
                        cancel_tasks.append(task)
                    
                    await asyncio.gather(*cancel_tasks, return_exceptions=True)
                    
                    # 잠시 대기 후 다시 빌링키 삭제 시도
                    await asyncio.sleep(2)  # PortOne API 처리 시간 대기
                else:
                    logger.warning("PortOne API 조회에서는 스케줄을 찾지 못했습니다. DB 기반으로 재시도합니다.")
                    
                    # DB에서 알고 있는 스케줄로 재시도
                    if subscription_info and subscription_info.get("pg_schedule_id"):
                        try:
                            await self.portone_client.payment_schedule.revoke_payment_schedules(
                                schedule_ids=[subscription_info["pg_schedule_id"]]
                            )
                            logger.info(f"DB 스케줄 {subscription_info['pg_schedule_id']} 취소 완료")
                        except Exception as e:
                            logger.error(f"DB 스케줄 취소 실패: {e}")
                
                # 최종 삭제 시도
                result = await self._delete_billing_key_from_pg_async(billing_key_value)
                if not result["success"]:
                    # 그래도 실패하면 강제 처리 옵션 제공
                    raise ValueError(
                        f"모든 스케줄 취소 후에도 빌링키 삭제 실패. "
                        f"PortOne 대시보드에서 직접 확인이 필요합니다. "
                        f"오류: {result.get('message')}"
                    )
            
            # 이미 삭제된 경우는 성공으로 처리
            elif result.get("error_type") in ["BILLING_KEY_NOT_FOUND", "BILLING_KEY_ALREADY_DELETED"]:
                logger.warning(f"PortOne 빌링키는 이미 존재하지 않음. DB 상태를 동기화합니다.")
            else:
                raise ValueError(f"PortOne 빌링키 삭제 실패: {result.get('message', '알 수 없는 오류')}")
        
        # 5. DB에서 논리적 삭제
        await db.mark_billing_key_deleted(billing_key_id)
        
        return {
            "success": True,
            "billing_key_id": billing_key_id,
            "deleted_at": result.get("deleted_at"),
            "message": "빌링키가 성공적으로 삭제되었습니다.",
        }
    
    async def save_billing_key(self, user_id: str, billing_key: str) -> str:
        """빌링키 저장 (비동기)"""
        billing_key_id = await db.save_billing_key(user_id, billing_key)
        if not billing_key_id:
            raise ValueError("빌링키 저장에 실패했습니다.")
        return billing_key_id
    
    async def get_billing_key_info(self, billing_key_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """빌링키 정보 조회 (비동기)"""
        return await db.get_billing_key_for_user(billing_key_id, user_id)
    
    async def get_billing_key_by_value(self, billing_key: str) -> Optional[Dict[str, Any]]:
        """빌링키 값으로 정보 조회 (비동기)"""
        return await db.get_billing_key_by_key(billing_key)
    
    # Private helper methods
    async def _cleanup_active_schedules_async(self, user_id: str) -> None:
        """활성 스케줄 정리 (비동기)"""
        active_schedule_ids = await db.get_schedule_ids_for_cleanup(user_id)
        
        if active_schedule_ids:
            logger.info(f"빌링키 삭제 전, {len(active_schedule_ids)}개 활성 스케줄을 정리합니다.")
            
            # 병렬로 스케줄 취소
            tasks = []
            for schedule_id in active_schedule_ids:
                task = self._cancel_and_update_schedule(schedule_id)
                tasks.append(task)
            
            await asyncio.gather(*tasks, return_exceptions=True)
    
    async def _cancel_and_update_schedule(self, schedule_id: str) -> None:
        """스케줄 취소 및 상태 업데이트 (비동기)"""
        # PortOne에서 먼저 취소 시도
        try:
            await self.portone_client.payment_schedule.revoke_payment_schedules(schedule_ids=[schedule_id])
            logger.info(f"스케줄 {schedule_id} 취소 성공")
        except Exception as e:
            # 이미 취소되었거나 찾을 수 없는 경우는 무시
            logger.warning(f"스케줄 {schedule_id} 취소 중 오류: {e}")
        
        # 히스토리에서 취소 상태로 업데이트
        await db.update_payment_schedule_status(
            schedule_id, 
            "canceled", 
            "BILLING_KEY_DELETED"
        )
    
    async def _cancel_schedule_with_logging(self, schedule_id: str) -> None:
        """스케줄 취소 with 로깅 (비동기)"""
        try:
            await self.portone_client.payment_schedule.revoke_payment_schedules(
                schedule_ids=[schedule_id]
            )
            logger.info(f"스케줄 {schedule_id} 취소 완료")
        except Exception as e:
            logger.warning(f"스케줄 {schedule_id} 취소 중 오류 (계속 진행): {e}")
    
    async def _get_all_schedules_from_portone_async(self, billing_key: str) -> List[str]:
        """PortOne에서 특정 빌링키와 관련된 모든 스케줄 조회 (비동기)"""
        try:
            # 과거 30일부터 미래 90일까지의 스케줄 조회
            today = datetime.now(KST)
            from_date = today
            until_date = today + timedelta(days=90)
            
            url = "https://api.portone.io/payment-schedules"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"PortOne {PORTONE_V2_API_KEY_SECRET}"
            }
            
            # 페이지네이션을 고려한 조회
            all_schedules = []
            page = 0
            page_size = 100
            
            async with aiohttp.ClientSession() as session:
                while True:
                    payload = {
                        "filter": {
                            "from": from_date.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "until": until_date.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "billingKey": billing_key
                        },
                        "page": {
                            "number": page,
                            "size": page_size
                        }
                    }
                    
                    async with session.get(url, headers=headers, json=payload) as response:
                        response.raise_for_status()
                        data = await response.json()
                        
                        schedules = data.get("items", [])
                        
                        for schedule in schedules:
                            # 취소되지 않은 스케줄만 수집
                            if schedule.get("status") not in ["REVOKED", "COMPLETED"]:
                                schedule_id = schedule.get("id")
                                if schedule_id:
                                    all_schedules.append(schedule_id)
                        
                        # 더 이상 페이지가 없으면 종료
                        if len(schedules) < page_size:
                            break
                            
                        page += 1
            
            logger.info(f"PortOne에서 빌링키 {billing_key}와 관련된 {len(all_schedules)}개 스케줄 발견")
            return all_schedules
            
        except Exception as e:
            logger.error(f"PortOne 스케줄 조회 실패: {str(e)}")
            return []
    
    async def _delete_billing_key_from_pg_async(self, billing_key: str) -> Dict[str, Any]:
        """PortOne에서 빌링키 삭제 (비동기)"""
        try:
            response = await self.portone_client.billing_key.delete_billing_key(billing_key=billing_key)
            return {
                "success": True,
                "deleted_at": getattr(response, "deleted_at", None)
            }
        except Exception as e:
            logger.error(f"PortOne 빌링키 삭제 실패: {str(e)}")
            return {
                "success": False,
                "message": str(e),
                "error_type": type(e).__name__
            }