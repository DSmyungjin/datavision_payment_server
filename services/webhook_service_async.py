"""웹훅 처리 관련 비즈니스 로직을 처리하는 비동기 서비스 계층"""
import logging
from typing import Dict, Any, Optional
from datetime import datetime, timedelta

import portone_server_sdk as portone
import database_async as db
from portone_async import AsyncPortOneClient
from config import KST
from services.payment_service_async import AsyncPaymentService

logger = logging.getLogger(__name__)


class AsyncWebhookService:
    """비동기 웹훅 처리 비즈니스 로직"""
    
    def __init__(self, portone_client: AsyncPortOneClient, payment_service: AsyncPaymentService):
        self.portone_client = portone_client
        self.payment_service = payment_service
    
    async def process_payment_webhook(self, webhook_body: bytes, headers: dict, webhook_secret: str) -> Dict[str, Any]:
        """결제 웹훅 처리 (비동기)"""
        # 1. 웹훅 검증 (동기 함수 - 변경 없음)
        try:
            webhook = portone.webhook.verify(
                webhook_secret,
                webhook_body.decode("utf-8"),
                headers,
            )
        except portone.webhook.WebhookVerificationError:
            logger.error("웹훅 검증 실패")
            raise ValueError("Webhook verification failed")
        
        logger.info(f"웹훅 검증 성공 - Type: {type(webhook)}, Content: {webhook}")
        
        # 2. 웹훅 데이터 추출
        webhook_data = webhook if isinstance(webhook, dict) else getattr(webhook, 'data', {})
        
        # 3. 결제 ID 추출
        payment_id = webhook_data.get("payment_id") or webhook_data.get("paymentId")
        if not payment_id:
            logger.info("결제 관련이 아닌 웹훅 이벤트 수신")
            return {"status": "ok", "message": "Not a payment webhook"}
        
        logger.info(f"웹훅 수신 - Payment ID: {payment_id}")
        
        # 4. 결제 정보 조회 및 처리 (비동기)
        return await self._process_payment_event_async(payment_id)
    
    async def _process_payment_event_async(self, payment_id: str) -> Dict[str, Any]:
        """결제 이벤트 처리 (비동기)"""
        try:
            # PortOne API를 통해 최신 결제 정보 조회 (비동기)
            payment_response = await self.portone_client.get_payment(payment_id=payment_id)
            
            if payment_response is None:
                logger.warning(f"웹훅 정보와 일치하는 결제건이 실제로는 존재하지 않음: {payment_id}")
                return {"status": "ok", "message": "Payment not found"}
            
            # 결제 상태 및 정보 추출
            payment_status, payment_info = await self._extract_payment_info_async(payment_response)
            
            if not payment_info['user_id']:
                logger.error(f"결제에서 사용자 정보를 찾을 수 없음 - Payment ID: {payment_id}")
                return {"status": "ok", "message": "User not found for payment"}
            
            # 상태에 따른 처리 (비동기)
            if payment_status == "PAID":
                await self._handle_paid_event_async(payment_id, payment_info)
            elif payment_status == "FAILED":
                await self._handle_failed_event_async(payment_id, payment_info, payment_response)
            elif payment_status in ["VIRTUAL_ACCOUNT_ISSUED", "READY", "PAY_PENDING"]:
                logger.info(f"결제 대기 상태 - Payment ID: {payment_id}, Status: {payment_status}")
            else:
                logger.warning(f"처리되지 않은 결제 상태 - Payment ID: {payment_id}, Status: {payment_status}")
            
            return {"status": "ok", "message": "Webhook processed successfully"}
            
        except Exception as e:
            logger.error(f"결제 정보 조회 중 오류 - Payment ID: {payment_id}, Error: {str(e)}")
            # 에러가 발생해도 웹훅은 성공으로 처리 (재시도 방지)
            return {"status": "ok", "message": "Error occurred but marked as success"}
    
    async def _extract_payment_info_async(self, payment_response) -> tuple[str, Dict[str, Any]]:
        """결제 응답에서 필요한 정보 추출 (비동기)"""
        # 결제 상태 추출
        response_type = type(payment_response).__name__
        if response_type.endswith('Payment'):
            status = response_type.replace('Payment', '').upper()
        else:
            status = getattr(payment_response, 'status', 'UNKNOWN')
        
        # 결제 정보 추출
        amount = getattr(getattr(payment_response, 'amount', None), 'total', None)
        customer = getattr(payment_response, 'customer', None)
        portone_customer_id = getattr(customer, 'id', None) if customer else None
        billing_key = getattr(payment_response, 'billing_key', None)
        
        # 사용자 ID 찾기 (비동기)
        user_id = await self._find_user_id_async(billing_key, payment_response.id)
        
        return status, {
            'user_id': user_id,
            'amount': amount,
            'billing_key': billing_key,
            'portone_customer_id': portone_customer_id
        }
    
    async def _find_user_id_async(self, billing_key: str, payment_id: str) -> Optional[str]:
        """빌링키 또는 결제 ID로 사용자 ID 찾기 (비동기)"""
        user_id = None
        
        # 빌링키로 사용자 찾기
        if billing_key:
            billing_key_info = await db.get_billing_key_by_key(billing_key)
            if billing_key_info:
                user_id = billing_key_info.get('user_id')
            else:
                logger.warning(f"빌링키 {billing_key}에 해당하는 사용자를 찾을 수 없습니다.")
        
        # payment_id가 우리가 생성한 것인 경우
        if not user_id and (payment_id.startswith("trial_first_") or payment_id.startswith("recurring_")):
            schedule_info = await db.get_payment_schedule_by_id(payment_id)
            if schedule_info:
                user_id = schedule_info.get('user_id')
        
        return user_id
    
    async def _handle_paid_event_async(self, payment_id: str, payment_info: Dict[str, Any]) -> None:
        """결제 성공 이벤트 처리 (비동기)"""
        user_id = payment_info['user_id']
        amount = payment_info['amount']
        billing_key = payment_info['billing_key']
        
        # DB에 결제 기록 저장 (비동기)
        await db.save_payment_record_safely(
            payment_id=payment_id,
            user_id=user_id,
            amount=amount,
            status="paid",
            operation_context="webhook"
        )
        
        # 구독 관련 후속 처리 (비동기)
        await db.handle_successful_payment_webhook(payment_id, user_id, amount)
        
        # 스케줄 히스토리 업데이트 (비동기)
        if payment_id.startswith("trial_first_") or payment_id.startswith("recurring_"):
            await db.update_payment_schedule_status(
                payment_id,
                "completed",
                "PAYMENT_COMPLETED"
            )
            
            # 다음 정기 결제 예약 (비동기)
            if billing_key:
                await self._setup_next_recurring_payment_async(payment_id, user_id, billing_key)
    
    async def _handle_failed_event_async(self, payment_id: str, payment_info: Dict[str, Any], payment_response) -> None:
        """결제 실패 이벤트 처리 (비동기)"""
        user_id = payment_info['user_id']
        amount = payment_info['amount'] or 0
        failure_reason = getattr(payment_response, 'failureReason', 'Unknown')
        
        await db.save_payment_record_safely(
            payment_id=payment_id,
            user_id=user_id,
            amount=amount,
            status="failed",
            operation_context="webhook"
        )
        
        await db.handle_failed_payment_webhook(payment_id, user_id, failure_reason)
    
    async def _setup_next_recurring_payment_async(self, payment_id: str, user_id: str, billing_key: str) -> None:
        """다음 정기 결제 예약 (비동기)"""
        try:
            # 사용자가 구독을 취소하지 않았는지 확인
            subscription = await db.get_user_subscription(user_id, include_details=True)
            if not subscription or subscription.get("status") != "active":
                logger.warning(f"정기 결제 자동 예약 건너뜀: 사용자(ID: {user_id})의 구독이 활성 상태가 아님")
                return
            
            plan = subscription.get('plans')
            if not plan:
                logger.error(f"정기 결제 자동 예약 실패: 구독에 연결된 요금제 정보를 찾을 수 없습니다.")
                return
            
            # 다음 정기 결제 예약 (비동기)
            result = await self.payment_service.create_recurring_payment(
                billing_key=billing_key,
                user_id=user_id,
                days_offset=30,  # 한 달 후
                plan=plan
            )
            
            if result["success"]:
                logger.info(f"정기 결제 다음 회차 예약 완료 - Schedule ID: {result['schedule_id']}")
            else:
                logger.error(f"정기 결제 다음 회차 예약 실패: {result['message']}")
        
        except Exception as e:
            logger.error(f"정기 결제 자동 예약 중 오류: {str(e)}")