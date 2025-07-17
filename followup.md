# 비동기 처리 마이그레이션 후속 작업

## 완료된 작업
- ✅ PortOne SDK 사용 현황 분석
- ✅ 데이터베이스 비동기 모듈 생성 (`database_async.py`)

## 현재 상황

### PortOne SDK 사용 현황
- **비동기 지원**: ❌ (동기 SDK만 제공)
- **사용 중인 기능**:
  1. `portone_client.pay_with_billing_key()` - 빌링키로 즉시 결제
  2. `portone_client.get_payment()` - 결제 정보 조회
  3. `portone_client.payment_schedule.create_payment_schedule()` - 결제 예약 생성
  4. `portone_client.payment_schedule.revoke_payment_schedules()` - 결제 예약 취소
  5. `portone_client.billing_key.delete_billing_key()` - 빌링키 삭제

### 데이터베이스
- **Supabase**: 비동기 클라이언트 사용 가능 (`acreate_client`)
- **현재**: 동기 클라이언트 사용 중
- **database_async.py**: 생성 완료 (모든 함수 비동기화)

### 웹 프레임워크
- **FastAPI**: 비동기 완벽 지원
- **현재 상태**: 일부 엔드포인트만 비동기 (`/api/payment/webhook`)

## 권장 접근 방법: `run_in_executor` 사용

### 1단계: PortOne 비동기 래퍼 생성
```python
# portone_async.py
import asyncio
from functools import partial
from typing import Any
import portone_server_sdk as portone

class AsyncPortOneClient:
    def __init__(self, sync_client: portone.PaymentClient):
        self.sync_client = sync_client
        self.loop = asyncio.get_event_loop()
    
    async def pay_with_billing_key(self, **kwargs) -> Any:
        """빌링키로 결제 (비동기)"""
        func = partial(self.sync_client.pay_with_billing_key, **kwargs)
        return await self.loop.run_in_executor(None, func)
    
    async def get_payment(self, payment_id: str) -> Any:
        """결제 정보 조회 (비동기)"""
        func = partial(self.sync_client.get_payment, payment_id=payment_id)
        return await self.loop.run_in_executor(None, func)
    
    # payment_schedule 관련 메서드들
    @property
    def payment_schedule(self):
        return AsyncPaymentSchedule(self.sync_client.payment_schedule, self.loop)
    
    # billing_key 관련 메서드들
    @property
    def billing_key(self):
        return AsyncBillingKey(self.sync_client.billing_key, self.loop)

class AsyncPaymentSchedule:
    def __init__(self, sync_schedule, loop):
        self.sync_schedule = sync_schedule
        self.loop = loop
    
    async def create_payment_schedule(self, **kwargs) -> Any:
        func = partial(self.sync_schedule.create_payment_schedule, **kwargs)
        return await self.loop.run_in_executor(None, func)
    
    async def revoke_payment_schedules(self, schedule_ids: list) -> Any:
        func = partial(self.sync_schedule.revoke_payment_schedules, schedule_ids=schedule_ids)
        return await self.loop.run_in_executor(None, func)

class AsyncBillingKey:
    def __init__(self, sync_billing_key, loop):
        self.sync_billing_key = sync_billing_key
        self.loop = loop
    
    async def delete_billing_key(self, billing_key: str) -> Any:
        func = partial(self.sync_billing_key.delete_billing_key, billing_key=billing_key)
        return await self.loop.run_in_executor(None, func)
```

### 2단계: 서비스 레이어 비동기 변환
1. `services/payment_service.py` → `services/payment_service_async.py`
2. `services/billing_key_service.py` → `services/billing_key_service_async.py`
3. `services/subscription_service.py` → `services/subscription_service_async.py`
4. `services/webhook_service.py` → `services/webhook_service_async.py`

### 3단계: main.py 업데이트
```python
# main.py
import portone_server_sdk as portone
from portone_async import AsyncPortOneClient
import database_async as db

# 초기화
sync_portone_client = portone.PaymentClient(secret=PORTONE_V2_API_KEY_SECRET)
portone_client = AsyncPortOneClient(sync_portone_client)

# 애플리케이션 시작 시 데이터베이스 초기화
@app.on_event("startup")
async def startup_event():
    await db.init_async_clients()

# 모든 엔드포인트를 async def로 변경
@app.get("/api/plans")
async def list_available_plans():
    plans = await db.get_active_plans()
    return plans if plans else []
```

## 마이그레이션 전략

### Phase 1: 인프라 준비 (1-2일)
- [ ] `portone_async.py` 생성
- [ ] `database_async.py` 테스트
- [ ] 비동기 테스트 환경 구축

