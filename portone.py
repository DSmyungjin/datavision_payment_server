"""
Async wrapper for PortOne SDK using run_in_executor
Provides async interfaces for synchronous PortOne operations
"""

import asyncio
import concurrent.futures
from functools import partial
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)

# Create a dedicated thread pool for PortOne API calls
portone_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=20,  # Limit concurrent PortOne API calls
    thread_name_prefix="portone"
)


class AsyncPortOneClient:
    """Async wrapper for PortOne Payment Client"""
    
    def __init__(self, sync_client):
        self.sync_client = sync_client
    
    async def pay_with_billing_key(self, **kwargs) -> Any:
        """Execute payment with billing key (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_client.pay_with_billing_key, **kwargs)
        return await loop.run_in_executor(portone_executor, func)
    
    async def get_payment(self, payment_id: str) -> Any:
        """Get payment information (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_client.get_payment, payment_id=payment_id)
        return await loop.run_in_executor(portone_executor, func)
    
    async def cancel_payment(self, payment_id: str, reason: Optional[str] = None) -> Any:
        """Cancel payment (async)"""
        loop = asyncio.get_running_loop()
        kwargs = {"payment_id": payment_id}
        if reason:
            kwargs["reason"] = reason
        func = partial(self.sync_client.cancel_payment, **kwargs)
        return await loop.run_in_executor(portone_executor, func)
    
    @property
    def payment_schedule(self):
        """Get async payment schedule handler"""
        return AsyncPaymentSchedule(self.sync_client.payment_schedule)
    
    @property
    def billing_key(self):
        """Get async billing key handler"""
        return AsyncBillingKey(self.sync_client.billing_key)


class AsyncPaymentSchedule:
    """Async wrapper for PortOne Payment Schedule operations"""
    
    def __init__(self, sync_schedule):
        self.sync_schedule = sync_schedule
    
    async def create_payment_schedule(self, **kwargs) -> Any:
        """Create payment schedule (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_schedule.create_payment_schedule, **kwargs)
        return await loop.run_in_executor(portone_executor, func)
    
    async def revoke_payment_schedules(self, schedule_ids: List[str]) -> Any:
        """Revoke payment schedules (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_schedule.revoke_payment_schedules, schedule_ids=schedule_ids)
        return await loop.run_in_executor(portone_executor, func)
    
    async def get_payment_schedule(self, schedule_id: str) -> Any:
        """Get payment schedule details (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_schedule.get_payment_schedule, schedule_id=schedule_id)
        return await loop.run_in_executor(portone_executor, func)


class AsyncBillingKey:
    """Async wrapper for PortOne Billing Key operations"""
    
    def __init__(self, sync_billing_key):
        self.sync_billing_key = sync_billing_key
    
    async def delete_billing_key(self, billing_key: str) -> Any:
        """Delete billing key (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_billing_key.delete_billing_key, billing_key=billing_key)
        return await loop.run_in_executor(portone_executor, func)
    
    async def get_billing_key(self, billing_key: str) -> Any:
        """Get billing key information (async)"""
        loop = asyncio.get_running_loop()
        func = partial(self.sync_billing_key.get_billing_key, billing_key=billing_key)
        return await loop.run_in_executor(portone_executor, func)


# Rate limiting helper using semaphore
class RateLimitedAsyncPortOneClient(AsyncPortOneClient):
    """Rate-limited version of AsyncPortOneClient"""
    
    def __init__(self, sync_client, max_concurrent_requests: int = 10):
        super().__init__(sync_client)
        self._semaphore = asyncio.Semaphore(max_concurrent_requests)
    
    async def pay_with_billing_key(self, **kwargs) -> Any:
        async with self._semaphore:
            return await super().pay_with_billing_key(**kwargs)
    
    async def get_payment(self, payment_id: str) -> Any:
        async with self._semaphore:
            return await super().get_payment(payment_id)
    
    async def cancel_payment(self, payment_id: str, reason: Optional[str] = None) -> Any:
        async with self._semaphore:
            return await super().cancel_payment(payment_id, reason)


# Cleanup function to properly shutdown the executor
async def cleanup_portone_executor():
    """Cleanup function to be called on app shutdown"""
    portone_executor.shutdown(wait=True)
    logger.info("PortOne executor shutdown complete")