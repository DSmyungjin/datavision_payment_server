# 비동기 마이그레이션 가이드

## 개요

이 문서는 동기 버전에서 비동기 버전으로의 마이그레이션 가이드입니다.

## 완료된 작업

### 1. 인프라 구성 (✅ 완료)
- `portone_async.py`: PortOne SDK의 비동기 래퍼 생성
- `database_async.py`: 이미 존재 (비동기 데이터베이스 함수들)
- 전용 스레드 풀 설정 (max_workers=20)

### 2. 서비스 레이어 변환 (✅ 완료)
- `services/payment_service_async.py`: 비동기 결제 서비스
- `services/billing_key_service_async.py`: 비동기 빌링키 서비스
- `services/subscription_service_async.py`: 비동기 구독 서비스
- `services/webhook_service_async.py`: 비동기 웹훅 서비스

### 3. API 엔드포인트 변환 (✅ 완료)
- `main_async.py`: 모든 엔드포인트를 async def로 변환
- 시작/종료 이벤트 핸들러 추가
- 리소스 정리 로직 구현

## 실행 방법

### 1. 비동기 서버 실행
```bash
# 방법 1: 직접 실행
python -m uvicorn main_async:app --port 8001 --reload

# 방법 2: 스크립트 사용
./run_async_server.sh
```

### 2. 테스트 실행
```bash
# 비동기 서버 테스트
python test_async_server.py
```

## 주요 변경사항

### 1. PortOne SDK 비동기 래핑
```python
# 동기 버전
response = portone_client.get_payment(payment_id)

# 비동기 버전
response = await portone_client.get_payment(payment_id)
```

### 2. 데이터베이스 호출
```python
# 동기 버전
subscription = db.get_user_subscription(user_id)

# 비동기 버전
subscription = await db.get_user_subscription(user_id)
```

### 3. 서비스 메소드
```python
# 동기 버전
result = subscription_service.cancel_subscription(user_id)

# 비동기 버전
result = await subscription_service.cancel_subscription(user_id)
```

### 4. 병렬 처리 개선
```python
# 비동기 버전에서는 여러 작업을 병렬로 처리
tasks = []
for schedule_id in schedule_ids:
    task = self.payment_service.cancel_payment_schedule(schedule_id)
    tasks.append(task)
await asyncio.gather(*tasks, return_exceptions=True)
```

## 성능 개선 예상

### 현재 (동기)
- 동시 처리 가능 요청: 워커 프로세스 수에 제한
- I/O 대기 시간 동안 다른 요청 처리 불가

### 비동기 전환 후
- 동시 처리 가능 요청: 수백~수천 개 (메모리/CPU 제한까지)
- I/O 대기 시간 동안 다른 요청 처리 가능

## 주의사항

1. **스레드 풀 관리**
   - PortOne API 호출을 위한 전용 스레드 풀 사용
   - 최대 20개의 동시 PortOne API 호출 제한

2. **에러 처리**
   - 비동기 에러는 동기 에러와 다르게 전파됨
   - try-except 블록 재검토 필요

3. **데이터베이스 연결**
   - Supabase 비동기 클라이언트 사용
   - 연결 풀 관리 중요

4. **웹훅 처리**
   - 타임아웃 설정 고려
   - 비동기 처리로 응답 속도 개선

## 롤백 계획

문제 발생 시:
1. 기존 동기 서버 (`main.py`)로 즉시 전환 가능
2. 포트 변경으로 점진적 마이그레이션 가능
3. 환경 변수로 동기/비동기 모드 전환 고려

## 모니터링

비동기 서버 모니터링 포인트:
- 응답 시간
- 동시 처리 요청 수
- 스레드 풀 사용률
- 메모리 사용량

## 다음 단계

1. 통합 테스트 작성
2. 부하 테스트 수행
3. 프로덕션 배포 계획 수립
4. 모니터링 대시보드 구성