### Phase 2: 서비스 레이어 변환 (3-4일)
- [ ] PaymentService → AsyncPaymentService
- [ ] BillingKeyService → AsyncBillingKeyService
- [ ] SubscriptionService → AsyncSubscriptionService
- [ ] WebhookService → AsyncWebhookService

### Phase 3: API 엔드포인트 변환 (2-3일)
- [ ] 모든 엔드포인트를 `async def`로 변경
- [ ] 데이터베이스 호출을 비동기로 변경
- [ ] PortOne 호출을 비동기로 변경

### Phase 4: 테스트 및 최적화 (2-3일)
- [ ] 통합 테스트
- [ ] 성능 테스트
- [ ] 에러 처리 검증
- [ ] 동시성 테스트

## 주의사항

1. **데이터베이스 연결 풀**
   - 비동기 환경에서는 연결 풀 관리가 중요
   - Supabase 비동기 클라이언트의 연결 제한 확인 필요
   - 동시 연결 수 모니터링 필요

2. **에러 처리**
   - 비동기 에러는 동기 에러와 다르게 전파됨
   - try-except 블록 재검토 필요
   - 타임아웃 처리 추가 필요

3. **트랜잭션 처리**
   - 현재 트랜잭션이 없는 것으로 보임
   - 필요시 비동기 트랜잭션 구현 고려
   - 결제 처리 시 원자성 보장 필요

4. **성능 고려사항**
   - `run_in_executor`는 스레드 풀 사용
   - 너무 많은 동시 PortOne 호출 시 스레드 풀 고갈 가능
   - 필요시 커스텀 executor 고려
   - 권장 설정:
     ```python
     import concurrent.futures
     
     # 전용 스레드 풀 생성
     portone_executor = concurrent.futures.ThreadPoolExecutor(
         max_workers=20,  # PortOne API 동시 호출 제한
         thread_name_prefix="portone"
     )
     ```

5. **동시성 제어**
   - Semaphore를 사용한 동시 요청 제한
   - Rate limiting 구현 고려
   - Circuit breaker 패턴 적용 검토

6. **모니터링 및 로깅**
   - 비동기 작업의 실행 시간 측정
   - 스레드 풀 사용률 모니터링
   - 느린 쿼리/API 호출 추적

## 성능 비교 예상

### 현재 (동기)
- 결제 요청 처리: ~500ms (PortOne API 대기 시간 포함)
- 동시 처리 가능 요청: 워커 프로세스 수에 제한

### 비동기 전환 후
- 결제 요청 처리: ~500ms (변화 없음, 하지만 다른 요청 블로킹 안함)
- 동시 처리 가능 요청: 수백~수천 개 (메모리/CPU 제한까지)

## 테스트 계획

### 단위 테스트
```python
# test_async_portone.py
import pytest
from portone_async import AsyncPortOneClient

@pytest.mark.asyncio
async def test_pay_with_billing_key():
    # 비동기 결제 테스트
    pass

@pytest.mark.asyncio
async def test_concurrent_payments():
    # 동시 다중 결제 테스트
    pass
```

### 통합 테스트
- 실제 PortOne 테스트 환경 사용
- 부하 테스트 (Locust 또는 K6 사용)
- 장애 시나리오 테스트

## 롤백 계획

문제 발생 시:
1. 환경 변수로 동기/비동기 모드 전환 가능하도록 구현
2. Feature flag 사용하여 점진적 롤아웃
3. 이전 버전으로 즉시 롤백 가능한 배포 파이프라인 구성

## 대안: 점진적 마이그레이션

모든 것을 한 번에 변경하는 대신:
1. 새로운 기능은 비동기로 구현
2. 기존 기능은 점진적으로 마이그레이션
3. 중요도/사용 빈도가 높은 엔드포인트부터 변환

## 구현 예제

### 서비스 레이어 비동기 변환 예시
```python
# services/payment_service_async.py
import logging
from typing import Dict, Any
from portone_async import AsyncPortOneClient
import database_async as db

logger = logging.getLogger(__name__)

class AsyncPaymentService:
    def __init__(self, portone_client: AsyncPortOneClient):
        self.portone_client = portone_client
    
    async def create_scheduled_payment(self, billing_key: str, user_id: str, 
                                     payment_time: str, payment_type: str, 
                                     plan: dict, billing_key_id: Optional[str] = None) -> Dict[str, Any]:
        """비동기 결제 예약 생성"""
        payment_id = self._generate_payment_id(payment_type)
        
        logger.info(f"{payment_type} 결제 예약 - User ID: {user_id}")
        
        # PortOne API 비동기 호출
        result = await self._create_payment_schedule_api_async(
            billing_key, payment_id, payment_time, plan, user_id
        )
        
        if result["success"]:
            # 데이터베이스 비동기 저장
            if payment_type == "trial_first":
                trial_subscription = await db.start_trial(
                    user_id,
                    next_billing_date,
                    payment_id,
                    billing_key_id,
                    plan['id'],
                )
            # ... 나머지 로직
        
        return result
    
    async def _create_payment_schedule_api_async(self, billing_key: str, 
                                                payment_id: str, payment_time: str, 
                                                plan: dict, user_id: str) -> Dict[str, Any]:
        """PortOne API를 통한 비동기 결제 예약"""
        try:
            response = await self.portone_client.payment_schedule.create_payment_schedule(
                billing_key=billing_key,
                schedule_id=payment_id,
                payment={"amount": plan["price"], "currency": "KRW"},
                schedule_at=payment_time
            )
            return {"success": True, "data": response}
        except Exception as e:
            logger.error(f"결제 예약 실패: {str(e)}")
            return {"success": False, "error": str(e)}
```

### 엔드포인트 비동기 변환 예시
```python
# main.py (비동기 버전)
@app.post("/api/billings")
async def process_billing_key_payment(
    user: Annotated[UserInfo, Depends(get_user_from_jwt)],
    request_data: BillingsRequestModel,
):
    """빌링키로 구독 시작 또는 재개 (비동기)"""
    try:
        # 비동기 서비스 호출
        result = await subscription_service.process_billing_key_payment(
            user_id=user.id,
            billing_key=request_data.billingKey,
            plan_id=request_data.planId,
            user_info={"email": user.email, "full_name": user.full_name}
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"빌링키 결제 처리 중 오류: {str(e)}")
        raise HTTPException(status_code=500, detail=f"결제 처리 중 오류가 발생했습니다: {str(e)}")
```

## 예상 문제점과 해결 방안

### 1. asyncio.get_event_loop() 사용 시 주의
```python
# 잘못된 예
class AsyncPortOneClient:
    def __init__(self, sync_client):
        self.loop = asyncio.get_event_loop()  # FastAPI에서는 권장하지 않음

# 올바른 예
class AsyncPortOneClient:
    def __init__(self, sync_client):
        self.sync_client = sync_client
    
    async def pay_with_billing_key(self, **kwargs):
        loop = asyncio.get_running_loop()  # 현재 실행 중인 루프 사용
        func = partial(self.sync_client.pay_with_billing_key, **kwargs)
        return await loop.run_in_executor(None, func)
```

### 2. 데이터베이스 세션 관리
```python
# 비동기 컨텍스트 매니저 사용
async with db.get_async_session() as session:
    result = await session.execute(query)
    await session.commit()
```

### 3. 웹훅 처리 시 타임아웃
```python
# 웹훅 처리 시 타임아웃 설정
@app.post("/api/payment/webhook")
async def receive_webhook(request: Request):
    try:
        # 타임아웃 설정 (예: 10초)
        body = await asyncio.wait_for(request.body(), timeout=10.0)
        
        # 비동기 처리
        result = await webhook_service.process_payment_webhook(
            body, dict(request.headers), PORTONE_WEBHOOK_SECRET
        )
        return result
    except asyncio.TimeoutError:
        logger.error("웹훅 처리 타임아웃")
        return {"error": "Request timeout"}, 408
```

## 마이그레이션 체크리스트

### 코드 변경사항
- [ ] `portone_async.py` 생성
- [ ] `database.py` → `database_async.py` 마이그레이션
- [ ] 각 서비스 파일 비동기 버전 생성
- [ ] `main.py`의 모든 엔드포인트 비동기화
- [ ] 테스트 코드 비동기 버전 작성

### 인프라 변경사항
- [ ] 환경 변수 추가 (ASYNC_MODE=true/false)
- [ ] 모니터링 대시보드 업데이트
- [ ] 로깅 설정 업데이트
- [ ] 배포 스크립트 수정

### 문서화
- [ ] API 문서 업데이트
- [ ] 개발자 가이드 작성
- [ ] 운영 가이드 업데이트

## 참고자료
- [FastAPI 비동기 문서](https://fastapi.tiangolo.com/async/)
- [Supabase Python 비동기 클라이언트](https://github.com/supabase-community/supabase-py)
- [Python asyncio run_in_executor](https://docs.python.org/3/library/asyncio-eventloop.html#asyncio.loop.run_in_executor)
- [FastAPI 성능 최적화 가이드](https://fastapi.tiangolo.com/deployment/concepts/)
- [비동기 프로그래밍 Best Practices](https://docs.python.org/3/library/asyncio-dev.html)